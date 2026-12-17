"""Child MCP server lifecycle contract: lazy-start, idle-stop, RAM kill-switch, honest timeouts."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ChildState:
    server: str
    running: bool = False
    rss_mb: float = 0.0
    last_used: float = field(default_factory=time.monotonic)
    kills: int = 0


class LifecycleManager:
    """Tracks lazy server lifecycles and enforces honest TIMEOUT_UNKNOWN_STATE semantics."""

    def __init__(self, per_child_mb: int = 350, idle_shutdown_sec: int = 180):
        self.per_child_mb = per_child_mb
        self.idle_shutdown_sec = idle_shutdown_sec
        self._children: dict[str, ChildState] = {}

    def touch(self, server: str, rss_mb: float = 0.0) -> ChildState:
        st = self._children.setdefault(server, ChildState(server=server))
        st.running = True
        st.last_used = time.monotonic()
        if rss_mb > 0:
            st.rss_mb = rss_mb
        return st

    def sweep(self) -> list[str]:
        now = time.monotonic()
        stopped: list[str] = []
        for srv, st in self._children.items():
            if not st.running:
                continue
            over_ram = st.rss_mb > self.per_child_mb
            is_idle = (now - st.last_used) >= self.idle_shutdown_sec
            if over_ram or is_idle:
                st.running = False
                if over_ram:
                    st.kills += 1
                stopped.append(srv)
        return stopped

    @staticmethod
    def timeout_response(server: str, tool: str, mutating: bool) -> dict[str, Any]:
        return {
            "ok": False,
            "error_code": "TIMEOUT_UNKNOWN_STATE",
            "server": server,
            "tool": tool,
            "safe_to_retry": not mutating,
            "message": "Call timed out; remote side-effect state is UNKNOWN. Do NOT blindly retry mutating calls.",
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            srv: {"running": st.running, "rss_mb": st.rss_mb, "kills": st.kills}
            for srv, st in self._children.items()
        }
