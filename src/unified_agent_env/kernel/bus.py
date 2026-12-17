"""Frozen Microkernel Bus: 8 fixed MCP tools (~3 KB), L1 cache, pagination, external bridge & plugins."""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

from unified_agent_env import __version__
from unified_agent_env.config import UAEConfig
from unified_agent_env.gateway.bridge import GatewayBridge, MCPBridgeTimeout
from unified_agent_env.gateway.discovery import discover_tools
from unified_agent_env.gateway.lifecycle import LifecycleManager, get_host_ram_stats
from unified_agent_env.kernel.storage import BrainStore
from unified_agent_env.plugins.loader import PluginManager
from unified_agent_env.security.guard import SecurityGuard, classify_tool_mode, frame_untrusted_output

FROZEN_TOOLS: tuple[str, ...] = (
    # 4 Gateway tools
    "mcp_discover",
    "mcp_read",
    "mcp_exec",
    "mcp_status",
    # 4 Memory & Coordination tools
    "memory_recall",
    "memory_remember",
    "memory_handoff",
    "memory_lease",
)

FROZEN_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "mcp_discover",
        "description": "Search indexed tools across plugins and external MCP servers using weighted hybrid discovery (FR/EN + exact server match).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords, server name, or capability"},
                "server": {"type": "string", "description": "Optional server filter"},
                "mode": {"type": "string", "enum": ["", "read", "exec"], "description": "Optional channel filter"},
                "limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 30},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "mcp_read",
        "description": "Execute a read-only indexed tool (with L1 TTL cache, drift quarantine, output pagination via _router/more, and untrusted-data framing).",
        "inputSchema": {
            "type": "object",
            "required": ["server", "tool"],
            "properties": {
                "server": {"type": "string", "description": "Target server/plugin name (or 'auto' when unambiguous, '_router' for pagination)"},
                "tool": {"type": "string", "description": "Tool name (or 'more' with server='_router' to read next page)"},
                "arguments": {"type": "object", "default": {}, "description": "JSON arguments for the tool"},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "mcp_exec",
        "description": "Execute a mutating/state-changing tool. Requires explicit server and tool (auto-routing forbidden), enforces drift quarantine, secret guard, and loop guard.",
        "inputSchema": {
            "type": "object",
            "required": ["server", "tool"],
            "properties": {
                "server": {"type": "string", "description": "Explicit target server/plugin name (never 'auto')"},
                "tool": {"type": "string", "description": "Explicit mutating tool name"},
                "arguments": {"type": "object", "default": {}, "description": "JSON arguments for the tool"},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
    },
    {
        "name": "mcp_status",
        "description": "Return live status of the Unified MCP Microkernel: RAM vs caps, frozen surface, active servers, plugins, cache stats, and quarantine count.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "section": {"type": "string", "default": "all", "description": "Optional section filter: all | ram | plugins | servers | security"},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "memory_recall",
        "description": "Recall shared multi-agent memories (SQLite FTS5 + provenance ranking + bi-temporal active filter), open handoffs, active scope leases, and ACTIVE_STATE.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": "", "description": "Full-text search query (leave empty for top recent/important)"},
                "project": {"type": "string", "default": "", "description": "Filter by project name"},
                "mem_type": {"type": "string", "default": "", "description": "Filter by type: fact | decision | bugfix | procedure | architecture"},
                "limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 50},
                "include_superseded": {"type": "boolean", "default": False},
                "include_warm": {"type": "boolean", "default": True},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "memory_remember",
        "description": "Store a deduplicated shared memory with provenance (verified/observed/inferred) and optional supersedes_id to bi-temporally replace outdated facts.",
        "inputSchema": {
            "type": "object",
            "required": ["content"],
            "properties": {
                "content": {"type": "string", "description": "Concise factual statement, decision, or bugfix"},
                "mem_type": {"type": "string", "default": "fact", "enum": ["fact", "decision", "bugfix", "procedure", "architecture", "warning"]},
                "project": {"type": "string", "default": "global"},
                "agent": {"type": "string", "default": "unknown"},
                "tags": {"type": "string", "default": ""},
                "importance": {"type": "integer", "default": 3, "minimum": 1, "maximum": 5},
                "provenance": {"type": "string", "default": "observed", "enum": ["verified", "observed", "inferred"]},
                "supersedes_id": {"type": "string", "description": "Optional memory ID replaced by this newer fact"},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "memory_handoff",
        "description": "Publish a structured cross-agent handoff (or resolve one via resolve_id) with optional KYRX content-addressed handles and automatic ACTIVE_STATE.md refresh.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "from_agent": {"type": "string", "default": "unknown"},
                "summary": {"type": "string", "default": "", "description": "What was completed and current state"},
                "project": {"type": "string", "default": "global"},
                "to_agent": {"type": "string", "default": "any"},
                "next_actions": {"type": "string", "default": ""},
                "handles": {"type": "array", "items": {"type": "string"}, "description": "Optional short hdl_* artifact IDs"},
                "resolve_id": {"type": "string", "description": "If set, marks an existing handoff ID as done instead of creating a new one"},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "memory_lease",
        "description": "Acquire, release, or inspect fine-grained advisory scope leases (project:scope, default 15m TTL) so parallel AI agents do not overwrite each other's files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "default": "status", "enum": ["status", "acquire", "release"]},
                "project": {"type": "string", "default": "global"},
                "scope": {"type": "string", "default": "*", "description": "File path or subsystem glob, e.g. src/gateway/*"},
                "agent": {"type": "string", "default": "unknown"},
                "note": {"type": "string", "default": ""},
                "ttl_minutes": {"type": "integer", "default": 15, "minimum": 1, "maximum": 120},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
]


class UnifiedKernel:
    """Single local-first MCP microkernel uniting gateway, memory, security, L1 cache, pagination, and plugins."""

    def __init__(self, config: UAEConfig, extra_plugin_dirs: list[Path] | None = None):
        self.config = config
        self.config.ensure_dirs()
        self.store = BrainStore(config.db_path, config.warm_state_path)
        self.guard = SecurityGuard(fail_closed=config.fail_closed)
        self.bridge = GatewayBridge(
            servers=config.servers,
            default_inherit_env=config.default_inherit_env,
            default_timeout_sec=config.call_timeout_sec,
        )
        self.lifecycle = LifecycleManager(
            per_child_mb=config.per_child_mb,
            idle_shutdown_sec=config.idle_shutdown_sec,
            soft_ram_pct=config.soft_ram_pct,
            hard_ram_pct=config.hard_ram_pct,
            on_stop=self._handle_lifecycle_stop,
        )
        for srv in config.pinned_servers:
            self.lifecycle.set_pinned(srv, True)
        for srv, scfg in config.servers.items():
            if scfg.get("pinned"):
                self.lifecycle.set_pinned(srv, True)

        repo_plugins = Path(__file__).resolve().parents[3] / "plugins"
        pdirs = [repo_plugins, config.home / "plugins"] + list(extra_plugin_dirs or [])
        self.plugin_manager = PluginManager(pdirs, enabled=config.enabled_plugins)
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._read_cache: OrderedDict[str, tuple[float, Any, str]] = OrderedDict()
        self._pages: OrderedDict[str, tuple[float, list[str], str]] = OrderedDict()
        self._cache_lock = threading.Lock()
        self._cache_hits = 0
        self._cache_misses = 0
        self._bytes_saved = 0
        self._janitor_stop = threading.Event()
        self._janitor_thread: threading.Thread | None = None
        self.reload_plugins()

    def start_janitor(self, interval_sec: float = 30.0) -> None:
        if self._janitor_thread and self._janitor_thread.is_alive():
            return
        self._janitor_stop.clear()

        def _run() -> None:
            while not self._janitor_stop.wait(interval_sec):
                try:
                    self.lifecycle.sweep()
                    self._prune_cache()
                except Exception:
                    pass

        self._janitor_thread = threading.Thread(target=_run, daemon=True, name="uae-janitor")
        self._janitor_thread.start()

    def close(self) -> None:
        self._janitor_stop.set()
        self.bridge.close_all()

    def _handle_lifecycle_stop(self, server: str, reason: str, rss_mb: float, host_pct: float) -> None:
        self.bridge.stop_server(server)
        self.store.log_kill(server=server, reason=reason, rss_mb=rss_mb, host_ram_pct=host_pct)

    def reload_plugins(self) -> dict[str, str]:
        self._handlers.clear()
        status = self.plugin_manager.reload(self)
        for plugin in self.plugin_manager.active_instances():
            for tname, meta in plugin.register_tools().items():
                mode = meta.get("mode") or classify_tool_mode(tname)
                self.register_tool(
                    server=plugin.manifest.name,
                    name=tname,
                    description=meta.get("description", ""),
                    schema=meta.get("schema", {}),
                    mode=mode,
                    handler=meta.get("handler"),
                )
        self.store.emit("plugins_reloaded", {"summary": status})
        return status

    def toggle_plugin(self, name: str, enabled: bool) -> dict[str, Any]:
        cur = list(self.config.enabled_plugins)
        if enabled and name not in cur:
            cur.append(name)
        elif not enabled and name in cur:
            cur.remove(name)
        self.config.enabled_plugins = cur
        self.plugin_manager.enabled = set(cur)
        if self.config.config_path.exists():
            self.config.save()
        summary = self.reload_plugins()
        return {"ok": True, "plugin": name, "enabled": enabled, "status": summary.get(name, "unknown")}

    def register_tool(
        self,
        server: str,
        name: str,
        description: str,
        schema: dict[str, Any],
        mode: str | None = None,
        handler: Callable[[dict[str, Any]], Any] | None = None,
        annotations: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resolved_mode = mode or classify_tool_mode(name, annotations=annotations)
        res = self.store.upsert_tool(
            server=server,
            name=name,
            description=description,
            schema=schema,
            mode=resolved_mode,
            quarantine_on_drift=self.config.quarantine_on_drift,
        )
        if res.get("drifted"):
            for plugin in self.plugin_manager.active_instances():
                try:
                    plugin.on_drift(res["tool_key"], res.get("old_hash", ""), res["hash"])
                except Exception:
                    pass
        if handler is not None:
            self._handlers[res["tool_key"]] = handler
        return res

    # --- External MCP Server Management ---
    def list_servers(self) -> list[dict[str, Any]]:
        snap = self.lifecycle.snapshot()
        all_tools = self.store.list_tools()
        tools_by_server: dict[str, list[dict[str, Any]]] = {}
        for t in all_tools:
            tools_by_server.setdefault(t["server"], []).append(t)

        rows: list[dict[str, Any]] = []
        for name, scfg in sorted(self.config.servers.items()):
            st = snap.get(name, {})
            srv_tools = tools_by_server.get(name, [])
            rows.append(
                {
                    "name": name,
                    "kind": "external",
                    "transport": scfg.get("transport", "http" if "url" in scfg else "stdio"),
                    "target": scfg.get("url") or " ".join([str(scfg.get("command", "")), *[str(a) for a in scfg.get("args", [])]]).strip(),
                    "enabled": scfg.get("enabled", True) is not False,
                    "pinned": bool(scfg.get("pinned") or name in self.config.pinned_servers or st.get("pinned")),
                    "running": bool(self.bridge.is_running(name) or st.get("running")),
                    "pid": self.bridge.pid_of(name) or st.get("pid"),
                    "rss_mb": st.get("rss_mb", 0.0),
                    "calls": st.get("calls", 0),
                    "kills": st.get("kills", 0),
                    "tool_count": len(srv_tools),
                    "quarantined_count": sum(1 for t in srv_tools if t.get("quarantined")),
                    "description": scfg.get("description", ""),
                }
            )
        for lp in self.plugin_manager.report():
            name = lp["name"]
            srv_tools = tools_by_server.get(name, [])
            st = snap.get(name, {})
            rows.append(
                {
                    "name": name,
                    "kind": f"plugin:{lp['kind']}",
                    "transport": "in-process",
                    "target": f"plugins/{name}",
                    "enabled": lp["status"] == "active",
                    "pinned": True,
                    "running": lp["status"] == "active",
                    "pid": None,
                    "rss_mb": 0.0,
                    "calls": st.get("calls", 0),
                    "kills": 0,
                    "tool_count": len(srv_tools),
                    "quarantined_count": sum(1 for t in srv_tools if t.get("quarantined")),
                    "description": lp["description"],
                }
            )
        return rows

    def add_server(self, name: str, spec: dict[str, Any], persist: bool = True) -> dict[str, Any]:
        clean = name.strip()
        if not clean or "/" in clean or clean in ("auto", "_router"):
            return {"ok": False, "error": "invalid server name"}
        transport = str(spec.get("transport", "http" if spec.get("url") else "stdio")).lower()
        if transport in ("http", "streamable-http", "sse") and not spec.get("url"):
            return {"ok": False, "error": "HTTP server requires 'url'"}
        if transport == "stdio" and not spec.get("command"):
            return {"ok": False, "error": "STDIO server requires 'command'"}
        entry = dict(spec)
        entry["transport"] = transport
        entry.setdefault("enabled", True)
        self.config.servers[clean] = entry
        self.bridge.servers[clean] = entry
        if entry.get("pinned"):
            self.lifecycle.set_pinned(clean, True)
        if persist:
            self.config.save()
        self.store.emit("server_added", {"server": clean, "transport": transport})
        return {"ok": True, "server": clean, "transport": transport}

    def delete_server(self, name: str, persist: bool = True) -> dict[str, Any]:
        if name not in self.config.servers:
            return {"ok": False, "error": f"external server not found: {name}"}
        self.bridge.stop_server(name)
        self.lifecycle.mark_stopped(name, "deleted")
        del self.config.servers[name]
        self.bridge.servers.pop(name, None)
        removed_tools = self.store.delete_server_tools(name)
        self.flush_cache(server=name)
        if persist:
            self.config.save()
        self.store.emit("server_deleted", {"server": name, "removed_tools": removed_tools})
        return {"ok": True, "server": name, "removed_tools": removed_tools}

    def wake_and_index_server(self, name: str) -> dict[str, Any]:
        if not self.bridge.has_server(name):
            return {"ok": False, "error": f"external server not configured: {name}"}
        try:
            raw_tools = self.bridge.wake_and_list_tools(name)
        except MCPBridgeTimeout:
            return self.lifecycle.timeout_response(name, "tools/list", mutating=False)
        except Exception as exc:
            self.lifecycle.mark_stopped(name, f"error:{exc}")
            return {"ok": False, "error": str(exc)}

        self.lifecycle.touch(
            name,
            pid=self.bridge.pid_of(name),
            transport=str(self.config.servers.get(name, {}).get("transport", "stdio")),
            pinned=bool(self.config.servers.get(name, {}).get("pinned") or name in self.config.pinned_servers),
        )
        indexed = 0
        drifted: list[str] = []
        for t in raw_tools:
            tname = str(t.get("name", "")).strip()
            if not tname:
                continue
            res = self.register_tool(
                server=name,
                name=tname,
                description=str(t.get("description", "")),
                schema=t.get("inputSchema") or t.get("schema") or {},
                annotations=t.get("annotations"),
            )
            indexed += 1
            if res.get("drifted"):
                drifted.append(res["tool_key"])
        self.store.emit("server_indexed", {"server": name, "indexed": indexed, "drifted": drifted})
        return {"ok": True, "server": name, "indexed": indexed, "drifted": drifted}

    def sleep_server(self, name: str) -> dict[str, Any]:
        stopped = self.bridge.stop_server(name)
        self.lifecycle.mark_stopped(name, "manual_sleep")
        self.store.emit("server_slept", {"server": name, "was_running": stopped})
        return {"ok": True, "server": name, "was_running": stopped}

    def pin_server(self, name: str, pinned: bool, persist: bool = True) -> dict[str, Any]:
        if name in self.config.servers:
            self.config.servers[name]["pinned"] = pinned
        if pinned and name not in self.config.pinned_servers:
            self.config.pinned_servers.append(name)
        elif not pinned and name in self.config.pinned_servers:
            self.config.pinned_servers.remove(name)
        self.lifecycle.set_pinned(name, pinned)
        if persist and self.config.config_path.exists():
            self.config.save()
        return {"ok": True, "server": name, "pinned": pinned}

    # --- L1 Read Cache & Output Pagination ---
    def _cache_key(self, server: str, tool: str, arguments: dict[str, Any]) -> str:
        blob = json.dumps(arguments, sort_keys=True, default=str)
        return f"{server}/{tool}:{hashlib.sha256(blob.encode('utf-8')).hexdigest()[:16]}"

    def _prune_cache(self) -> None:
        now = time.monotonic()
        with self._cache_lock:
            for k in list(self._read_cache.keys()):
                if self._read_cache[k][0] <= now:
                    del self._read_cache[k]
            for cid in list(self._pages.keys()):
                if self._pages[cid][0] <= now:
                    del self._pages[cid]

    def flush_cache(self, server: str = "") -> dict[str, Any]:
        with self._cache_lock:
            if not server:
                n = len(self._read_cache)
                self._read_cache.clear()
                return {"ok": True, "flushed": n, "scope": "all"}
            removed = 0
            for k in list(self._read_cache.keys()):
                if self._read_cache[k][2] == server:
                    del self._read_cache[k]
                    removed += 1
            return {"ok": True, "flushed": removed, "scope": server}

    def _paginate_if_needed(self, source_key: str, raw: Any) -> Any:
        limit = max(500, self.config.max_output_chars)
        serialized = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str)
        if len(serialized) <= limit:
            return raw

        chunks = [serialized[i : i + limit] for i in range(0, len(serialized), limit)]
        cursor_id = f"pg_{uuid.uuid4().hex[:10]}"
        exp = time.monotonic() + max(180, self.config.cache_ttl_sec * 2)
        with self._cache_lock:
            self._pages[cursor_id] = (exp, chunks, source_key)
            while len(self._pages) > 64:
                self._pages.popitem(last=False)
            self._bytes_saved += len(serialized) - len(chunks[0])
        handle = self.store.put_handle(serialized, kind="truncated_output", summary=f"{source_key} ({len(serialized)} chars)")
        return {
            "truncated": True,
            "chunk": chunks[0],
            "page": 1,
            "total_pages": len(chunks),
            "total_chars": len(serialized),
            "cursor": cursor_id,
            "handle_id": handle["handle_id"],
            "next_call": {"server": "_router", "tool": "more", "arguments": {"cursor": cursor_id, "page": 2}},
        }

    def _read_page(self, arguments: dict[str, Any]) -> dict[str, Any]:
        cursor = str(arguments.get("cursor", "")).strip()
        page = max(1, int(arguments.get("page", 2) or 2))
        self._prune_cache()
        with self._cache_lock:
            entry = self._pages.get(cursor)
        if not entry:
            return {"ok": False, "error": f"CURSOR_EXPIRED_OR_NOT_FOUND: {cursor}"}
        _, chunks, source_key = entry
        if page > len(chunks):
            return {"ok": False, "error": f"PAGE_OUT_OF_RANGE: requested {page} of {len(chunks)}"}
        return {
            "ok": True,
            "result": frame_untrusted_output(
                source_key,
                {
                    "cursor": cursor,
                    "page": page,
                    "total_pages": len(chunks),
                    "chunk": chunks[page - 1],
                    "has_more": page < len(chunks),
                },
            ),
        }

    # --- 4 Frozen Gateway Tools ---
    def mcp_discover(
        self,
        query: str = "",
        limit: int = 8,
        server: str = "",
        mode: str = "",
        client: str = "local",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        tools = self.store.list_tools()
        matches = discover_tools(tools, query=query, limit=limit, server=server, mode=mode)
        out = {
            "ok": True,
            "query": query,
            "count": len(matches),
            "tools": [
                {
                    "server": t["server"],
                    "name": t["name"],
                    "mode": t["mode"],
                    "quarantined": bool(t["quarantined"]),
                    "score": t.get("_score", 1.0),
                    "description": t["description"][:180],
                }
                for t in matches
            ],
        }
        self.store.log_audit(
            client=client,
            server="_kernel",
            tool="mcp_discover",
            channel="read",
            status="ok",
            latency_ms=(time.perf_counter() - t0) * 1000,
            bytes_out=len(json.dumps(out)),
        )
        return out

    def mcp_read(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any] | None = None,
        client: str = "local",
    ) -> dict[str, Any]:
        if server == "_router" and tool == "more":
            return self._read_page(arguments or {})
        return self._dispatch(server=server, tool=tool, arguments=arguments or {}, channel="read", client=client)

    def mcp_exec(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any] | None = None,
        client: str = "local",
    ) -> dict[str, Any]:
        return self._dispatch(server=server, tool=tool, arguments=arguments or {}, channel="exec", client=client)

    def mcp_status(self, section: str = "all") -> dict[str, Any]:
        ram = get_host_ram_stats()
        tools = self.store.list_tools()
        frozen_bytes = len(json.dumps(FROZEN_TOOL_SPECS))
        catalog_bytes = sum(len(t["name"]) + len(t["description"]) + len(t["schema_json"]) + 64 for t in tools)
        est_full_bytes = max(frozen_bytes, catalog_bytes)
        savings_pct = round(max(0.0, (1.0 - (frozen_bytes / est_full_bytes)) * 100), 1) if est_full_bytes > frozen_bytes else 0.0
        counts = self.store.counts()
        audit = self.store.audit_summary()
        full = {
            "ok": True,
            "version": __version__,
            "frozen_tools": list(FROZEN_TOOLS),
            "frozen_surface_bytes": frozen_bytes,
            "indexed_catalog_bytes": catalog_bytes,
            "context_savings_pct": savings_pct,
            "indexed_tools": len(tools),
            "ram": {
                **ram,
                "soft_cap_pct": self.config.soft_ram_pct,
                "hard_cap_pct": self.config.hard_ram_pct,
                "per_child_mb": self.config.per_child_mb,
                "over_soft_cap": ram["host_ram_pct"] >= self.config.soft_ram_pct,
                "over_hard_cap": ram["host_ram_pct"] >= self.config.hard_ram_pct,
            },
            "cache": {
                "entries": len(self._read_cache),
                "hits": self._cache_hits,
                "misses": self._cache_misses,
                "hit_rate_pct": round((self._cache_hits / max(1, self._cache_hits + self._cache_misses)) * 100, 1),
                "bytes_saved_pagination": self._bytes_saved,
                "ttl_sec": self.config.cache_ttl_sec,
            },
            "security": {
                "fail_closed": self.config.fail_closed,
                "quarantine_on_drift": self.config.quarantine_on_drift,
                "quarantined_tools": counts["tools_quarantined"],
                "open_circuits": self.guard.circuit_snapshot(),
            },
            "counts": counts,
            "audit": audit,
            "plugins": self.plugin_manager.report(),
            "children": self.lifecycle.snapshot(),
            "db_path": str(self.config.db_path),
        }
        if section in ("ram", "plugins", "security", "cache", "counts", "audit"):
            return {"ok": True, section: full[section]}
        if section == "servers":
            return {"ok": True, "servers": self.list_servers()}
        return full

    # --- 4 Frozen Memory & Coordination Tools ---
    def memory_recall(
        self,
        query: str = "",
        project: str = "",
        mem_type: str = "",
        limit: int = 8,
        include_superseded: bool = False,
        include_warm: bool = True,
        client: str = "local",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        res = self.store.recall(
            query=query,
            project=project,
            mem_type=mem_type,
            limit=limit,
            include_superseded=include_superseded,
            include_warm=include_warm,
        )
        framed = frame_untrusted_output("unified_memory", res)
        self.store.log_audit(
            client=client,
            server="_memory",
            tool="memory_recall",
            channel="read",
            status="ok",
            latency_ms=(time.perf_counter() - t0) * 1000,
            bytes_out=len(json.dumps(framed, default=str)),
        )
        return framed

    def memory_remember(
        self,
        content: str,
        mem_type: str = "fact",
        project: str = "global",
        agent: str = "unknown",
        tags: str = "",
        importance: int = 3,
        provenance: str = "observed",
        supersedes_id: str | None = None,
        client: str = "local",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        for plugin in self.plugin_manager.active_instances():
            verdict = plugin.before_call("_memory", "memory_remember", {"content": content, "tags": tags})
            if verdict and verdict.get("block"):
                reason = f"PLUGIN_BLOCKED({plugin.manifest.name}): {verdict.get('reason', '')}"
                self.store.log_audit(
                    client=client, server="_memory", tool="memory_remember", channel="exec", status="blocked", reason=reason
                )
                return {"ok": False, "error": reason}
        res = self.store.remember(
            content=content,
            mem_type=mem_type,
            project=project,
            agent=agent,
            tags=tags,
            importance=importance,
            provenance=provenance,
            supersedes_id=supersedes_id,
        )
        self.store.log_audit(
            client=client,
            server="_memory",
            tool="memory_remember",
            channel="exec",
            status="ok" if res.get("ok") else "error",
            latency_ms=(time.perf_counter() - t0) * 1000,
            reason=res.get("error", ""),
        )
        return res

    def memory_handoff(
        self,
        from_agent: str = "unknown",
        summary: str = "",
        project: str = "global",
        to_agent: str = "any",
        next_actions: str = "",
        handles: list[str] | None = None,
        resolve_id: str | None = None,
        client: str = "local",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        if resolve_id:
            res = self.store.resolve_handoff(resolve_id)
        else:
            res = self.store.add_handoff(
                from_agent=from_agent,
                summary=summary,
                project=project,
                to_agent=to_agent,
                next_actions=next_actions,
                handles=handles,
            )
        self.store.log_audit(
            client=client,
            server="_memory",
            tool="memory_handoff",
            channel="exec",
            status="ok" if res.get("ok") else "error",
            latency_ms=(time.perf_counter() - t0) * 1000,
            reason=res.get("error", ""),
        )
        return res

    def memory_lease(
        self,
        action: str = "status",
        project: str = "global",
        scope: str = "*",
        agent: str = "unknown",
        note: str = "",
        ttl_minutes: int | None = None,
        client: str = "local",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        ttl = self.config.default_lease_ttl_min if ttl_minutes is None else ttl_minutes
        res = self.store.manage_lease(
            action=action,
            project=project,
            scope=scope,
            agent=agent,
            note=note,
            ttl_minutes=ttl,
        )
        self.store.log_audit(
            client=client,
            server="_memory",
            tool="memory_lease",
            channel="read" if action == "status" else "exec",
            status="ok" if res.get("ok") else "blocked",
            latency_ms=(time.perf_counter() - t0) * 1000,
            reason="lease_conflict" if res.get("conflict") else "",
        )
        return res

    # --- Internal Dispatch, Cache, External Bridge & Plugin Hooks ---
    def _dispatch(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        channel: str,
        client: str = "local",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        auto_routed = server == "auto"
        if auto_routed:
            candidates = discover_tools(self.store.list_tools(), query=tool, limit=3)
            if len(candidates) != 1 or channel == "exec":
                err = "NO_AUTO_EXEC" if channel == "exec" else "AMBIGUOUS_AUTO_ROUTE"
                self.store.log_audit(client=client, server=server, tool=tool, channel=channel, status="blocked", reason=err)
                return {"ok": False, "error": err, "candidates": [c["tool_key"] for c in candidates]}
            server = candidates[0]["server"]
            tool = candidates[0]["name"]

        rec = self.store.get_tool(server, tool)
        # Lazy auto-index if configured external server has not been indexed yet
        if rec is None and self.bridge.has_server(server):
            idx = self.wake_and_index_server(server)
            if idx.get("ok"):
                rec = self.store.get_tool(server, tool)

        decision = self.guard.authorize_call(rec, requested_channel=channel, auto_routed=auto_routed)
        if not decision.allowed:
            self.store.log_audit(client=client, server=server, tool=tool, channel=channel, status="blocked", reason=decision.reason)
            return {"ok": False, "error": decision.reason}

        for plugin in self.plugin_manager.active_instances():
            verdict = plugin.before_call(server, tool, arguments)
            if verdict and verdict.get("block"):
                reason = f"PLUGIN_BLOCKED({plugin.manifest.name}): {verdict.get('reason', '')}"
                self.store.log_audit(client=client, server=server, tool=tool, channel=channel, status="blocked", reason=reason)
                return {"ok": False, "error": reason}

        key = f"{server}/{tool}"

        # L1 Read Cache check
        ckey = ""
        if channel == "read" and self.config.cache_ttl_sec > 0:
            ckey = self._cache_key(server, tool, arguments)
            now = time.monotonic()
            with self._cache_lock:
                hit = self._read_cache.get(ckey)
                if hit and hit[0] > now:
                    self._read_cache.move_to_end(ckey)
                    self._cache_hits += 1
                    cached_payload = hit[1]
                    self.store.log_audit(
                        client=client,
                        server=server,
                        tool=tool,
                        channel=channel,
                        status="ok",
                        latency_ms=(time.perf_counter() - t0) * 1000,
                        cached=True,
                        bytes_out=len(json.dumps(cached_payload, default=str)),
                    )
                    return {"ok": True, "cached": True, "result": frame_untrusted_output(key, cached_payload)}
                self._cache_misses += 1

        handler = self._handlers.get(key)
        is_external = handler is None and self.bridge.has_server(server)
        if handler is None and not is_external:
            err = f"NO_HANDLER_BOUND: {key} (configure external server or load plugin)"
            self.store.log_audit(client=client, server=server, tool=tool, channel=channel, status="error", reason=err)
            return {"ok": False, "error": err}

        try:
            if handler is not None:
                self.lifecycle.touch(server, transport="in-process", pinned=True)
                raw = handler(arguments)
            else:
                raw = self.bridge.call_tool(server, tool, arguments)
                self.lifecycle.touch(
                    server,
                    pid=self.bridge.pid_of(server),
                    transport=str(self.config.servers.get(server, {}).get("transport", "stdio")),
                )

            for plugin in self.plugin_manager.active_instances():
                raw = plugin.after_call(server, tool, raw)

            paged = self._paginate_if_needed(key, raw)
            if channel == "read" and ckey and self.config.cache_ttl_sec > 0:
                with self._cache_lock:
                    self._read_cache[ckey] = (time.monotonic() + self.config.cache_ttl_sec, paged, server)
                    while len(self._read_cache) > 256:
                        self._read_cache.popitem(last=False)
            elif channel == "exec":
                # Invalidate cached reads for the mutated server to prevent stale state
                self.flush_cache(server=server)

            self.guard.record_outcome(key, channel, ok=True)
            framed = frame_untrusted_output(key, paged)
            self.store.log_audit(
                client=client,
                server=server,
                tool=tool,
                channel=channel,
                status="ok",
                latency_ms=(time.perf_counter() - t0) * 1000,
                bytes_out=len(json.dumps(framed, default=str)),
            )
            return {"ok": True, "result": framed}
        except MCPBridgeTimeout:
            self.guard.record_outcome(key, channel, ok=False)
            resp = self.lifecycle.timeout_response(server, tool, mutating=(channel == "exec"))
            self.store.log_audit(
                client=client,
                server=server,
                tool=tool,
                channel=channel,
                status="error",
                latency_ms=(time.perf_counter() - t0) * 1000,
                reason="TIMEOUT_UNKNOWN_STATE",
            )
            return resp
        except Exception as exc:
            self.guard.record_outcome(key, channel, ok=False)
            self.store.log_audit(
                client=client,
                server=server,
                tool=tool,
                channel=channel,
                status="error",
                latency_ms=(time.perf_counter() - t0) * 1000,
                reason=str(exc),
            )
            return {"ok": False, "error": str(exc)}

    def doctor(self) -> dict[str, Any]:
        st = self.mcp_status()
        active = sum(1 for p in st["plugins"] if p["status"] == "active")
        errors = [p for p in st["plugins"] if p["status"] == "error"]
        return {
            "ok": len(errors) == 0,
            "version": __version__,
            "frozen_tool_count": len(FROZEN_TOOLS),
            "sqlite_wal": True,
            "fail_closed": self.config.fail_closed,
            "quarantine_on_drift": self.config.quarantine_on_drift,
            "quarantined_tools": st["security"]["quarantined_tools"],
            "active_plugins": active,
            "plugin_errors": errors,
            "ram": st["ram"],
            "configured_servers": len(self.config.servers),
            "indexed_tools": st["indexed_tools"],
        }
