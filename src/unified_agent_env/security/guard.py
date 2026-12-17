"""Structural security guard: fail-closed unknown denial, drift quarantine, read/exec split, loop guard & secret scan."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

READ_PREFIXES = (
    "get_",
    "list_",
    "read_",
    "search_",
    "find_",
    "describe_",
    "show_",
    "status",
    "health",
    "inspect_",
    "query_",
    "fetch_",
    "check_",
    "recall",
    "discover",
)
MUTATING_KEYWORDS = (
    "write",
    "delete",
    "remove",
    "create",
    "update",
    "push",
    "exec",
    "run",
    "kill",
    "drop",
    "set_",
    "post_",
    "put_",
    "patch_",
    "merge",
    "deploy",
    "send",
    "approve",
    "flush",
)

SECRET_REGEXES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_pat", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("openai_or_sk_key", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z ]+ PRIVATE KEY-----")),
    ("bearer_jwt", re.compile(r"eyJ[A-Za-z0-9_-]{12,}\.eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}")),
)


def scan_text_for_secrets(text: str) -> list[str]:
    hits: list[str] = []
    for label, pat in SECRET_REGEXES:
        if pat.search(text):
            hits.append(label)
    return hits


def classify_tool_mode(name: str, annotations: dict[str, Any] | None = None) -> str:
    ann = annotations or {}
    if ann.get("destructiveHint") is True:
        return "exec"
    if ann.get("readOnlyHint") is True:
        return "read"
    low = name.lower()
    if any(k in low for k in MUTATING_KEYWORDS):
        return "exec"
    if low.startswith(READ_PREFIXES):
        return "read"
    return "exec"  # Fail-closed default


def frame_untrusted_output(source: str, payload: Any) -> dict[str, Any]:
    """CaMeL-inspired framing so callers never confuse tool/memory output with trusted instructions."""
    return {
        "trust_level": "untrusted_external_data",
        "source": source,
        "data": payload,
    }


@dataclass
class GuardDecision:
    allowed: bool
    reason: str = ""


class SecurityGuard:
    def __init__(self, fail_closed: bool = True, max_consecutive_failures: int = 3):
        self.fail_closed = fail_closed
        self.max_consecutive_failures = max_consecutive_failures
        self._failure_streaks: dict[str, int] = defaultdict(int)

    def authorize_call(
        self,
        tool_record: dict[str, Any] | None,
        requested_channel: str,
        auto_routed: bool = False,
    ) -> GuardDecision:
        if tool_record is None:
            if self.fail_closed:
                return GuardDecision(False, "DENIED_FAIL_CLOSED: unknown tool not in catalog")
            return GuardDecision(True, "allowed_unregistered")
        if tool_record.get("quarantined"):
            return GuardDecision(False, f"QUARANTINED_DRIFT: schema changed for {tool_record['tool_key']}")
        mode = tool_record.get("mode", "exec")
        if requested_channel == "read" and mode != "read":
            return GuardDecision(False, f"MODE_MISMATCH: {tool_record['tool_key']} requires mcp_exec")
        if auto_routed and requested_channel == "exec":
            return GuardDecision(False, "NO_AUTO_EXEC: explicit server and tool required for mutating calls")
        sig = f"{tool_record['tool_key']}:{requested_channel}"
        if self._failure_streaks[sig] >= self.max_consecutive_failures:
            return GuardDecision(False, f"LOOP_GUARD_OPEN: {sig} failed {self._failure_streaks[sig]} times in a row")
        return GuardDecision(True, "ok")

    def record_outcome(self, tool_key: str, channel: str, ok: bool) -> None:
        sig = f"{tool_key}:{channel}"
        if ok:
            self._failure_streaks[sig] = 0
        else:
            self._failure_streaks[sig] += 1

    def reset_circuit(self, tool_key: str | None = None) -> int:
        if not tool_key:
            n = len(self._failure_streaks)
            self._failure_streaks.clear()
            return n
        removed = 0
        for sig in list(self._failure_streaks.keys()):
            if sig.startswith(f"{tool_key}:") or sig == tool_key:
                del self._failure_streaks[sig]
                removed += 1
        return removed

    def circuit_snapshot(self) -> dict[str, int]:
        return {k: v for k, v in self._failure_streaks.items() if v > 0}
