"""Crash-isolated dynamic plugin loader with hot-reload support."""

from __future__ import annotations

import importlib.util
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from unified_agent_env.plugins.sdk import PluginManifest, UAEPlugin


@dataclass
class LoadedPlugin:
    manifest: PluginManifest
    instance: UAEPlugin | None
    status: str  # active | disabled | error
    error: str = ""


class PluginManager:
    def __init__(self, plugin_dirs: list[Path], enabled: list[str] | None = None):
        self.plugin_dirs = plugin_dirs
        self.enabled = set(enabled) if enabled is not None else None
        self.plugins: dict[str, LoadedPlugin] = {}

    def reload(self, kernel: Any) -> dict[str, str]:
        self.plugins.clear()
        summary: dict[str, str] = {}
        for pdir in self.plugin_dirs:
            if not pdir.exists():
                continue
            for manifest_file in sorted(pdir.glob("*/plugin.json")):
                loaded = self._load_one(manifest_file, kernel)
                self.plugins[loaded.manifest.name] = loaded
                summary[loaded.manifest.name] = loaded.status
        return summary

    def _load_one(self, manifest_file: Path, kernel: Any) -> LoadedPlugin:
        raw = json.loads(manifest_file.read_text(encoding="utf-8"))
        manifest = PluginManifest(
            name=raw["name"],
            version=raw.get("version", "0.1.0"),
            kind=raw.get("kind", "internal"),
            description=raw.get("description", ""),
            mode=raw.get("mode", "read"),
            optional=bool(raw.get("optional", False)),
            entry=raw.get("entry", "main.py"),
            permissions=list(raw.get("permissions", [])),
        )
        if self.enabled is not None and manifest.name not in self.enabled:
            return LoadedPlugin(manifest=manifest, instance=None, status="disabled")
        entry_path = manifest_file.parent / manifest.entry
        if not entry_path.exists():
            return LoadedPlugin(manifest=manifest, instance=None, status="error", error=f"missing {manifest.entry}")
        try:
            spec = importlib.util.spec_from_file_location(f"uae_plugin_{manifest.name}", entry_path)
            if not spec or not spec.loader:
                raise RuntimeError("failed to create module spec")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            factory = getattr(mod, "create_plugin", None)
            if not callable(factory):
                raise RuntimeError("plugin missing create_plugin(manifest) factory")
            inst = factory(manifest)
            inst.manifest = manifest
            inst.on_load(kernel)
            return LoadedPlugin(manifest=manifest, instance=inst, status="active")
        except Exception as exc:  # Crash isolation: a broken plugin never kills the kernel
            return LoadedPlugin(manifest=manifest, instance=None, status="error", error=str(exc))

    def active_instances(self) -> list[UAEPlugin]:
        return [lp.instance for lp in self.plugins.values() if lp.status == "active" and lp.instance is not None]

    def report(self) -> list[dict[str, Any]]:
        return [
            {
                "name": lp.manifest.name,
                "version": lp.manifest.version,
                "kind": lp.manifest.kind,
                "status": lp.status,
                "error": lp.error,
                "description": lp.manifest.description,
            }
            for lp in self.plugins.values()
        ]
