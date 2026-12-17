"""Portable multi-client MCP configuration detector & safe installer (Claude, Cursor, VS Code, Hermes, Antigravity, OpenCode)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from unified_agent_env.config import backup_file


def _client_catalog() -> list[dict[str, Any]]:
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    localapp = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    if sys.platform == "darwin":
        claude_desktop = home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        vscode_mcp = home / "Library" / "Application Support" / "Code" / "User" / "mcp.json"
    elif sys.platform == "win32":
        claude_desktop = appdata / "Claude" / "claude_desktop_config.json"
        vscode_mcp = appdata / "Code" / "User" / "mcp.json"
    else:
        claude_desktop = home / ".config" / "Claude" / "claude_desktop_config.json"
        vscode_mcp = home / ".config" / "Code" / "User" / "mcp.json"

    return [
        {
            "id": "claude-desktop",
            "name": "Claude Desktop",
            "format": "json",
            "root_key": "mcpServers",
            "config_path": claude_desktop,
            "default_transport": "stdio",
        },
        {
            "id": "claude-code",
            "name": "Claude Code",
            "format": "json",
            "root_key": "mcpServers",
            "config_path": home / ".claude.json",
            "default_transport": "http",
        },
        {
            "id": "cursor",
            "name": "Cursor",
            "format": "json",
            "root_key": "mcpServers",
            "config_path": home / ".cursor" / "mcp.json",
            "default_transport": "http",
        },
        {
            "id": "vscode",
            "name": "VS Code",
            "format": "json",
            "root_key": "servers",
            "config_path": vscode_mcp,
            "default_transport": "http",
        },
        {
            "id": "antigravity",
            "name": "Antigravity",
            "format": "json",
            "root_key": "mcpServers",
            "config_path": home / ".gemini" / "antigravity" / "mcp_config.json",
            "default_transport": "http",
        },
        {
            "id": "hermes",
            "name": "Hermes Agent",
            "format": "yaml",
            "root_key": "mcp_servers",
            "config_path": (localapp / "hermes" / "config.yaml") if sys.platform == "win32" else (home / ".hermes" / "config.yaml"),
            "default_transport": "http",
        },
        {
            "id": "opencode",
            "name": "OpenCode",
            "format": "json",
            "root_key": "mcp",
            "config_path": home / ".config" / "opencode" / "opencode.json",
            "default_transport": "http",
        },
    ]


def _server_entry(client_id: str, base_url: str, transport: str) -> dict[str, Any]:
    if transport == "stdio":
        return {
            "command": sys.executable,
            "args": ["-m", "unified_agent_env.cli", "serve", "--transport", "stdio"],
        }
    if client_id == "vscode":
        return {"type": "http", "url": base_url, "headers": {"X-UAE-Client": client_id}}
    if client_id == "opencode":
        return {"type": "remote", "url": base_url, "headers": {"X-UAE-Client": client_id}}
    return {"url": base_url, "headers": {"X-UAE-Client": client_id}}


def detect_clients(base_url: str = "http://127.0.0.1:8790/mcp") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for c in _client_catalog():
        path: Path = c["config_path"]
        exists = path.exists()
        configured = False
        if exists:
            try:
                txt = path.read_text(encoding="utf-8", errors="ignore")
                configured = "unified-agent-env" in txt
            except OSError:
                pass
        rows.append(
            {
                "id": c["id"],
                "name": c["name"],
                "format": c["format"],
                "detected": exists or path.parent.exists(),
                "config_exists": exists,
                "configured": configured,
                "config_path": str(path),
                "default_transport": c["default_transport"],
                "snippet_http": generate_client_snippet(c["id"], base_url=base_url, transport="http").get("snippet", ""),
                "snippet_stdio": generate_client_snippet(c["id"], base_url=base_url, transport="stdio").get("snippet", ""),
            }
        )
    return rows


def generate_client_snippet(
    client_id: str,
    base_url: str = "http://127.0.0.1:8790/mcp",
    transport: str = "http",
) -> dict[str, Any]:
    match = next((c for c in _client_catalog() if c["id"] == client_id), None)
    if not match:
        return {"ok": False, "error": f"Unknown client: {client_id}"}
    entry = _server_entry(client_id, base_url, transport)
    if match["format"] == "yaml":
        if transport == "stdio":
            snippet = (
                "mcp_servers:\n"
                "  unified-agent-env:\n"
                f"    command: {json.dumps(entry['command'])}\n"
                f"    args: {json.dumps(entry['args'])}\n"
            )
        else:
            snippet = (
                "mcp_servers:\n"
                "  unified-agent-env:\n"
                f"    url: {base_url}\n"
                "    headers:\n"
                f"      X-UAE-Client: {client_id}\n"
            )
    else:
        snippet = json.dumps({match["root_key"]: {"unified-agent-env": entry}}, indent=2)
    return {
        "ok": True,
        "client": client_id,
        "name": match["name"],
        "config_path": str(match["config_path"]),
        "transport": transport,
        "snippet": snippet,
    }


def install_client_config(
    client_id: str,
    base_url: str = "http://127.0.0.1:8790/mcp",
    transport: str = "http",
    dry_run: bool = True,
) -> dict[str, Any]:
    match = next((c for c in _client_catalog() if c["id"] == client_id), None)
    if not match:
        return {"ok": False, "error": f"Unknown client: {client_id}"}
    if match["format"] != "json":
        snip = generate_client_snippet(client_id, base_url=base_url, transport=transport)
        return {
            "ok": True,
            "dry_run": True,
            "manual_yaml_required": True,
            "config_path": str(match["config_path"]),
            "snippet": snip["snippet"],
        }

    target: Path = match["config_path"]
    root_key: str = match["root_key"]
    entry = _server_entry(client_id, base_url, transport)
    current: dict[str, Any] = {}
    if target.exists():
        current = json.loads(target.read_text(encoding="utf-8"))
    section = current.setdefault(root_key, {})
    if not isinstance(section, dict):
        return {"ok": False, "error": f"Unexpected non-object key '{root_key}' in {target}"}
    section["unified-agent-env"] = entry

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "client": client_id,
            "config_path": str(target),
            "entry": entry,
        }

    target.parent.mkdir(parents=True, exist_ok=True)
    bak = backup_file(target)
    target.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    return {
        "ok": True,
        "dry_run": False,
        "client": client_id,
        "config_path": str(target),
        "backup": str(bak) if bak else None,
    }
