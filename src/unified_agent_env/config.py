"""Portable configuration and path resolution (zero hardcoded user paths)."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def default_home() -> Path:
    env_home = os.environ.get("UAE_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return (Path(xdg).expanduser() / "unified-agent-env").resolve()
    return (Path.home() / ".unified-agent-env").resolve()


@dataclass
class UAEConfig:
    home: Path = field(default_factory=default_home)
    host: str = "127.0.0.1"
    port: int = 8790
    soft_ram_pct: int = 35
    hard_ram_pct: int = 45
    per_child_mb: int = 350
    idle_shutdown_sec: int = 180
    max_output_chars: int = 6000
    fail_closed: bool = True
    quarantine_on_drift: bool = True
    pinned_servers: list[str] = field(default_factory=list)
    enabled_plugins: list[str] = field(
        default_factory=lambda: [
            "security_guard",
            "handles_store",
            "semantic_memory",
            "vector_visualizer",
        ]
    )
    servers: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def db_path(self) -> Path:
        return self.home / "data" / "brain.db"

    @property
    def warm_state_path(self) -> Path:
        return self.home / "data" / "ACTIVE_STATE.md"

    @property
    def config_path(self) -> Path:
        return self.home / "config.json"

    def ensure_dirs(self) -> None:
        (self.home / "data").mkdir(parents=True, exist_ok=True)
        (self.home / "plugins").mkdir(parents=True, exist_ok=True)


def load_config(path: Path | None = None, home: Path | None = None) -> UAEConfig:
    base_home = home or default_home()
    cfg_file = path or (base_home / "config.json")
    cfg = UAEConfig(home=base_home)
    if not cfg_file.exists():
        return cfg
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    cfg.host = raw.get("host", cfg.host)
    cfg.port = int(raw.get("port", cfg.port))
    ram = raw.get("ram", {})
    cfg.soft_ram_pct = int(ram.get("soft_host_pct", cfg.soft_ram_pct))
    cfg.hard_ram_pct = int(ram.get("hard_host_pct", cfg.hard_ram_pct))
    cfg.per_child_mb = int(ram.get("per_child_mb", cfg.per_child_mb))
    cfg.idle_shutdown_sec = int(ram.get("idle_shutdown_sec", cfg.idle_shutdown_sec))
    gw = raw.get("gateway", {})
    cfg.max_output_chars = int(gw.get("max_output_chars", cfg.max_output_chars))
    cfg.fail_closed = bool(gw.get("fail_closed_unknown_tools", cfg.fail_closed))
    cfg.quarantine_on_drift = bool(gw.get("quarantine_on_schema_drift", cfg.quarantine_on_drift))
    cfg.pinned_servers = list(gw.get("pinned_servers", []))
    cfg.enabled_plugins = list(raw.get("plugins", {}).get("enabled", cfg.enabled_plugins))
    cfg.servers = dict(raw.get("servers", {}))
    return cfg


def backup_file(target: Path) -> Path | None:
    if not target.exists():
        return None
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    bak = target.with_name(f"{target.name}.bak.{ts}")
    shutil.copy2(target, bak)
    return bak
