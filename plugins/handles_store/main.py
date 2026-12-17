"""Content-addressed artifact handle plugin (KYRX primitive: pass handles, not transcripts)."""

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
                "schema": {"type": "object", "properties": {"content": {"type": "string"}, "summary": {"type": "string"}}},
                "handler": lambda args: self._kernel.store.put_handle(
                    content=str(args.get("content", "")),
                    kind=str(args.get("kind", "artifact")),
                    summary=str(args.get("summary", "")),
                ),
            },
            "get_handle": {
                "description": "Retrieve stored content by its short content-addressed handle ID.",
                "mode": "read",
                "schema": {"type": "object", "properties": {"handle_id": {"type": "string"}}},
                "handler": lambda args: self._kernel.store.get_handle(str(args.get("handle_id", ""))),
            },
        }


def create_plugin(manifest: PluginManifest) -> UAEPlugin:
    return HandlesStorePlugin(manifest)
