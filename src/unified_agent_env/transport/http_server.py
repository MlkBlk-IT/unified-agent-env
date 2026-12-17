"""Unified Streamable HTTP MCP Server + Strictly Authenticated Local Command Center Dashboard."""

from __future__ import annotations

import hmac
import json
import queue
import threading
import urllib.parse
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from unified_agent_env import __version__
from unified_agent_env.clients.installer import detect_clients, generate_client_snippet, install_client_config
from unified_agent_env.gateway.lifecycle import get_host_ram_stats
from unified_agent_env.kernel.bus import FROZEN_TOOL_SPECS, UnifiedKernel
from unified_agent_env.kernel.storage import utc_now
from unified_agent_env.transport.protocol import MCPProtocolHandler

DASHBOARD_PATH = Path(__file__).resolve().parents[1] / "dashboard" / "index.html"


def _is_local_host(host_header: str) -> bool:
    h = (host_header or "").strip().lower()
    if not h:
        return True
    host_only = h.split(":", 1)[0]
    return host_only in ("127.0.0.1", "localhost", "[::1]")


def _is_local_origin(origin_header: str) -> bool:
    if not origin_header:
        return True
    parsed = urllib.parse.urlparse(origin_header)
    return (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")


def build_topology_graph(kernel: UnifiedKernel) -> dict[str, Any]:
    """Bounded O(n) knowledge & system topology graph (projects, agents, memories, handles, servers, Qdrant)."""
    memories = kernel.store.list_memories(status="active", limit=60)
    handoffs = kernel.store.list_handoffs(limit=25)
    leases = kernel.store.manage_lease("status").get("leases", [])
    handles = kernel.store.list_handles(limit=25)
    servers = kernel.list_servers()

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []

    def add_node(nid: str, label: str, kind: str, meta: dict[str, Any] | None = None) -> None:
        if nid not in nodes:
            nodes[nid] = {"id": nid, "label": label[:42], "kind": kind, "meta": meta or {}}

    add_node("kernel:uae", "Unified Microkernel", "kernel", {"version": __version__, "frozen_tools": 8})

    for s in servers[:24]:
        sid = f"srv:{s['name']}"
        add_node(sid, s["name"], "server" if s["kind"] == "external" else "plugin", s)
        edges.append({"source": "kernel:uae", "target": sid, "label": f"{s['tool_count']} tools"})

    for m in memories:
        proj = m["project"] or "global"
        ag = m["agent"] or "unknown"
        pid = f"proj:{proj}"
        aid = f"agent:{ag}"
        mid = f"mem:{m['id']}"
        add_node(pid, proj, "project", {"project": proj})
        add_node(aid, ag, "agent", {"agent": ag})
        add_node(
            mid,
            m["content"][:36] + ("…" if len(m["content"]) > 36 else ""),
            "memory",
            {
                "id": m["id"],
                "type": m["type"],
                "provenance": m["provenance"],
                "importance": m["importance"],
                "project": proj,
                "agent": ag,
                "content": m["content"],
            },
        )
        edges.append({"source": "kernel:uae", "target": pid, "label": "project"})
        edges.append({"source": aid, "target": mid, "label": m["type"]})
        edges.append({"source": mid, "target": pid, "label": m["provenance"]})

    for h in handoffs[:15]:
        hid = f"ho:{h['id']}"
        pid = f"proj:{h['project']}"
        add_node(pid, h["project"], "project", {"project": h["project"]})
        add_node(hid, f"{h['from_agent']}→{h['to_agent']}", "handoff", h)
        edges.append({"source": f"agent:{h['from_agent']}", "target": hid, "label": h["status"]})
        add_node(f"agent:{h['from_agent']}", h["from_agent"], "agent", {"agent": h["from_agent"]})
        edges.append({"source": hid, "target": pid, "label": "handoff"})
        for hdl in h.get("handles") or []:
            edges.append({"source": hid, "target": f"hdl:{hdl}", "label": "artifact"})

    for hdl in handles[:20]:
        add_node(f"hdl:{hdl['handle_id']}", hdl["handle_id"], "handle", hdl)
        edges.append({"source": "kernel:uae", "target": f"hdl:{hdl['handle_id']}", "label": f"{hdl['byte_size']}B"})

    for ls in leases:
        pid = f"proj:{ls['project']}"
        aid = f"agent:{ls['agent']}"
        add_node(pid, ls["project"], "project", {"project": ls["project"]})
        add_node(aid, ls["agent"], "agent", {"agent": ls["agent"]})
        edges.append({"source": aid, "target": pid, "label": f"lease:{ls['scope']}"})

    # Probe optional Qdrant diagnostics & bounded point samples for the 3D Observatory
    qdrant_info = _probe_qdrant(kernel.config.qdrant_url)
    if qdrant_info.get("up"):
        q_root = "qdrant:hub"
        add_node(q_root, "Qdrant Vector Tier-2", "qdrant", {"url": qdrant_info["url"], "collections": len(qdrant_info["collections"])})
        edges.append({"source": "kernel:uae", "target": q_root, "label": "tier-2"})
        for col in qdrant_info.get("collections", [])[:6]:
            cid = f"qcol:{col['name']}"
            add_node(cid, f"{col['name']} ({col['points_count']})", "qdrant_col", col)
            edges.append({"source": q_root, "target": cid, "label": f"{col['points_count']} pts"})
            for pt in col.get("sample_points", [])[:12]:
                ptid = f"qpt:{col['name']}:{pt['id']}"
                add_node(ptid, pt["label"], "qdrant_pt", pt)
                edges.append({"source": cid, "target": ptid, "label": "vector"})

    # Deduplicate edges
    seen_e: set[tuple[str, str, str]] = set()
    uniq_edges = []
    for e in edges:
        if e["source"] in nodes and e["target"] in nodes:
            k = (e["source"], e["target"], e["label"])
            if k not in seen_e:
                seen_e.add(k)
                uniq_edges.append(e)

    return {
        "ok": True,
        "nodes": list(nodes.values()),
        "edges": uniq_edges,
        "qdrant": qdrant_info,
        "counts": {
            "nodes": len(nodes),
            "edges": len(uniq_edges),
            "memories": len(memories),
            "servers": len(servers),
        },
    }


def _probe_qdrant(qdrant_url: str) -> dict[str, Any]:
    import urllib.request

    base = qdrant_url.rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/collections", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        cols = []
        for item in data.get("result", {}).get("collections", []):
            cname = item.get("name", "")
            detail: dict[str, Any] = {"name": cname, "points_count": 0, "status": "unknown", "sample_points": []}
            try:
                with urllib.request.urlopen(f"{base}/collections/{urllib.parse.quote(cname)}", timeout=1.2) as r2:
                    info = json.loads(r2.read().decode("utf-8")).get("result", {})
                    detail["points_count"] = int(info.get("points_count") or 0)
                    detail["indexed_vectors_count"] = int(info.get("indexed_vectors_count") or 0)
                    detail["status"] = str(info.get("status", "green"))
                if detail["points_count"] > 0:
                    sreq = urllib.request.Request(
                        f"{base}/collections/{urllib.parse.quote(cname)}/points/scroll",
                        data=json.dumps({"limit": 12, "with_payload": True, "with_vector": False}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(sreq, timeout=1.2) as r3:
                        pts = json.loads(r3.read().decode("utf-8")).get("result", {}).get("points", [])
                    samples = []
                    for pt in pts:
                        pl = pt.get("payload") or {}
                        lbl = str(
                            pl.get("name")
                            or pl.get("title")
                            or pl.get("skill_name")
                            or pl.get("project")
                            or pl.get("content")
                            or pt.get("id")
                        ).strip()
                        samples.append(
                            {
                                "id": str(pt.get("id")),
                                "collection": cname,
                                "label": lbl[:34] + ("…" if len(lbl) > 34 else ""),
                                "payload": {k: str(v)[:180] for k, v in list(pl.items())[:8]},
                            }
                        )
                    detail["sample_points"] = samples
            except Exception:
                pass
            cols.append(detail)
        return {"up": True, "url": base, "collections": cols}
    except Exception:
        return {"up": False, "url": base, "collections": []}


class UnifiedHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], kernel: UnifiedKernel, api_token: str):
        self.kernel = kernel
        self.api_token = api_token
        self.mcp_handler = MCPProtocolHandler(kernel)
        self.sessions: set[str] = set()
        self.ram_history: deque[dict[str, Any]] = deque(maxlen=60)
        self._sampler_stop = threading.Event()
        self._record_ram_sample()
        self._sampler_thread = threading.Thread(target=self._sample_loop, daemon=True, name="uae-ram-sampler")
        self._sampler_thread.start()
        super().__init__(server_address, UnifiedRequestHandler)

    def _record_ram_sample(self) -> None:
        r = get_host_ram_stats()
        self.ram_history.append(
            {
                "ts": utc_now()[11:19],
                "host_pct": r["host_ram_pct"],
                "rss_mb": r["process_rss_mb"],
                "used_gb": r["host_ram_used_gb"],
            }
        )

    def _sample_loop(self) -> None:
        while not self._sampler_stop.wait(3.0):
            try:
                self._record_ram_sample()
            except Exception:
                pass

    def server_close(self) -> None:
        self._sampler_stop.set()
        super().server_close()


class UnifiedRequestHandler(BaseHTTPRequestHandler):
    server: UnifiedHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        # Keep stdout/stderr quiet during tests and daemon operation
        pass

    def _send_json(self, obj: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> Any:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 2_000_000))
        return json.loads(raw.decode("utf-8"))

    def _check_auth(self, allow_query_token: bool = False) -> bool:
        if not _is_local_host(self.headers.get("Host", "")):
            self._send_json({"ok": False, "error": "INVALID_HOST"}, status=403)
            return False
        if not _is_local_origin(self.headers.get("Origin", "")):
            self._send_json({"ok": False, "error": "INVALID_ORIGIN"}, status=403)
            return False
        provided = (self.headers.get("X-UAE-Token") or "").strip()
        if not provided and allow_query_token:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            provided = (qs.get("token", [""])[0] or "").strip()
        if not provided or not hmac.compare_digest(provided, self.server.api_token):
            self._send_json({"ok": False, "error": "UNAUTHORIZED: valid X-UAE-Token required"}, status=401)
            return False
        return True

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/health":
            self._send_json({"ok": True, "service": "unified-agent-env", "version": __version__, "status": "healthy"})
            return

        if path in ("/", "/index.html"):
            if not _is_local_host(self.headers.get("Host", "")):
                self._send_json({"ok": False, "error": "INVALID_HOST"}, status=403)
                return
            if not DASHBOARD_PATH.exists():
                self._send_json({"ok": False, "error": "dashboard/index.html missing"}, status=500)
                return
            html = DASHBOARD_PATH.read_text(encoding="utf-8")
            inject = f"<script>window.__UAE_TOKEN__={json.dumps(self.server.api_token)};</script></head>"
            html = html.replace("</head>", inject, 1) if "</head>" in html else inject + html
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/events":
            if not self._check_auth(allow_query_token=True):
                return
            self._serve_sse()
            return

        if not path.startswith("/api/"):
            self._send_json({"ok": False, "error": "NOT_FOUND"}, status=404)
            return

        if not self._check_auth():
            return

        k = self.server.kernel
        if path == "/api/overview":
            st = k.mcp_status()
            st["servers"] = k.list_servers()
            st["frozen_specs"] = FROZEN_TOOL_SPECS
            st["kills"] = k.store.list_kills(15)
            st["recent_audit"] = k.store.list_audit(20)
            self._send_json(st)
            return
        if path == "/api/metrics":
            st = k.mcp_status()
            recent = list(reversed(k.store.list_audit(40)))
            frozen_tok = max(1, round(st["frozen_surface_bytes"] / 4))
            # Honest catalog vs realistic 50-tool static MCP baseline comparison
            catalog_tok = max(frozen_tok, round(st["indexed_catalog_bytes"] / 4))
            typical_static_tok = max(catalog_tok, 18500)
            self._send_json(
                {
                    "ok": True,
                    "ram_series": list(self.server.ram_history),
                    "ram_caps": {"soft": k.config.soft_ram_pct, "hard": k.config.hard_ram_pct, "per_child_mb": k.config.per_child_mb},
                    "latency_series": [
                        {
                            "ts": e["ts"][11:19],
                            "tool": f"{e['server']}/{e['tool']}",
                            "client": e["client"],
                            "ms": e["latency_ms"],
                            "status": e["status"],
                            "cached": bool(e["cached"]),
                        }
                        for e in recent
                    ],
                    "audit": st["audit"],
                    "cache": st["cache"],
                    "memory_breakdown": k.store.memory_breakdown(),
                    "token_economy": {
                        "frozen_tokens": frozen_tok,
                        "catalog_tokens": catalog_tok,
                        "typical_50_tool_tokens": typical_static_tok,
                        "savings_vs_typical_pct": round((1 - (frozen_tok / typical_static_tok)) * 100, 1),
                        "bytes_saved_pagination": st["cache"]["bytes_saved_pagination"],
                    },
                }
            )
            return
        if path == "/api/doctor":
            self._send_json(k.doctor())
            return
        if path == "/api/servers":
            self._send_json({"ok": True, "servers": k.list_servers(), "kills": k.store.list_kills(30)})
            return
        if path == "/api/tools":
            srv = qs.get("server", [""])[0]
            self._send_json({"ok": True, "tools": k.store.list_tools(server=srv), "circuits": k.guard.circuit_snapshot()})
            return
        if path == "/api/memories":
            items = k.store.list_memories(
                project=qs.get("project", [""])[0],
                mem_type=qs.get("type", [""])[0],
                status=qs.get("status", ["active"])[0],
                agent=qs.get("agent", [""])[0],
                limit=int(qs.get("limit", ["80"])[0] or 80),
            )
            self._send_json({"ok": True, "count": len(items), "memories": items})
            return
        if path == "/api/recall":
            res = k.store.recall(
                query=qs.get("q", [""])[0],
                project=qs.get("project", [""])[0],
                mem_type=qs.get("type", [""])[0],
                limit=int(qs.get("limit", ["12"])[0] or 12),
                include_superseded=qs.get("all", ["0"])[0] == "1",
                include_warm=True,
            )
            self._send_json(res)
            return
        if path == "/api/handoffs":
            status_f = qs.get("status", [""])[0]
            self._send_json({"ok": True, "handoffs": k.store.list_handoffs(status=status_f, limit=40)})
            return
        if path == "/api/leases":
            self._send_json(k.store.manage_lease("status"))
            return
        if path == "/api/handles":
            self._send_json({"ok": True, "handles": k.store.list_handles(50)})
            return
        if path.startswith("/api/handles/"):
            hid = urllib.parse.unquote(path.split("/api/handles/", 1)[1])
            res = k.store.get_handle(hid)
            self._send_json(res, status=200 if res.get("ok") else 404)
            return
        if path == "/api/plugins":
            self._send_json({"ok": True, "plugins": k.plugin_manager.report()})
            return
        if path == "/api/graph":
            self._send_json(build_topology_graph(k))
            return
        if path == "/api/clients":
            base_url = f"http://{k.config.host}:{k.config.port}/mcp"
            self._send_json({"ok": True, "clients": detect_clients(base_url)})
            return
        if path == "/api/audit":
            limit = int(qs.get("limit", ["80"])[0] or 80)
            self._send_json({"ok": True, "summary": k.store.audit_summary(), "events": k.store.list_audit(limit)})
            return
        if path == "/api/warm":
            self._send_json({"ok": True, "path": str(k.config.warm_state_path), "content": k.store.read_warm_state()})
            return

        self._send_json({"ok": False, "error": "NOT_FOUND"}, status=404)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/mcp":
            if not _is_local_host(self.headers.get("Host", "")):
                self._send_json({"ok": False, "error": "INVALID_HOST"}, status=403)
                return
            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}, status=400)
                return
            client_name = (self.headers.get("X-UAE-Client") or "http-mcp-client").strip()[:64]
            sid = self.headers.get("Mcp-Session-Id") or uuid.uuid4().hex[:16]
            self.server.sessions.add(sid)
            if isinstance(body, list):
                resps = [r for m in body if (r := self.server.mcp_handler.handle_message(m, client_name=client_name)) is not None]
                if not resps:
                    self.send_response(202)
                    self.send_header("Mcp-Session-Id", sid)
                    self.end_headers()
                    return
                self._send_json(resps, extra_headers={"Mcp-Session-Id": sid})
                return
            resp = self.server.mcp_handler.handle_message(body, client_name=client_name)
            if resp is None:
                self.send_response(202)
                self.send_header("Mcp-Session-Id", sid)
                self.end_headers()
                return
            self._send_json(resp, extra_headers={"Mcp-Session-Id": sid})
            return

        if not path.startswith("/api/"):
            self._send_json({"ok": False, "error": "NOT_FOUND"}, status=404)
            return

        if not self._check_auth():
            return

        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json({"ok": False, "error": f"INVALID_JSON: {exc}"}, status=400)
            return

        k = self.server.kernel
        if path == "/api/servers/add":
            res = k.add_server(str(body.get("name", "")), body)
            self._send_json(res, status=200 if res.get("ok") else 400)
            return
        if path.startswith("/api/servers/") and path.endswith("/action"):
            srv = urllib.parse.unquote(path[len("/api/servers/") : -len("/action")])
            action = str(body.get("action", ""))
            if action in ("wake", "index"):
                res = k.wake_and_index_server(srv)
            elif action == "sleep":
                res = k.sleep_server(srv)
            elif action == "pin":
                res = k.pin_server(srv, bool(body.get("pinned", True)))
            elif action == "delete":
                res = k.delete_server(srv)
            else:
                res = {"ok": False, "error": f"unknown action: {action}"}
            self._send_json(res, status=200 if res.get("ok") else 400)
            return
        if path == "/api/tools/discover":
            res = k.mcp_discover(
                query=str(body.get("query", "")),
                server=str(body.get("server", "")),
                mode=str(body.get("mode", "")),
                limit=int(body.get("limit", 12) or 12),
                client="dashboard",
            )
            self._send_json(res)
            return
        if path == "/api/tools/call":
            channel = str(body.get("channel", "read"))
            srv = str(body.get("server", ""))
            tool = str(body.get("tool", ""))
            args = body.get("arguments") or {}
            res = (
                k.mcp_exec(srv, tool, args, client="dashboard")
                if channel == "exec"
                else k.mcp_read(srv, tool, args, client="dashboard")
            )
            self._send_json(res)
            return
        if path == "/api/tools/approve":
            res = k.store.approve_tool(str(body.get("server", "")), str(body.get("tool", "")))
            self._send_json(res, status=200 if res.get("ok") else 404)
            return
        if path == "/api/tools/reset-loop":
            cleared = k.guard.reset_circuit(body.get("tool_key") or None)
            self._send_json({"ok": True, "cleared": cleared})
            return
        if path == "/api/memories":
            res = k.memory_remember(
                content=str(body.get("content", "")),
                mem_type=str(body.get("type", "fact")),
                project=str(body.get("project", "global")),
                agent=str(body.get("agent", "dashboard")),
                tags=str(body.get("tags", "")),
                importance=int(body.get("importance", 3) or 3),
                provenance=str(body.get("provenance", "observed")),
                supersedes_id=body.get("supersedes_id") or None,
                client="dashboard",
            )
            self._send_json(res, status=200 if res.get("ok") else 400)
            return
        if path == "/api/handoffs":
            res = k.memory_handoff(
                from_agent=str(body.get("from_agent", "dashboard")),
                summary=str(body.get("summary", "")),
                project=str(body.get("project", "global")),
                to_agent=str(body.get("to_agent", "any")),
                next_actions=str(body.get("next_actions", "")),
                handles=body.get("handles") or None,
                client="dashboard",
            )
            self._send_json(res, status=200 if res.get("ok") else 400)
            return
        if path.startswith("/api/handoffs/") and path.endswith("/resolve"):
            hid = urllib.parse.unquote(path[len("/api/handoffs/") : -len("/resolve")])
            res = k.store.resolve_handoff(hid)
            self._send_json(res, status=200 if res.get("ok") else 404)
            return
        if path == "/api/leases":
            res = k.memory_lease(
                action=str(body.get("action", "status")),
                project=str(body.get("project", "global")),
                scope=str(body.get("scope", "*")),
                agent=str(body.get("agent", "dashboard")),
                note=str(body.get("note", "")),
                ttl_minutes=body.get("ttl_minutes"),
                client="dashboard",
            )
            self._send_json(res, status=200 if res.get("ok") else 409)
            return
        if path == "/api/handles":
            res = k.store.put_handle(
                content=str(body.get("content", "")),
                kind=str(body.get("kind", "artifact")),
                summary=str(body.get("summary", "")),
            )
            self._send_json(res)
            return
        if path == "/api/plugins/reload":
            self._send_json({"ok": True, "summary": k.reload_plugins(), "plugins": k.plugin_manager.report()})
            return
        if path.startswith("/api/plugins/") and path.endswith("/toggle"):
            pname = urllib.parse.unquote(path[len("/api/plugins/") : -len("/toggle")])
            self._send_json(k.toggle_plugin(pname, bool(body.get("enabled", True))))
            return
        if path == "/api/cache/flush":
            self._send_json(k.flush_cache(server=str(body.get("server", ""))))
            return
        if path == "/api/metrics/reset":
            cleared = k.store.clear_audit()
            self._send_json({"ok": True, "cleared": cleared})
            return
        if path == "/api/warm/sync":
            self._send_json(k.store.sync_warm_state())
            return
        if path == "/api/clients/config":
            cid = str(body.get("client", ""))
            mode = str(body.get("transport", "http"))
            apply_write = bool(body.get("apply", False))
            base_url = f"http://{k.config.host}:{k.config.port}/mcp"
            if apply_write:
                res = install_client_config(cid, base_url=base_url, transport=mode, dry_run=False)
            else:
                res = generate_client_snippet(cid, base_url=base_url, transport=mode)
            self._send_json(res, status=200 if res.get("ok") else 400)
            return
        if path == "/api/hook/session-start":
            proj = str(body.get("project", ""))
            res = k.store.recall(query="", project=proj, limit=6, include_warm=True)
            lines = ["[Unified AI Agent Environment — Active Context]"]
            if res["active_leases"]:
                lines.append("Leases: " + "; ".join(f"{l['project']}:{l['scope']} ({l['agent']})" for l in res["active_leases"]))
            for h in res["open_handoffs"][:3]:
                lines.append(f"Handoff [{h['project']}] {h['from_agent']}->{h['to_agent']}: {h['summary']}")
            for m in res["memories"][:4]:
                lines.append(f"- ({m['project']}/{m['type']}, {m['provenance']}) {m['content'][:160]}")
            self._send_json({"ok": True, "context": "\n".join(lines)})
            return
        if path == "/api/hook/session-end":
            summary = str(body.get("summary", "")).strip()
            if not summary:
                self._send_json({"ok": True, "skipped": True})
                return
            res = k.memory_handoff(
                from_agent=str(body.get("agent", "unknown")),
                summary=summary,
                project=str(body.get("project", "global")),
                to_agent=str(body.get("to_agent", "any")),
                next_actions=str(body.get("next_actions", "")),
                handles=body.get("handles") or None,
                client="session-hook",
            )
            self._send_json(res)
            return

        self._send_json({"ok": False, "error": "NOT_FOUND"}, status=404)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/mcp":
            sid = self.headers.get("Mcp-Session-Id", "")
            self.server.sessions.discard(sid)
            self.send_response(204)
            self.end_headers()
            return
        if not path.startswith("/api/"):
            self._send_json({"ok": False, "error": "NOT_FOUND"}, status=404)
            return
        if not self._check_auth():
            return
        if path.startswith("/api/memories/"):
            mid = urllib.parse.unquote(path.split("/api/memories/", 1)[1])
            res = self.server.kernel.store.retract_memory(mid)
            self._send_json(res, status=200 if res.get("ok") else 404)
            return
        self._send_json({"ok": False, "error": "NOT_FOUND"}, status=404)

    def _serve_sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q = self.server.kernel.store.subscribe()
        try:
            hello = json.dumps({"ok": True, "version": __version__})
            self.wfile.write(f"event: hello\ndata: {hello}\n\n".encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    item = q.get(timeout=15.0)
                    line = f"event: {item['event']}\ndata: {json.dumps(item, default=str)}\n\n"
                    self.wfile.write(line.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.server.kernel.store.unsubscribe(q)


def create_http_server(kernel: UnifiedKernel, host: str | None = None, port: int | None = None) -> tuple[UnifiedHTTPServer, str]:
    bind_host = host or kernel.config.host
    bind_port = kernel.config.port if port is None else port
    token = kernel.config.load_or_create_token()
    kernel.start_janitor()
    srv = UnifiedHTTPServer((bind_host, bind_port), kernel=kernel, api_token=token)
    return srv, token


def serve_http(kernel: UnifiedKernel, host: str | None = None, port: int | None = None) -> int:
    srv, _token = create_http_server(kernel, host=host, port=port)
    bind_host, bind_port = srv.server_address[0], srv.server_address[1]
    print(f"[uae] Unified MCP + Dashboard live at http://{bind_host}:{bind_port}/ (MCP endpoint: /mcp)", flush=True)
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        kernel.close()
    return 0
