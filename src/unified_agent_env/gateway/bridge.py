"""Real external MCP bridge: lazy-start STDIO child processes & Streamable HTTP clients with env allowlist."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from unified_agent_env import __version__

SAFE_BASE_ENV_KEYS = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "APPDATA",
    "PYTHONUTF8",
)


def build_child_env(server_cfg: dict[str, Any], default_inherit_env: bool = False) -> dict[str, str]:
    """Fail-closed environment builder: never leak unrelated host secrets to external MCP servers."""
    inherit = bool(server_cfg.get("inherit_env", default_inherit_env))
    if inherit:
        env = dict(os.environ)
    else:
        env = {k: os.environ[k] for k in SAFE_BASE_ENV_KEYS if k in os.environ}
        for key in server_cfg.get("env_allowlist", []):
            if key in os.environ:
                env[key] = os.environ[key]
    for k, v in (server_cfg.get("env") or {}).items():
        env[str(k)] = str(v)
    env.setdefault("PYTHONUTF8", "1")
    return env


class MCPBridgeTimeout(TimeoutError):
    pass


class StdioMCPClient:
    """Zero-dep JSON-RPC 2.0 MCP client over STDIO (supports NDJSON & Content-Length framing)."""

    def __init__(self, server_name: str, cfg: dict[str, Any], default_inherit_env: bool = False):
        self.server_name = server_name
        self.cfg = cfg
        self.default_inherit_env = default_inherit_env
        self._proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._reader: threading.Thread | None = None
        self._initialized = False

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc and self._proc.poll() is None else None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, timeout_sec: float = 20.0) -> None:
        with self._lock:
            if self.running and self._initialized:
                return
            self.stop()
            cmd = [str(self.cfg["command"]), *[str(a) for a in self.cfg.get("args", [])]]
            cwd = self.cfg.get("cwd") or None
            env = build_child_env(self.cfg, self.default_inherit_env)
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=cwd,
                env=env,
            )
            self._reader = threading.Thread(target=self._read_loop, daemon=True, name=f"uae-stdio-{self.server_name}")
            self._reader.start()

        # Perform MCP handshake outside the write lock
        self.request(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "unified-agent-env", "version": __version__},
            },
            timeout_sec=timeout_sec,
        )
        self.notify("notifications/initialized", {})
        self._initialized = True

    def _read_loop(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        stream = proc.stdout
        while True:
            try:
                line = stream.readline()
            except Exception:
                break
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue
            payload: bytes | None = None
            if stripped.lower().startswith(b"content-length:"):
                try:
                    length = int(stripped.split(b":", 1)[1].strip())
                    # consume remaining headers until blank line
                    while True:
                        hdr = stream.readline()
                        if not hdr or hdr in (b"\r\n", b"\n"):
                            break
                    payload = stream.read(length)
                except Exception:
                    continue
            elif stripped.startswith(b"{"):
                payload = stripped
            else:
                continue

            if not payload:
                continue
            try:
                msg = json.loads(payload.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                continue
            req_id = msg.get("id")
            if req_id is not None:
                with self._lock:
                    waiter = self._pending.pop(req_id, None)
                if waiter is not None:
                    waiter.put(msg)

        # Wake any pending waiters on EOF
        with self._lock:
            for waiter in self._pending.values():
                waiter.put({"error": {"code": -32000, "message": f"child server {self.server_name} exited"}})
            self._pending.clear()
            self._initialized = False

    def _send(self, obj: dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin or self._proc.poll() is not None:
            raise RuntimeError(f"STDIO server {self.server_name} is not running")
        raw = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
        self._proc.stdin.write(raw)
        self._proc.stdin.flush()

    def notify(self, method: str, params: dict[str, Any]) -> None:
        with self._lock:
            self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method: str, params: dict[str, Any] | None = None, timeout_sec: float = 30.0) -> Any:
        waiter: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = waiter
            self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        try:
            resp = waiter.get(timeout=timeout_sec)
        except queue.Empty as exc:
            with self._lock:
                self._pending.pop(req_id, None)
            raise MCPBridgeTimeout(f"{self.server_name}/{method} timed out after {timeout_sec}s") from exc
        if "error" in resp:
            err = resp["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"MCP error from {self.server_name}: {msg}")
        return resp.get("result")

    def list_tools(self, timeout_sec: float = 20.0) -> list[dict[str, Any]]:
        self.start(timeout_sec=timeout_sec)
        res = self.request("tools/list", {}, timeout_sec=timeout_sec)
        return list((res or {}).get("tools", []))

    def call_tool(self, tool: str, arguments: dict[str, Any], timeout_sec: float = 30.0) -> Any:
        self.start(timeout_sec=timeout_sec)
        return self.request("tools/call", {"name": tool, "arguments": arguments}, timeout_sec=timeout_sec)

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        self._initialized = False
        if proc:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=2)
                    except Exception:
                        pass
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe:
                    try:
                        pipe.close()
                    except Exception:
                        pass


class HttpMCPClient:
    """Zero-dep Streamable HTTP MCP JSON-RPC 2.0 client (supports JSON + SSE responses)."""

    def __init__(self, server_name: str, cfg: dict[str, Any]):
        self.server_name = server_name
        self.cfg = cfg
        self.url = str(cfg["url"])
        self._next_id = 1
        self._session_id: str | None = None
        self._lock = threading.Lock()
        self._initialized = False

    @property
    def pid(self) -> int | None:
        return None

    @property
    def running(self) -> bool:
        return self._initialized

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": f"unified-agent-env/{__version__}",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        for hname, hval in (self.cfg.get("headers") or {}).items():
            headers[str(hname)] = str(hval)
        for hname, env_var in (self.cfg.get("headers_env") or {}).items():
            val = os.environ.get(str(env_var), "")
            if val:
                headers[str(hname)] = val
        return headers

    def _post(self, body: dict[str, Any], timeout_sec: float = 30.0) -> dict[str, Any]:
        req = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self._session_id = sid
                ctype = (resp.headers.get("Content-Type") or "").lower()
                raw = resp.read().decode("utf-8", errors="replace")
        except TimeoutError as exc:
            raise MCPBridgeTimeout(f"{self.server_name} HTTP call timed out after {timeout_sec}s") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise MCPBridgeTimeout(f"{self.server_name} HTTP call timed out after {timeout_sec}s") from exc
            raise RuntimeError(f"HTTP MCP error ({self.server_name}): {exc}") from exc

        if not raw.strip():
            return {}
        if "text/event-stream" in ctype:
            last_obj: dict[str, Any] = {}
            for line in raw.splitlines():
                if line.startswith("data:"):
                    chunk = line[5:].strip()
                    if chunk and chunk != "[DONE]":
                        try:
                            last_obj = json.loads(chunk)
                        except json.JSONDecodeError:
                            pass
            return last_obj
        return json.loads(raw)

    def start(self, timeout_sec: float = 20.0) -> None:
        if self._initialized:
            return
        self.request(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "unified-agent-env", "version": __version__},
            },
            timeout_sec=timeout_sec,
        )
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, timeout_sec=5.0)
        except Exception:
            pass
        self._initialized = True

    def request(self, method: str, params: dict[str, Any] | None = None, timeout_sec: float = 30.0) -> Any:
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
        resp = self._post({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}, timeout_sec=timeout_sec)
        if "error" in resp:
            err = resp["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"MCP error from {self.server_name}: {msg}")
        return resp.get("result")

    def list_tools(self, timeout_sec: float = 20.0) -> list[dict[str, Any]]:
        self.start(timeout_sec=timeout_sec)
        res = self.request("tools/list", {}, timeout_sec=timeout_sec)
        return list((res or {}).get("tools", []))

    def call_tool(self, tool: str, arguments: dict[str, Any], timeout_sec: float = 30.0) -> Any:
        self.start(timeout_sec=timeout_sec)
        return self.request("tools/call", {"name": tool, "arguments": arguments}, timeout_sec=timeout_sec)

    def stop(self) -> None:
        self._initialized = False
        self._session_id = None


class GatewayBridge:
    """Manages lazy external MCP child servers (STDIO + Streamable HTTP) with safe stop & indexing."""

    def __init__(self, servers: dict[str, dict[str, Any]], default_inherit_env: bool = False, default_timeout_sec: int = 30):
        self.servers = servers
        self.default_inherit_env = default_inherit_env
        self.default_timeout_sec = default_timeout_sec
        self._clients: dict[str, StdioMCPClient | HttpMCPClient] = {}
        self._lock = threading.RLock()

    def _get_or_create(self, server: str) -> StdioMCPClient | HttpMCPClient:
        with self._lock:
            if server in self._clients:
                return self._clients[server]
            cfg = self.servers.get(server)
            if not cfg:
                raise KeyError(f"External server not configured: {server}")
            if cfg.get("enabled") is False:
                raise RuntimeError(f"External server disabled: {server}")
            transport = str(cfg.get("transport", "http" if "url" in cfg else "stdio")).lower()
            client: StdioMCPClient | HttpMCPClient
            if transport in ("http", "streamable-http", "sse"):
                client = HttpMCPClient(server, cfg)
            else:
                client = StdioMCPClient(server, cfg, default_inherit_env=self.default_inherit_env)
            self._clients[server] = client
            return client

    def has_server(self, server: str) -> bool:
        return server in self.servers

    def is_running(self, server: str) -> bool:
        cli = self._clients.get(server)
        return bool(cli and cli.running)

    def pid_of(self, server: str) -> int | None:
        cli = self._clients.get(server)
        return cli.pid if cli else None

    def wake_and_list_tools(self, server: str) -> list[dict[str, Any]]:
        cli = self._get_or_create(server)
        timeout = float(self.servers.get(server, {}).get("timeout_sec", self.default_timeout_sec))
        return cli.list_tools(timeout_sec=timeout)

    def call_tool(self, server: str, tool: str, arguments: dict[str, Any]) -> Any:
        cli = self._get_or_create(server)
        timeout = float(self.servers.get(server, {}).get("timeout_sec", self.default_timeout_sec))
        return cli.call_tool(tool, arguments, timeout_sec=timeout)

    def stop_server(self, server: str) -> bool:
        with self._lock:
            cli = self._clients.pop(server, None)
        if cli:
            cli.stop()
            return True
        return False

    def close_all(self) -> None:
        with self._lock:
            items = list(self._clients.values())
            self._clients.clear()
        for cli in items:
            cli.stop()
