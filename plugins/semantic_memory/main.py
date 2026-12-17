"""Optional Tier-2 semantic memory plugin (live Qdrant HTTP probe + optional CPU ONNX; gracefully offline to FTS5)."""

from __future__ import annotations

import importlib.util
import json
import urllib.request
from typing import Any

from unified_agent_env.plugins.sdk import PluginManifest, UAEPlugin


class SemanticMemoryPlugin(UAEPlugin):
    def __init__(self, manifest: PluginManifest):
        self.manifest = manifest
        self._kernel: Any = None
        self.onnx_available = bool(importlib.util.find_spec("fastembed"))
        self.qdrant_sdk_available = bool(importlib.util.find_spec("qdrant_client"))

    def on_load(self, kernel: Any) -> None:
        self._kernel = kernel

    def _probe_qdrant(self) -> dict[str, Any]:
        url = self._kernel.config.qdrant_url.rstrip("/") if self._kernel else "http://127.0.0.1:16333"
        try:
            with urllib.request.urlopen(f"{url}/collections", timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            names = [c.get("name", "") for c in data.get("result", {}).get("collections", [])]
            return {"reachable": True, "url": url, "collections": names}
        except Exception:
            return {"reachable": False, "url": url, "collections": []}

    def register_tools(self) -> dict[str, dict[str, Any]]:
        return {
            "semantic_status": {
                "description": "Check Tier-2 Qdrant reachability, collections, and CPU ONNX embedder availability.",
                "mode": "read",
                "schema": {"type": "object", "properties": {}},
                "handler": lambda _args: {
                    "tier2_onnx_available": self.onnx_available,
                    "tier2_sdk_available": self.qdrant_sdk_available,
                    "qdrant": self._probe_qdrant(),
                    "fallback_active": "sqlite_fts5",
                },
            }
        }


def create_plugin(manifest: PluginManifest) -> UAEPlugin:
    return SemanticMemoryPlugin(manifest)
