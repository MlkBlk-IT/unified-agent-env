"""Content-addressed artifact handle plugin (KYRX primitive: pass short SHA-256 handles, not raw transcripts)."""

from __future__ import annotations

from typing import Any

from unified_agent_env.plugins.sdk import PluginManifest, UAEPlugin


class HandlesStorePlugin(UAEPlugin):
    def __init__(self, manifest: PluginManifest):
        self.manifest = manifest
        self._kernel: Any = None

    def on_load(self, kernel: Any) -> None:
        self._kernel = kernel

    def register_tools(self) -> dict[str, dict[str, Any]]:
        return {
            "put_handle": {
                "description": "Store large text/diff/log under a short SHA-256 handle for cross-agent handoffs.",
                "mode": "exec",
                "schema": {
                    "type": "object",
                    "required": ["content"],
                    "properties": {
                        "content": {"type": "string"},
                        "kind": {"type": "string", "default": "artifact"},
                        "summary": {"type": "string"},
                    },
                },
                "handler": lambda args: self._kernel.store.put_handle(
                    content=str(args.get("content", "")),
                    kind=str(args.get("kind", "artifact")),
                    summary=str(args.get("summary", "")),
                ),
            },
            "get_handle": {
                "description": "Retrieve stored content by its short content-addressed handle ID.",
                "mode": "read",
                "schema": {"type": "object", "required": ["handle_id"], "properties": {"handle_id": {"type": "string"}}},
                "handler": lambda args: self._kernel.store.get_handle(str(args.get("handle_id", ""))),
            },
            "list_handles": {
                "description": "List recent content-addressed artifact handles stored in brain.db.",
                "mode": "read",
                "schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}},
                "handler": lambda args: {"handles": self._kernel.store.list_handles(int(args.get("limit", 20) or 20))},
            },
        }


def create_plugin(manifest: PluginManifest) -> UAEPlugin:
    return HandlesStorePlugin(manifest)
