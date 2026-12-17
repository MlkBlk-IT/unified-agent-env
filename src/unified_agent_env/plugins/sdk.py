"""Minimal Plugin & Hook SDK for the Unified AI Agent Environment microkernel."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class PluginManifest:
    name: str
    version: str
    kind: str  # internal | hook | external_mcp | visualizer
    description: str = ""
    mode: str = "read"  # read | exec
    optional: bool = False
    entry: str = "main.py"
    permissions: list[str] = field(default_factory=list)


class UAEPlugin:
    """Base class for crash-isolated microkernel plugins."""

    manifest: PluginManifest

    def on_load(self, kernel: Any) -> None:
        pass

    def register_tools(self) -> dict[str, dict[str, Any]]:
        """Return {tool_name: {'description': str, 'schema': dict, 'mode': 'read'|'exec', 'handler': Callable}}."""
        return {}

    def before_call(self, server: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """Return None to continue, or {'block': True, 'reason': str} to deny."""
        return None

    def after_call(self, server: str, tool: str, result: Any) -> Any:
        return result

    def on_drift(self, tool_key: str, old_hash: str, new_hash: str) -> None:
        pass
