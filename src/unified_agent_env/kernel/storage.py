"""Single local-first SQLite WAL brain: FTS5 memory, bi-temporal status, leases, handles & tool pins."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

PROVENANCE_RANK = {"verified": 3, "observed": 2, "inferred": 1}


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_text(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text.strip().lower())
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def tokenize_fts(query: str) -> str:
    tokens = re.findall(r"[0-9A-Za-zÀ-ÿ_-]{2,}", query)
    return " OR ".join(f'"{t}"' for t in tokens[:12])


class BrainStore:
    """Zero-dependency SQLite WAL + FTS5 core store shared by gateway, memory, and plugins."""

    def __init__(self, db_path: Path, warm_state_path: Path | None = None):
        self.db_path = db_path
        self.warm_state_path = warm_state_path or (db_path.parent / "ACTIVE_STATE.md")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    type TEXT NOT NULL DEFAULT 'fact',
                    project TEXT NOT NULL DEFAULT 'global',
                    agent TEXT NOT NULL DEFAULT 'unknown',
                    tags TEXT NOT NULL DEFAULT '',
                    importance INTEGER NOT NULL DEFAULT 3,
                    status TEXT NOT NULL DEFAULT 'active',
                    provenance TEXT NOT NULL DEFAULT 'observed',
                    supersedes_id TEXT,
                    valid_until TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    id UNINDEXED, content, project, tags, type
                );
                CREATE TABLE IF NOT EXISTS handoffs (
                    id TEXT PRIMARY KEY,
                    project TEXT NOT NULL,
                    from_agent TEXT NOT NULL,
                    to_agent TEXT NOT NULL DEFAULT 'any',
                    summary TEXT NOT NULL,
                    next_actions TEXT NOT NULL DEFAULT '',
                    handles TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS leases (
                    lease_key TEXT PRIMARY KEY,
                    project TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT '*',
                    agent TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    expires_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS handles (
                    handle_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL DEFAULT 'artifact',
                    summary TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    byte_size INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tool_catalog (
                    tool_key TEXT PRIMARY KEY,
                    server TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    schema_json TEXT NOT NULL DEFAULT '{}',
                    mode TEXT NOT NULL DEFAULT 'exec',
                    schema_hash TEXT NOT NULL,
                    quarantined INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                """
            )

    # --- Bi-temporal Memory (active / superseded / retracted + provenance) ---
    def remember(
        self,
        content: str,
        mem_type: str = "fact",
        project: str = "global",
        agent: str = "unknown",
        tags: str = "",
        importance: int = 3,
        provenance: str = "observed",
        supersedes_id: str | None = None,
    ) -> dict[str, Any]:
        if not content.strip():
            return {"ok": False, "error": "empty content"}
        prov = provenance if provenance in PROVENANCE_RANK else "observed"
        now = utc_now()
        chash = sha256_text(content)
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM memories WHERE content_hash=? AND project=? AND status='active'",
                (chash, project),
            ).fetchone()
            if existing:
                return {"ok": True, "dedup": True, "id": existing["id"]}
            if supersedes_id:
                conn.execute(
                    "UPDATE memories SET status='superseded', valid_until=?, updated_at=? WHERE id=?",
                    (now, now, supersedes_id),
                )
            mid = f"mem_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """INSERT INTO memories
                   (id,content,content_hash,type,project,agent,tags,importance,status,provenance,supersedes_id,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,'active',?,?,?,?)""",
                (mid, content.strip(), chash, mem_type, project, agent, tags, importance, prov, supersedes_id, now, now),
            )
            conn.execute(
                "INSERT INTO memories_fts (id,content,project,tags,type) VALUES (?,?,?,?,?)",
                (mid, content.strip(), project, tags, mem_type),
            )
        return {"ok": True, "dedup": False, "id": mid, "supersedes_id": supersedes_id}

    def recall(
        self,
        query: str = "",
        project: str = "",
        limit: int = 8,
        include_superseded: bool = False,
    ) -> dict[str, Any]:
        self._purge_expired_leases()
        with self._lock, self._connect() as conn:
            status_clause = "" if include_superseded else "AND m.status='active'"
            proj_clause = "AND m.project=?" if project else ""
            params: list[Any] = []
            fts = tokenize_fts(query) if query.strip() else ""
            if fts:
                sql = f"""
                    SELECT m.* FROM memories m
                    JOIN memories_fts f ON m.id = f.id
                    WHERE memories_fts MATCH ? {status_clause} {proj_clause}
                    ORDER BY m.importance DESC, m.updated_at DESC LIMIT ?
                """
                params.append(fts)
            else:
                sql = f"""
                    SELECT m.* FROM memories m
                    WHERE 1=1 {status_clause} {proj_clause}
                    ORDER BY m.importance DESC, m.updated_at DESC LIMIT ?
                """
            if project:
                params.append(project)
            params.append(limit)
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
            rows.sort(key=lambda r: (PROVENANCE_RANK.get(r["provenance"], 1), r["importance"], r["updated_at"]), reverse=True)
            leases = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM leases WHERE (?='' OR project=?) ORDER BY updated_at DESC",
                    (project, project),
                ).fetchall()
            ]
            handoffs = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM handoffs WHERE status='open' AND (?='' OR project=?) ORDER BY created_at DESC LIMIT 5",
                    (project, project),
                ).fetchall()
            ]
        return {"ok": True, "memories": rows, "active_leases": leases, "open_handoffs": handoffs}

    # --- Cross-Agent Handoffs & Advisory Scope Leases ---
    def add_handoff(
        self,
        from_agent: str,
        summary: str,
        project: str = "global",
        to_agent: str = "any",
        next_actions: str = "",
        handles: list[str] | None = None,
    ) -> dict[str, Any]:
        hid = f"ho_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO handoffs (id,project,from_agent,to_agent,summary,next_actions,handles,status,created_at) VALUES (?,?,?,?,?,?,?,'open',?)",
                (hid, project, from_agent, to_agent, summary.strip(), next_actions.strip(), json.dumps(handles or []), now),
            )
        self.sync_warm_state()
        return {"ok": True, "id": hid}

    def manage_lease(
        self,
        action: str = "status",
        project: str = "global",
        scope: str = "*",
        agent: str = "unknown",
        note: str = "",
        ttl_minutes: int = 15,
    ) -> dict[str, Any]:
        self._purge_expired_leases()
        key = f"{project}:{scope}"
        now = datetime.now(timezone.utc)
        res: dict[str, Any]
        needs_sync = False
        with self._lock, self._connect() as conn:
            if action == "acquire":
                cur = conn.execute("SELECT * FROM leases WHERE lease_key=?", (key,)).fetchone()
                if cur and cur["agent"] != agent:
                    return {"ok": False, "conflict": True, "holder": dict(cur)}
                exp = (now + timedelta(minutes=max(1, ttl_minutes))).strftime("%Y-%m-%dT%H:%M:%SZ")
                conn.execute(
                    """INSERT INTO leases (lease_key,project,scope,agent,note,expires_at,updated_at)
                       VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(lease_key) DO UPDATE SET agent=excluded.agent, note=excluded.note,
                       expires_at=excluded.expires_at, updated_at=excluded.updated_at""",
                    (key, project, scope, agent, note, exp, utc_now()),
                )
                res = {"ok": True, "lease_key": key, "expires_at": exp}
                needs_sync = True
            elif action == "release":
                conn.execute("DELETE FROM leases WHERE lease_key=? AND (agent=? OR ?='')", (key, agent, agent))
                res = {"ok": True, "released": key}
                needs_sync = True
            else:
                rows = [dict(r) for r in conn.execute("SELECT * FROM leases ORDER BY updated_at DESC").fetchall()]
                res = {"ok": True, "leases": rows}
        if needs_sync:
            self.sync_warm_state()
        return res

    def _purge_expired_leases(self) -> None:
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM leases WHERE expires_at <= ?", (now,))

    # --- Content-Addressed Handles (KYRX primitive) ---
    def put_handle(self, content: str, kind: str = "artifact", summary: str = "") -> dict[str, Any]:
        raw = content.encode("utf-8")
        hid = f"hdl_{hashlib.sha256(raw).hexdigest()[:16]}"
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO handles (handle_id,kind,summary,content,byte_size,created_at)
                   VALUES (?,?,?,?,?,?)""",
                (hid, kind, summary or content[:120], content, len(raw), utc_now()),
            )
        return {"ok": True, "handle_id": hid, "byte_size": len(raw)}

    def get_handle(self, handle_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM handles WHERE handle_id=?", (handle_id,)).fetchone()
        return {"ok": True, **dict(row)} if row else {"ok": False, "error": "handle not found"}

    # --- Tool Catalog & SHA-256 Pinning ---
    def upsert_tool(
        self,
        server: str,
        name: str,
        description: str,
        schema: dict[str, Any],
        mode: str,
        quarantine_on_drift: bool = True,
    ) -> dict[str, Any]:
        key = f"{server}/{name}"
        schema_json = json.dumps(schema, sort_keys=True)
        digest = hashlib.sha256(f"{key}|{description}|{schema_json}".encode("utf-8")).hexdigest()
        now = utc_now()
        drifted = False
        with self._lock, self._connect() as conn:
            prev = conn.execute("SELECT schema_hash, quarantined FROM tool_catalog WHERE tool_key=?", (key,)).fetchone()
            quarantined = 0
            if prev and prev["schema_hash"] != digest:
                drifted = True
                quarantined = 1 if quarantine_on_drift else 0
            elif prev:
                quarantined = int(prev["quarantined"])
            conn.execute(
                """INSERT INTO tool_catalog (tool_key,server,name,description,schema_json,mode,schema_hash,quarantined,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(tool_key) DO UPDATE SET description=excluded.description,
                   schema_json=excluded.schema_json, mode=excluded.mode, schema_hash=excluded.schema_hash,
                   quarantined=excluded.quarantined, updated_at=excluded.updated_at""",
                (key, server, name, description, schema_json, mode, digest, quarantined, now),
            )
        return {"tool_key": key, "drifted": drifted, "quarantined": bool(quarantined), "hash": digest}

    def list_tools(self, server: str = "") -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tool_catalog WHERE (?='' OR server=?) ORDER BY server, name",
                (server, server),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_tool(self, server: str, name: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM tool_catalog WHERE tool_key=?", (f"{server}/{name}",)).fetchone()
        return dict(row) if row else None

    def sync_warm_state(self) -> None:
        self._purge_expired_leases()
        with self._lock, self._connect() as conn:
            leases = conn.execute("SELECT * FROM leases ORDER BY updated_at DESC").fetchall()
            handoffs = conn.execute("SELECT * FROM handoffs WHERE status='open' ORDER BY created_at DESC LIMIT 8").fetchall()
        lines = [f"# ACTIVE_STATE — Unified AI Agent Environment", f"_Updated: {utc_now()}_", "", "## Active Scope Leases"]
        if leases:
            for l in leases:
                lines.append(f"- `{l['project']}:{l['scope']}` by **{l['agent']}** (expires `{l['expires_at']}`) — {l['note']}")
        else:
            lines.append("- None")
        lines.extend(["", "## Open Cross-Agent Handoffs"])
        if handoffs:
            for h in handoffs:
                lines.append(f"- `{h['id']}` ({h['project']}, {h['from_agent']} -> {h['to_agent']}): {h['summary']}")
        else:
            lines.append("- None")
        self.warm_state_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
