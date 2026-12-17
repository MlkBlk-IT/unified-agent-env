"""Internal security hook plugin: blocks accidental secret patterns in arguments."""

from __future__ import annotations

import json
import re
from typing import Any

from unified_agent_env.plugins.sdk import PluginManifest, UAEPlugin

SECRET_PATTERNS = (
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]+ PRIVATE KEY-----"),
)


class SecurityGuardPlugin(UAEPlugin):
    def __init__(self, manifest: PluginManifest):
        self.manifest = manifest

    def before_call(self, server: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        blob = json.dumps(arguments, default=str)
        for pat in SECRET_PATTERNS:
            if pat.search(blob):
                return {"block": True, "reason": "SECRET_PATTERN_DETECTED_IN_ARGS"}
        return None


def create_plugin(manifest: PluginManifest) -> UAEPlugin:
    return SecurityGuardPlugin(manifest)
