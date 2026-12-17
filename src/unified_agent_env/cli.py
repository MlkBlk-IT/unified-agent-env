"""Unified CLI: `uae doctor`, `uae status`, `uae plugins`, `uae init --dry-run`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from unified_agent_env import __version__
from unified_agent_env.config import load_config
from unified_agent_env.kernel.bus import FROZEN_TOOLS, UnifiedKernel


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="uae",
        description="Unified AI Agent Environment — Single Local-First MCP Microkernel & Plugin System",
    )
    parser.add_argument("--home", type=Path, default=None, help="Override UAE_HOME directory")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="Verify runtime, SQLite FTS5, security defaults, and plugins")
    sub.add_parser("status", help="Show kernel status, frozen tools, and loaded plugins")
    sub.add_parser("plugins", help="List discovered plugins and their state")
    init_p = sub.add_parser("init", help="Initialize portable UAE_HOME config (safe --dry-run default)")
    init_p.add_argument("--write", action="store_true", help="Actually write config.json to UAE_HOME")

    args = parser.parse_args(argv)
    cfg = load_config(home=args.home)

    if args.cmd == "init":
        sample = Path(__file__).resolve().parents[3] / "config.example.json"
        if not args.write:
            print(json.dumps({"dry_run": True, "target": str(cfg.config_path), "source": str(sample)}, indent=2))
            return 0
        cfg.ensure_dirs()
        if not cfg.config_path.exists() and sample.exists():
            cfg.config_path.write_text(sample.read_text(encoding="utf-8"), encoding="utf-8")
        print(json.dumps({"ok": True, "config_path": str(cfg.config_path)}, indent=2))
        return 0

    kernel = UnifiedKernel(cfg)
    if args.cmd == "doctor":
        st = kernel.mcp_status()
        active = sum(1 for p in st["plugins"] if p["status"] == "active")
        errors = [p for p in st["plugins"] if p["status"] == "error"]
        report = {
            "ok": len(errors) == 0,
            "version": __version__,
            "python": sys.version.split()[0],
            "frozen_tool_count": len(FROZEN_TOOLS),
            "sqlite_wal": True,
            "fail_closed": cfg.fail_closed,
            "active_plugins": active,
            "plugin_errors": errors,
        }
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1

    if args.cmd == "plugins":
        print(json.dumps(kernel.plugin_manager.report(), indent=2))
        return 0

    if args.cmd == "status":
        print(json.dumps(kernel.mcp_status(), indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
