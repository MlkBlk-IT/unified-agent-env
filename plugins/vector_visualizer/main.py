"""Bounded memory & topology health inspector (distilled from Mcp-QadGraph without O(n^2) loops)."""

from __future__ import annotations

from collections import Counter
from typing import Any

from unified_agent_env.plugins.sdk import PluginManifest, UAEPlugin


class VectorVisualizerPlugin(UAEPlugin):
    def __init__(self, manifest: PluginManifest):
        self.manifest = manifest
        self._kernel: Any = None

    def on_load(self, kernel: Any) -> None:
        self._kernel = kernel

    def _inspect(self, _args: dict[str, Any]) -> dict[str, Any]:
        counts = self._kernel.store.counts()
        active_rows = self._kernel.store.list_memories(status="active", limit=200)
        by_prov = Counter(r["provenance"] for r in active_rows)
        by_type = Counter(r["type"] for r in active_rows)
        by_proj = Counter(r["project"] for r in active_rows)
        return {
            "active_memories": counts["memories_active"],
            "superseded_memories": counts["memories_superseded"],
            "retracted_memories": counts["memories_retracted"],
            "open_handoffs": counts["handoffs_open"],
            "active_leases": counts["leases_active"],
            "handles_total": counts["handles_total"],
            "indexed_tools": counts["tools_total"],
            "quarantined_tools": counts["tools_quarantined"],
            "by_provenance": dict(by_prov),
            "by_type": dict(by_type),
            "top_projects": dict(by_proj.most_common(10)),
        }

    def register_tools(self) -> dict[str, dict[str, Any]]:
        return {
            "inspect_memory_health": {
                "description": "Summarize active/superseded/retracted memories, provenance mix, and indexed tools.",
                "mode": "read",
                "schema": {"type": "object", "properties": {}},
                "handler": self._inspect,
            }
        }


def create_plugin(manifest: PluginManifest) -> UAEPlugin:
    return VectorVisualizerPlugin(manifest)
