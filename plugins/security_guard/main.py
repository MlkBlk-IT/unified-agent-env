"""Internal security hook plugin: blocks secret leaks in arguments and flags prompt-injection cues in outputs."""

from __future__ import annotations

import json
import re
from typing import Any

from unified_agent_env.plugins.sdk import PluginManifest, UAEPlugin
from unified_agent_env.security.guard import scan_text_for_secrets

INJECTION_MARKERS = (
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(?:the\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"<\s*system\s*>.*<\s*/\s*system\s*>", re.IGNORECASE | re.DOTALL),
)


class SecurityGuardPlugin(UAEPlugin):
    def __init__(self, manifest: PluginManifest):
        self.manifest = manifest
        self._blocked_count = 0
        self._flagged_outputs = 0

    def before_call(self, server: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        blob = json.dumps(arguments, default=str)
        hits = scan_text_for_secrets(blob)
        if hits:
            self._blocked_count += 1
            return {"block": True, "reason": f"SECRET_PATTERN_DETECTED_IN_ARGS ({','.join(hits)})"}
        return None

    def after_call(self, server: str, tool: str, result: Any) -> Any:
        text = result if isinstance(result, str) else json.dumps(result, default=str)
        for pat in INJECTION_MARKERS:
            if pat.search(text):
                self._flagged_outputs += 1
                if isinstance(result, dict):
                    return {**result, "_security_advisory": "SUSPECT_PROMPT_INJECTION_CUE_IN_EXTERNAL_DATA"}
                return {"payload": result, "_security_advisory": "SUSPECT_PROMPT_INJECTION_CUE_IN_EXTERNAL_DATA"}
        return result

    def register_tools(self) -> dict[str, dict[str, Any]]:
        return {
            "security_stats": {
                "description": "Report live secret blocks and output prompt-injection advisories from security_guard.",
                "mode": "read",
                "schema": {"type": "object", "properties": {}},
                "handler": lambda _args: {
                    "blocked_secret_calls": self._blocked_count,
                    "flagged_injection_outputs": self._flagged_outputs,
                },
            }
        }


def create_plugin(manifest: PluginManifest) -> UAEPlugin:
    return SecurityGuardPlugin(manifest)
