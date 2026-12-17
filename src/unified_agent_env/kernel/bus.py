"""Frozen Microkernel Bus: exposes 8 fixed MCP tools (~3 KB) + hot-reload plugin pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from unified_agent_env import __version__
from unified_agent_env.config import UAEConfig
from unified_agent_env.gateway.discovery import discover_tools
from unified_agent_env.gateway.lifecycle import LifecycleManager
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


class UnifiedKernel:
    """Single local-first MCP microkernel uniting gateway, memory, security, and plugins."""

    def __init__(self, config: UAEConfig, extra_plugin_dirs: list[Path] | None = None):
        self.config = config
        self.config.ensure_dirs()
        self.store = BrainStore(config.db_path, config.warm_state_path)
        self.guard = SecurityGuard(fail_closed=config.fail_closed)
        self.lifecycle = LifecycleManager(
            per_child_mb=config.per_child_mb,
            idle_shutdown_sec=config.idle_shutdown_sec,
        )
        repo_plugins = Path(__file__).resolve().parents[3] / "plugins"
        pdirs = [repo_plugins, config.home / "plugins"] + list(extra_plugin_dirs or [])
        self.plugin_manager = PluginManager(pdirs, enabled=config.enabled_plugins)
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._read_cache: dict[str, Any] = {}
        self.reload_plugins()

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
        return status

    def register_tool(
        self,
        server: str,
        name: str,
        description: str,
        schema: dict[str, Any],
        mode: str | None = None,
        handler: Callable[[dict[str, Any]], Any] | None = None,
    ) -> dict[str, Any]:
        resolved_mode = mode or classify_tool_mode(name)
        res = self.store.upsert_tool(
            server=server,
            name=name,
            description=description,
            schema=schema,
            mode=resolved_mode,
            quarantine_on_drift=self.config.quarantine_on_drift,
        )
        if handler is not None:
            self._handlers[res["tool_key"]] = handler
        return res

    # --- 4 Frozen Gateway Tools ---
    def mcp_discover(self, query: str = "", limit: int = 8) -> dict[str, Any]:
        tools = self.store.list_tools()
        matches = discover_tools(tools, query=query, limit=limit)
        return {
            "ok": True,
            "query": query,
            "count": len(matches),
            "tools": [
                {
                    "server": t["server"],
                    "name": t["name"],
                    "mode": t["mode"],
                    "quarantined": bool(t["quarantined"]),
                    "description": t["description"][:180],
                }
                for t in matches
            ],
        }

    def mcp_read(self, server: str, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._dispatch(server=server, tool=tool, arguments=arguments or {}, channel="read")

    def mcp_exec(self, server: str, tool: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._dispatch(server=server, tool=tool, arguments=arguments or {}, channel="exec")

    def mcp_status(self) -> dict[str, Any]:
        return {
            "ok": True,
            "version": __version__,
            "frozen_tools": list(FROZEN_TOOLS),
            "indexed_tools": len(self.store.list_tools()),
            "plugins": self.plugin_manager.report(),
            "children": self.lifecycle.snapshot(),
            "db_path": str(self.config.db_path),
        }

    # --- 4 Frozen Memory & Coordination Tools ---
    def memory_recall(self, query: str = "", project: str = "", limit: int = 8) -> dict[str, Any]:
        res = self.store.recall(query=query, project=project, limit=limit)
        return frame_untrusted_output("unified_memory", res)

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
    ) -> dict[str, Any]:
        return self.store.remember(
            content=content,
            mem_type=mem_type,
            project=project,
            agent=agent,
            tags=tags,
            importance=importance,
            provenance=provenance,
            supersedes_id=supersedes_id,
        )

    def memory_handoff(
        self,
        from_agent: str,
        summary: str,
        project: str = "global",
        to_agent: str = "any",
        next_actions: str = "",
        handles: list[str] | None = None,
    ) -> dict[str, Any]:
        return self.store.add_handoff(
            from_agent=from_agent,
            summary=summary,
            project=project,
            to_agent=to_agent,
            next_actions=next_actions,
            handles=handles,
        )

    def memory_lease(
        self,
        action: str = "status",
        project: str = "global",
        scope: str = "*",
        agent: str = "unknown",
        note: str = "",
        ttl_minutes: int = 15,
    ) -> dict[str, Any]:
        return self.store.manage_lease(
            action=action,
            project=project,
            scope=scope,
            agent=agent,
            note=note,
            ttl_minutes=ttl_minutes,
        )

    # --- Internal Dispatch & Plugin Hooks ---
    def _dispatch(self, server: str, tool: str, arguments: dict[str, Any], channel: str) -> dict[str, Any]:
        auto_routed = server == "auto"
        if auto_routed:
            candidates = discover_tools(self.store.list_tools(), query=tool, limit=3)
            if len(candidates) != 1 or channel == "exec":
                return {
                    "ok": False,
                    "error": "NO_AUTO_EXEC" if channel == "exec" else "AMBIGUOUS_AUTO_ROUTE",
                    "candidates": [c["tool_key"] for c in candidates],
                }
            server = candidates[0]["server"]
            tool = candidates[0]["name"]

        rec = self.store.get_tool(server, tool)
        decision = self.guard.authorize_call(rec, requested_channel=channel, auto_routed=auto_routed)
        if not decision.allowed:
            return {"ok": False, "error": decision.reason}

        for plugin in self.plugin_manager.active_instances():
            verdict = plugin.before_call(server, tool, arguments)
            if verdict and verdict.get("block"):
                return {"ok": False, "error": f"PLUGIN_BLOCKED({plugin.manifest.name}): {verdict.get('reason','')}"}

        key = f"{server}/{tool}"
        handler = self._handlers.get(key)
        if handler is None:
            return {"ok": False, "error": f"NO_HANDLER_BOUND: {key} (external STDIO/HTTP bridge lands in Phase 1)"}

        self.lifecycle.touch(server)
        try:
            raw = handler(arguments)
            for plugin in self.plugin_manager.active_instances():
                raw = plugin.after_call(server, tool, raw)
            self.guard.record_outcome(key, channel, ok=True)
            return {"ok": True, "result": frame_untrusted_output(key, raw)}
        except Exception as exc:
            self.guard.record_outcome(key, channel, ok=False)
            return {"ok": False, "error": str(exc)}
