"""Optional Tier-2 semantic memory plugin (Qdrant + CPU ONNX; gracefully offline when deps absent)."""

from __future__ import annotations

import importlib.util
from typing import Any

from unified_agent_env.plugins.sdk import PluginManifest, UAEPlugin


class SemanticMemoryPlugin(UAEPlugin):
    def __init__(self, manifest: PluginManifest):
        self.manifest = manifest
        self.available = bool(
            importlib.util.find_spec("fastembed") and importlib.util.find_spec("qdrant_client")
        )

    def register_tools(self) -> dict[str, dict[str, Any]]:
        return {
            "semantic_status": {
                "description": "Check whether optional CPU ONNX + Qdrant Tier-2 semantic memory is available.",
                "mode": "read",
                "schema": {"type": "object", "properties": {}},
                "handler": lambda _args: {
                    "tier2_available": self.available,
                    "fallback_active": "sqlite_fts5",
                },
            }
        }


def create_plugin(manifest: PluginManifest) -> UAEPlugin:
    return SemanticMemoryPlugin(manifest)
