"""Unified CLI: `uae serve`, `uae doctor`, `uae status`, `uae plugins`, `uae clients`, `uae init`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from unified_agent_env import __version__
from unified_agent_env.clients.installer import detect_clients, install_client_config
from unified_agent_env.config import load_config
from unified_agent_env.kernel.bus import FROZEN_TOOLS, UnifiedKernel
from unified_agent_env.transport.http_server import serve_http
from unified_agent_env.transport.stdio_server import serve_stdio


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="uae",
        description="Unified AI Agent Environment — Single Local-First MCP Microkernel, Dashboard & Plugin System",
    )
    parser.add_argument("--home", type=Path, default=None, help="Override UAE_HOME directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    serve_p = sub.add_parser("serve", help="Run the unified MCP server (HTTP + Dashboard or STDIO)")
    serve_p.add_argument("--transport", choices=("http", "stdio"), default="http")
    serve_p.add_argument("--host", default=None, help="Bind host (default 127.0.0.1)")
    serve_p.add_argument("--port", type=int, default=None, help="Bind port (default 8790)")

    sub.add_parser("doctor", help="Verify runtime, SQLite FTS5, security defaults, RAM, and plugins")
    sub.add_parser("status", help="Show kernel status, frozen tools, RAM, cache, and loaded plugins")
    sub.add_parser("plugins", help="List discovered plugins and their state")

    cli_p = sub.add_parser("clients", help="Detect AI clients or safely install UAE config (--dry-run default)")
    cli_p.add_argument("--client", default="", help="Specific client ID (e.g. claude-desktop, cursor, vscode)")
    cli_p.add_argument("--transport", choices=("http", "stdio"), default="http")
    cli_p.add_argument("--write", action="store_true", help="Write config with automatic .bak backup")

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
        if not cfg.config_path.exists():
            if sample.exists():
                cfg.config_path.write_text(sample.read_text(encoding="utf-8"), encoding="utf-8")
            else:
                cfg.save()
        print(json.dumps({"ok": True, "config_path": str(cfg.config_path)}, indent=2))
        return 0

    if args.cmd == "clients":
        base_url = f"http://{cfg.host}:{cfg.port}/mcp"
        if args.client:
            res = install_client_config(args.client, base_url=base_url, transport=args.transport, dry_run=not args.write)
            print(json.dumps(res, indent=2))
            return 0 if res.get("ok") else 1
        print(json.dumps({"ok": True, "clients": detect_clients(base_url)}, indent=2))
        return 0

    kernel = UnifiedKernel(cfg)
    if args.cmd == "serve":
        if args.transport == "stdio":
            return serve_stdio(kernel)
        return serve_http(kernel, host=args.host, port=args.port)

    if args.cmd == "doctor":
        report = kernel.doctor()
        report["python"] = sys.version.split()[0]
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
