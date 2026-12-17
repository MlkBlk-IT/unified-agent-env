"""Portable configuration, token management, and safe backup helpers (zero hardcoded user paths)."""

from __future__ import annotations

import json
import os
import secrets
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
    cache_ttl_sec: int = 120
    call_timeout_sec: int = 30
    default_inherit_env: bool = False
    fail_closed: bool = True
    quarantine_on_drift: bool = True
    pinned_servers: list[str] = field(default_factory=list)
    qdrant_url: str = "http://127.0.0.1:16333"
    qdrant_collection: str = "unified_memory"
    semantic_enabled: bool = False
    onnx_idle_unload_sec: int = 60
    default_lease_ttl_min: int = 15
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

    @property
    def token_path(self) -> Path:
        return self.home / "data" / "api-token"

    def ensure_dirs(self) -> None:
        (self.home / "data").mkdir(parents=True, exist_ok=True)
        (self.home / "plugins").mkdir(parents=True, exist_ok=True)

    def load_or_create_token(self) -> str:
        env_tok = os.environ.get("UAE_API_TOKEN", "").strip()
        if len(env_tok) >= 24:
            return env_tok
        self.ensure_dirs()
        if self.token_path.exists():
            tok = self.token_path.read_text(encoding="utf-8").strip()
            if len(tok) >= 24:
                return tok
        tok = secrets.token_hex(24)
        self.token_path.write_text(tok + "\n", encoding="utf-8")
        try:
            os.chmod(self.token_path, 0o600)
        except OSError:
            pass
        return tok

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "host": self.host,
            "port": self.port,
            "ram": {
                "soft_host_pct": self.soft_ram_pct,
                "hard_host_pct": self.hard_ram_pct,
                "per_child_mb": self.per_child_mb,
                "idle_shutdown_sec": self.idle_shutdown_sec,
            },
            "gateway": {
                "max_output_chars": self.max_output_chars,
                "cache_ttl_sec": self.cache_ttl_sec,
                "call_timeout_sec": self.call_timeout_sec,
                "default_inherit_env": self.default_inherit_env,
                "pinned_servers": list(self.pinned_servers),
                "fail_closed_unknown_tools": self.fail_closed,
                "quarantine_on_schema_drift": self.quarantine_on_drift,
            },
            "memory": {
                "fts5_enabled": True,
                "semantic_enabled": self.semantic_enabled,
                "qdrant_url": self.qdrant_url,
                "qdrant_collection": self.qdrant_collection,
                "onnx_idle_unload_sec": self.onnx_idle_unload_sec,
                "default_lease_ttl_min": self.default_lease_ttl_min,
                "warm_state_filename": self.warm_state_path.name,
            },
            "plugins": {"enabled": list(self.enabled_plugins)},
            "servers": dict(self.servers),
        }

    def save(self) -> Path:
        self.ensure_dirs()
        backup_file(self.config_path)
        self.config_path.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        return self.config_path


def load_config(path: Path | None = None, home: Path | None = None) -> UAEConfig:
    base_home = home or default_home()
    cfg_file = path or (base_home / "config.json")
    cfg = UAEConfig(home=base_home)
    if not cfg_file.exists():
        return cfg
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    cfg.host = str(raw.get("host", cfg.host))
    cfg.port = int(raw.get("port", cfg.port))
    ram = raw.get("ram", {})
    cfg.soft_ram_pct = int(ram.get("soft_host_pct", cfg.soft_ram_pct))
    cfg.hard_ram_pct = int(ram.get("hard_host_pct", cfg.hard_ram_pct))
    cfg.per_child_mb = int(ram.get("per_child_mb", cfg.per_child_mb))
    cfg.idle_shutdown_sec = int(ram.get("idle_shutdown_sec", cfg.idle_shutdown_sec))
    gw = raw.get("gateway", {})
    cfg.max_output_chars = int(gw.get("max_output_chars", cfg.max_output_chars))
    cfg.cache_ttl_sec = int(gw.get("cache_ttl_sec", cfg.cache_ttl_sec))
    cfg.call_timeout_sec = int(gw.get("call_timeout_sec", cfg.call_timeout_sec))
    cfg.default_inherit_env = bool(gw.get("default_inherit_env", cfg.default_inherit_env))
    cfg.fail_closed = bool(gw.get("fail_closed_unknown_tools", cfg.fail_closed))
    cfg.quarantine_on_drift = bool(gw.get("quarantine_on_schema_drift", cfg.quarantine_on_drift))
    cfg.pinned_servers = list(gw.get("pinned_servers", []))
    mem = raw.get("memory", {})
    cfg.semantic_enabled = bool(mem.get("semantic_enabled", cfg.semantic_enabled))
    cfg.qdrant_url = str(mem.get("qdrant_url", cfg.qdrant_url))
    cfg.qdrant_collection = str(mem.get("qdrant_collection", cfg.qdrant_collection))
    cfg.onnx_idle_unload_sec = int(mem.get("onnx_idle_unload_sec", cfg.onnx_idle_unload_sec))
    cfg.default_lease_ttl_min = int(mem.get("default_lease_ttl_min", cfg.default_lease_ttl_min))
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
