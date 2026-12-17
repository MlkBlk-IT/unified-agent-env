"""Cross-platform host/process RAM monitor & child MCP lifecycle manager (lazy-start, idle-stop, kill-switch)."""

from __future__ import annotations

import ctypes
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable


def get_host_ram_stats() -> dict[str, float]:
    """Read host RAM and current process RSS with zero external deps (Windows ctypes / Linux /proc / psutil)."""
    rss_mb = 0.0
    host_pct = 0.0
    used_gb = 0.0
    total_gb = 0.0

    if sys.platform == "win32":
        try:
            from ctypes import wintypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wintypes.DWORD),
                    ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            ms = _MEMORYSTATUSEX()
            ms.dwLength = ctypes.sizeof(ms)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                total_gb = round(ms.ullTotalPhys / (1024**3), 2)
                used_gb = round((ms.ullTotalPhys - ms.ullAvailPhys) / (1024**3), 2)
                host_pct = round(((ms.ullTotalPhys - ms.ullAvailPhys) / max(1, ms.ullTotalPhys)) * 100, 1)

            rss_mb = get_pid_rss_mb(os.getpid())
        except Exception:
            pass
    else:
        try:
            if os.path.exists("/proc/meminfo"):
                meminfo: dict[str, int] = {}
                with open("/proc/meminfo", encoding="utf-8") as fh:
                    for line in fh:
                        parts = line.split()
                        if len(parts) >= 2:
                            meminfo[parts[0].rstrip(":")] = int(parts[1])
                total_kb = meminfo.get("MemTotal", 0)
                avail_kb = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
                if total_kb > 0:
                    total_gb = round(total_kb / (1024**2), 2)
                    used_gb = round((total_kb - avail_kb) / (1024**2), 2)
                    host_pct = round(((total_kb - avail_kb) / total_kb) * 100, 1)
            rss_mb = get_pid_rss_mb(os.getpid())
        except Exception:
            pass

    if total_gb == 0.0:
        try:
            import psutil  # type: ignore[import-untyped]

            vm = psutil.virtual_memory()
            total_gb = round(vm.total / (1024**3), 2)
            used_gb = round(vm.used / (1024**3), 2)
            host_pct = round(vm.percent, 1)
            rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 1)
        except Exception:
            pass

    return {
        "process_rss_mb": rss_mb,
        "host_ram_pct": host_pct,
        "host_ram_used_gb": used_gb,
        "host_ram_total_gb": total_gb,
    }


def get_pid_rss_mb(pid: int | None) -> float:
    if not pid or pid <= 0:
        return 0.0
    if sys.platform == "win32":
        try:
            from ctypes import wintypes

            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            k32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(pmc)

            if pid == os.getpid():
                k32.GetCurrentProcess.restype = ctypes.c_void_p
                hproc = k32.GetCurrentProcess()
                if psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
                    return round(pmc.WorkingSetSize / (1024 * 1024), 1)
                return 0.0

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            PROCESS_VM_READ = 0x0010
            k32.OpenProcess.restype = ctypes.c_void_p
            hproc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
            if not hproc:
                return 0.0
            try:
                if psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
                    return round(pmc.WorkingSetSize / (1024 * 1024), 1)
            finally:
                k32.CloseHandle(hproc)
        except Exception:
            pass
    else:
        status_path = f"/proc/{pid}/status"
        if os.path.exists(status_path):
            try:
                with open(status_path, encoding="utf-8") as fh:
                    for line in fh:
                        if line.startswith("VmRSS:"):
                            kb = int(line.split()[1])
                            return round(kb / 1024, 1)
            except Exception:
                pass
    try:
        import psutil  # type: ignore[import-untyped]

        return round(psutil.Process(pid).memory_info().rss / (1024 * 1024), 1)
    except Exception:
        return 0.0


@dataclass
class ChildState:
    server: str
    running: bool = False
    pid: int | None = None
    transport: str = "plugin"
    pinned: bool = False
    rss_mb: float = 0.0
    last_used: float = field(default_factory=time.monotonic)
    started_at: float = 0.0
    calls: int = 0
    kills: int = 0
    last_error: str = ""


class LifecycleManager:
    """Tracks lazy server lifecycles, enforces RAM kill-switch, and provides honest TIMEOUT_UNKNOWN_STATE."""

    def __init__(
        self,
        per_child_mb: int = 350,
        idle_shutdown_sec: int = 180,
        soft_ram_pct: int = 35,
        hard_ram_pct: int = 45,
        on_stop: Callable[[str, str, float, float], None] | None = None,
    ):
        self.per_child_mb = per_child_mb
        self.idle_shutdown_sec = idle_shutdown_sec
        self.soft_ram_pct = soft_ram_pct
        self.hard_ram_pct = hard_ram_pct
        self._on_stop = on_stop
        self._children: dict[str, ChildState] = {}

    def touch(
        self,
        server: str,
        rss_mb: float = 0.0,
        pid: int | None = None,
        transport: str | None = None,
        pinned: bool | None = None,
    ) -> ChildState:
        st = self._children.setdefault(server, ChildState(server=server))
        now = time.monotonic()
        if not st.running:
            st.started_at = now
        st.running = True
        st.last_used = now
        st.calls += 1
        if pid is not None:
            st.pid = pid
        if transport is not None:
            st.transport = transport
        if pinned is not None:
            st.pinned = pinned
        if rss_mb > 0:
            st.rss_mb = rss_mb
        elif st.pid:
            measured = get_pid_rss_mb(st.pid)
            if measured > 0:
                st.rss_mb = measured
        return st

    def mark_stopped(self, server: str, reason: str = "stopped") -> None:
        st = self._children.get(server)
        if st:
            st.running = False
            st.pid = None
            st.rss_mb = 0.0
            if reason:
                st.last_error = reason if reason.startswith("error:") else ""

    def set_pinned(self, server: str, pinned: bool) -> None:
        st = self._children.setdefault(server, ChildState(server=server))
        st.pinned = pinned

    def sweep(self) -> list[str]:
        now = time.monotonic()
        host = get_host_ram_stats()
        host_pct = host["host_ram_pct"]
        stopped: list[str] = []

        for srv, st in list(self._children.items()):
            if not st.running:
                continue
            if st.pid:
                measured = get_pid_rss_mb(st.pid)
                if measured > 0:
                    st.rss_mb = measured
            over_ram = st.rss_mb > self.per_child_mb
            is_idle = (not st.pinned) and ((now - st.last_used) >= self.idle_shutdown_sec)
            hard_host = (st.pid is not None) and (host_pct >= self.hard_ram_pct) and ((now - st.last_used) >= 15)
            if over_ram or is_idle or hard_host:
                reason = "ram_child_cap" if over_ram else ("ram_host_hard_cap" if hard_host else "idle_shutdown")
                st.running = False
                if over_ram or hard_host:
                    st.kills += 1
                if self._on_stop:
                    self._on_stop(srv, reason, st.rss_mb, host_pct)
                st.pid = None
                st.rss_mb = 0.0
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
        now = time.monotonic()
        out: dict[str, Any] = {}
        for srv, st in self._children.items():
            if st.running and st.pid:
                measured = get_pid_rss_mb(st.pid)
                if measured > 0:
                    st.rss_mb = measured
            out[srv] = {
                "running": st.running,
                "pid": st.pid,
                "transport": st.transport,
                "pinned": st.pinned,
                "rss_mb": st.rss_mb,
                "calls": st.calls,
                "kills": st.kills,
                "idle_sec": round(max(0.0, now - st.last_used), 1) if st.running else 0.0,
                "last_error": st.last_error,
            }
        return out
