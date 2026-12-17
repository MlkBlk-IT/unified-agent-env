"""Bounded memory health inspector (distilled from Mcp-QadGraph without O(n^2) pure-Python caps)."""

from __future__ import annotations

from typing import Any

from unified_agent_env.plugins.sdk import PluginManifest, UAEPlugin


class VectorVisualizerPlugin(UAEPlugin):
    def __init__(self, manifest: PluginManifest):
        self.manifest = manifest
        self._kernel: Any = None

    def on_load(self, kernel: Any) -> None:
        self._kernel = kernel

    def _inspect(self, _args: dict[str, Any]) -> dict[str, Any]:
        active = self._kernel.store.recall(limit=100, include_superseded=False)["memories"]
        all_rows = self._kernel.store.recall(limit=200, include_superseded=True)["memories"]
        return {
            "active_memories": len(active),
            "superseded_memories": max(0, len(all_rows) - len(active)),
            "indexed_tools": len(self._kernel.store.list_tools()),
        }

    def register_tools(self) -> dict[str, dict[str, Any]]:
        return {
            "inspect_memory_health": {
                "description": "Summarize active vs superseded memories and indexed tools for the unified dashboard.",
                "mode": "read",
                "schema": {"type": "object", "properties": {}},
                "handler": self._inspect,
            }
        }


def create_plugin(manifest: PluginManifest) -> UAEPlugin:
    return VectorVisualizerPlugin(manifest)
