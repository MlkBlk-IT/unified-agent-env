"""Single local-first SQLite WAL brain: FTS5 memory, bi-temporal status, leases, handles, pins, audit & SSE bus."""

from __future__ import annotations

import hashlib
import json
import queue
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
    """Zero-dependency SQLite WAL + FTS5 core store shared by gateway, memory, dashboard, and plugins."""

    def __init__(self, db_path: Path, warm_state_path: Path | None = None):
        self.db_path = db_path
        self.warm_state_path = warm_state_path or (db_path.parent / "ACTIVE_STATE.md")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()
        self._sub_lock = threading.Lock()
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
                    qdrant_synced INTEGER NOT NULL DEFAULT 0,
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
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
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
                    approved_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    client TEXT NOT NULL DEFAULT 'local',
                    server TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    status TEXT NOT NULL,
                    latency_ms REAL NOT NULL DEFAULT 0,
                    cached INTEGER NOT NULL DEFAULT 0,
                    bytes_out INTEGER NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS kill_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    server TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    rss_mb REAL NOT NULL DEFAULT 0,
                    host_ram_pct REAL NOT NULL DEFAULT 0
                );
                """
            )
            # Safe additive migrations for databases created on v0.1
            self._ensure_column(conn, "memories", "qdrant_synced", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "handoffs", "resolved_at", "TEXT")
            self._ensure_column(conn, "tool_catalog", "approved_at", "TEXT")

    @staticmethod
    def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    # --- Real-time Event Bus (thread-safe SSE broadcast) ---
    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=128)
        with self._sub_lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._sub_lock:
            self._subscribers.discard(q)

    def emit(self, event: str, payload: dict[str, Any]) -> None:
        msg = {"event": event, "ts": utc_now(), "data": payload}
        with self._sub_lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except queue.Empty:
                    pass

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
        imp = max(1, min(5, int(importance)))
        now = utc_now()
        chash = sha256_text(content)
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM memories WHERE content_hash=? AND project=? AND status='active'",
                (chash, project),
            ).fetchone()
            if existing and not supersedes_id:
                return {"ok": True, "dedup": True, "id": existing["id"]}
            if supersedes_id:
                conn.execute(
                    "UPDATE memories SET status='superseded', valid_until=?, updated_at=? WHERE id=?",
                    (now, now, supersedes_id),
                )
            mid = f"mem_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """INSERT INTO memories
                   (id,content,content_hash,type,project,agent,tags,importance,status,provenance,supersedes_id,qdrant_synced,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,'active',?,?,0,?,?)""",
                (mid, content.strip(), chash, mem_type, project, agent, tags, imp, prov, supersedes_id, now, now),
            )
            conn.execute(
                "INSERT INTO memories_fts (id,content,project,tags,type) VALUES (?,?,?,?,?)",
                (mid, content.strip(), project, tags, mem_type),
            )
        self.emit("memory_added", {"id": mid, "project": project, "agent": agent, "type": mem_type, "supersedes_id": supersedes_id})
        return {"ok": True, "dedup": False, "id": mid, "supersedes_id": supersedes_id}

    def retract_memory(self, memory_id: str, reason: str = "retracted") -> dict[str, Any]:
        now = utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE memories SET status='retracted', valid_until=?, updated_at=? WHERE id=? AND status!='retracted'",
                (now, now, memory_id),
            )
            changed = cur.rowcount
        if not changed:
            return {"ok": False, "error": f"memory not found or already retracted: {memory_id}"}
        self.emit("memory_retracted", {"id": memory_id, "reason": reason})
        return {"ok": True, "id": memory_id, "status": "retracted"}

    def list_memories(
        self,
        project: str = "",
        mem_type: str = "",
        status: str = "active",
        agent: str = "",
        limit: int = 80,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if status and status != "all":
            clauses.append("status=?")
            params.append(status)
        if project:
            clauses.append("project=?")
            params.append(project)
        if mem_type:
            clauses.append("type=?")
            params.append(mem_type)
        if agent:
            clauses.append("agent=?")
            params.append(agent)
        params.append(max(1, min(500, int(limit))))
        sql = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY importance DESC, updated_at DESC LIMIT ?"
        with self._lock, self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def recall(
        self,
        query: str = "",
        project: str = "",
        mem_type: str = "",
        limit: int = 8,
        include_superseded: bool = False,
        include_warm: bool = False,
    ) -> dict[str, Any]:
        self._purge_expired_leases()
        with self._lock, self._connect() as conn:
            status_clause = "" if include_superseded else "AND m.status='active'"
            proj_clause = "AND m.project=?" if project else ""
            type_clause = "AND m.type=?" if mem_type else ""
            params: list[Any] = []
            fts = tokenize_fts(query) if query.strip() else ""
            if fts:
                sql = f"""
                    SELECT m.* FROM memories m
                    JOIN memories_fts f ON m.id = f.id
                    WHERE memories_fts MATCH ? {status_clause} {proj_clause} {type_clause}
                    ORDER BY m.importance DESC, m.updated_at DESC LIMIT ?
                """
                params.append(fts)
            else:
                sql = f"""
                    SELECT m.* FROM memories m
                    WHERE 1=1 {status_clause} {proj_clause} {type_clause}
                    ORDER BY m.importance DESC, m.updated_at DESC LIMIT ?
                """
            if project:
                params.append(project)
            if mem_type:
                params.append(mem_type)
            params.append(max(1, min(100, int(limit))))
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
            rows.sort(
                key=lambda r: (PROVENANCE_RANK.get(r["provenance"], 1), r["importance"], r["updated_at"]),
                reverse=True,
            )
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
                    "SELECT * FROM handoffs WHERE status='open' AND (?='' OR project=?) ORDER BY created_at DESC LIMIT 8",
                    (project, project),
                ).fetchall()
            ]
        out: dict[str, Any] = {
            "ok": True,
            "memories": rows,
            "active_leases": leases,
            "open_handoffs": handoffs,
        }
        if include_warm:
            out["warm_state"] = self.read_warm_state()
        return out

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
        if not summary.strip():
            return {"ok": False, "error": "empty handoff summary"}
        hid = f"ho_{uuid.uuid4().hex[:10]}"
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO handoffs (id,project,from_agent,to_agent,summary,next_actions,handles,status,created_at) VALUES (?,?,?,?,?,?,?,'open',?)",
                (hid, project, from_agent, to_agent, summary.strip(), next_actions.strip(), json.dumps(handles or []), now),
            )
        self.sync_warm_state()
        self.emit("handoff_created", {"id": hid, "project": project, "from_agent": from_agent, "to_agent": to_agent})
        return {"ok": True, "id": hid}

    def resolve_handoff(self, handoff_id: str) -> dict[str, Any]:
        now = utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE handoffs SET status='done', resolved_at=? WHERE id=? AND status='open'",
                (now, handoff_id),
            )
            changed = cur.rowcount
        if not changed:
            return {"ok": False, "error": f"open handoff not found: {handoff_id}"}
        self.sync_warm_state()
        self.emit("handoff_resolved", {"id": handoff_id})
        return {"ok": True, "id": handoff_id, "status": "done"}

    def list_handoffs(self, status: str = "", limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM handoffs WHERE status=? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM handoffs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            try:
                item["handles"] = json.loads(item.get("handles") or "[]")
            except json.JSONDecodeError:
                item["handles"] = []
            out.append(item)
        return out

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
            self.emit("lease_updated", {"action": action, "lease_key": key, "agent": agent})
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
        self.emit("handle_created", {"handle_id": hid, "kind": kind, "byte_size": len(raw)})
        return {"ok": True, "handle_id": hid, "byte_size": len(raw)}

    def get_handle(self, handle_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM handles WHERE handle_id=?", (handle_id,)).fetchone()
        return {"ok": True, **dict(row)} if row else {"ok": False, "error": "handle not found"}

    def list_handles(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT handle_id, kind, summary, byte_size, created_at FROM handles ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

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
        old_hash = ""
        with self._lock, self._connect() as conn:
            prev = conn.execute("SELECT schema_hash, quarantined FROM tool_catalog WHERE tool_key=?", (key,)).fetchone()
            quarantined = 0
            if prev and prev["schema_hash"] != digest:
                drifted = True
                old_hash = prev["schema_hash"]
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
        if drifted:
            self.emit("schema_drift", {"tool_key": key, "old_hash": old_hash[:12], "new_hash": digest[:12], "quarantined": bool(quarantined)})
        return {"tool_key": key, "drifted": drifted, "old_hash": old_hash, "quarantined": bool(quarantined), "hash": digest}

    def approve_tool(self, server: str, name: str) -> dict[str, Any]:
        key = f"{server}/{name}"
        now = utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE tool_catalog SET quarantined=0, approved_at=?, updated_at=? WHERE tool_key=?",
                (now, now, key),
            )
            changed = cur.rowcount
        if not changed:
            return {"ok": False, "error": f"tool not found: {key}"}
        self.emit("tool_approved", {"tool_key": key})
        return {"ok": True, "tool_key": key, "quarantined": False}

    def delete_server_tools(self, server: str) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM tool_catalog WHERE server=?", (server,))
            return cur.rowcount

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

    # --- Audit Log & Kill History ---
    def log_audit(
        self,
        *,
        client: str,
        server: str,
        tool: str,
        channel: str,
        status: str,
        latency_ms: float = 0.0,
        cached: bool = False,
        bytes_out: int = 0,
        reason: str = "",
    ) -> None:
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO audit_log (ts,client,server,tool,channel,status,latency_ms,cached,bytes_out,reason)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (now, client, server, tool, channel, status, round(latency_ms, 2), int(cached), int(bytes_out), reason[:240]),
            )
        self.emit(
            "audit",
            {"ts": now, "client": client, "server": server, "tool": tool, "channel": channel, "status": status, "cached": cached},
        )

    def list_audit(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def audit_summary(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """SELECT
                     COUNT(*) AS total,
                     SUM(CASE WHEN status='ok' THEN 1 ELSE 0 END) AS ok_calls,
                     SUM(CASE WHEN status='blocked' THEN 1 ELSE 0 END) AS blocked_calls,
                     SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) AS error_calls,
                     SUM(cached) AS cache_hits,
                     AVG(latency_ms) AS avg_latency_ms,
                     SUM(CASE WHEN tool='mcp_discover' THEN 1 ELSE 0 END) AS discover_calls,
                     SUM(CASE WHEN server='_memory' THEN 1 ELSE 0 END) AS memory_calls,
                     SUM(CASE WHEN server NOT IN ('_memory','_kernel') AND channel='read' THEN 1 ELSE 0 END) AS read_calls,
                     SUM(CASE WHEN server NOT IN ('_memory','_kernel') AND channel='exec' THEN 1 ELSE 0 END) AS exec_calls
                   FROM audit_log"""
            ).fetchone()
            lat_rows = [
                float(r["latency_ms"])
                for r in conn.execute("SELECT latency_ms FROM audit_log ORDER BY id DESC LIMIT 200").fetchall()
            ]
            clients = [
                dict(r)
                for r in conn.execute(
                    """SELECT client,
                              COUNT(*) AS calls,
                              SUM(CASE WHEN status='ok' THEN 1 ELSE 0 END) AS ok_calls,
                              SUM(cached) AS cache_hits,
                              SUM(CASE WHEN status='blocked' THEN 1 ELSE 0 END) AS blocked_calls,
                              ROUND(AVG(latency_ms), 1) AS avg_ms,
                              MAX(ts) AS last_seen
                       FROM audit_log GROUP BY client ORDER BY calls DESC, last_seen DESC LIMIT 20"""
                ).fetchall()
            ]
        lat_sorted = sorted(lat_rows)
        p50 = round(lat_sorted[len(lat_sorted) // 2], 1) if lat_sorted else 0.0
        p95 = round(lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))], 1) if lat_sorted else 0.0
        total = int(row["total"] or 0)
        hits = int(row["cache_hits"] or 0)
        return {
            "total_calls": total,
            "ok_calls": int(row["ok_calls"] or 0),
            "blocked_calls": int(row["blocked_calls"] or 0),
            "error_calls": int(row["error_calls"] or 0),
            "cache_hits": hits,
            "cache_hit_rate_pct": round((hits / total) * 100, 1) if total else 0.0,
            "avg_latency_ms": round(float(row["avg_latency_ms"] or 0.0), 1),
            "p50_ms": p50,
            "p95_ms": p95,
            "split": {
                "discover": int(row["discover_calls"] or 0),
                "read": int(row["read_calls"] or 0),
                "exec": int(row["exec_calls"] or 0),
                "memory": int(row["memory_calls"] or 0),
            },
            "active_clients": clients,
        }

    def clear_audit(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM audit_log")
            return cur.rowcount

    def memory_breakdown(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            by_prov = {
                r["provenance"]: r["c"]
                for r in conn.execute("SELECT provenance, COUNT(*) AS c FROM memories WHERE status='active' GROUP BY provenance").fetchall()
            }
            by_type = {
                r["type"]: r["c"]
                for r in conn.execute("SELECT type, COUNT(*) AS c FROM memories WHERE status='active' GROUP BY type ORDER BY c DESC").fetchall()
            }
            by_status = {
                r["status"]: r["c"]
                for r in conn.execute("SELECT status, COUNT(*) AS c FROM memories GROUP BY status").fetchall()
            }
            by_proj = {
                r["project"]: r["c"]
                for r in conn.execute("SELECT project, COUNT(*) AS c FROM memories WHERE status='active' GROUP BY project ORDER BY c DESC LIMIT 10").fetchall()
            }
        return {
            "by_provenance": by_prov,
            "by_type": by_type,
            "by_status": by_status,
            "by_project": by_proj,
        }

    def log_kill(self, server: str, reason: str, rss_mb: float = 0.0, host_ram_pct: float = 0.0) -> None:
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO kill_history (ts,server,reason,rss_mb,host_ram_pct) VALUES (?,?,?,?,?)",
                (now, server, reason, round(rss_mb, 1), round(host_ram_pct, 1)),
            )
        self.emit("server_killed", {"server": server, "reason": reason, "rss_mb": rss_mb})

    def list_kills(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM kill_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def counts(self) -> dict[str, Any]:
        self._purge_expired_leases()
        with self._lock, self._connect() as conn:
            mem_active = conn.execute("SELECT COUNT(*) FROM memories WHERE status='active'").fetchone()[0]
            mem_superseded = conn.execute("SELECT COUNT(*) FROM memories WHERE status='superseded'").fetchone()[0]
            mem_retracted = conn.execute("SELECT COUNT(*) FROM memories WHERE status='retracted'").fetchone()[0]
            handoffs_open = conn.execute("SELECT COUNT(*) FROM handoffs WHERE status='open'").fetchone()[0]
            leases_active = conn.execute("SELECT COUNT(*) FROM leases").fetchone()[0]
            handles_total = conn.execute("SELECT COUNT(*) FROM handles").fetchone()[0]
            tools_total = conn.execute("SELECT COUNT(*) FROM tool_catalog").fetchone()[0]
            tools_quarantined = conn.execute("SELECT COUNT(*) FROM tool_catalog WHERE quarantined=1").fetchone()[0]
            projects = [
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT project FROM memories WHERE status='active' ORDER BY project"
                ).fetchall()
            ]
        return {
            "memories_active": mem_active,
            "memories_superseded": mem_superseded,
            "memories_retracted": mem_retracted,
            "handoffs_open": handoffs_open,
            "leases_active": leases_active,
            "handles_total": handles_total,
            "tools_total": tools_total,
            "tools_quarantined": tools_quarantined,
            "projects": projects,
        }

    def read_warm_state(self) -> str:
        if not self.warm_state_path.exists():
            self.sync_warm_state()
        return self.warm_state_path.read_text(encoding="utf-8") if self.warm_state_path.exists() else ""

    def sync_warm_state(self) -> dict[str, Any]:
        self._purge_expired_leases()
        with self._lock, self._connect() as conn:
            leases = conn.execute("SELECT * FROM leases ORDER BY updated_at DESC").fetchall()
            handoffs = conn.execute("SELECT * FROM handoffs WHERE status='open' ORDER BY created_at DESC LIMIT 8").fetchall()
            memories = conn.execute(
                "SELECT project, type, provenance, content FROM memories WHERE status='active' ORDER BY importance DESC, updated_at DESC LIMIT 8"
            ).fetchall()
        lines = ["# ACTIVE_STATE — Unified AI Agent Environment", f"_Updated: {utc_now()}_", "", "## Active Scope Leases"]
        if leases:
            for l in leases:
                lines.append(f"- `{l['project']}:{l['scope']}` by **{l['agent']}** (expires `{l['expires_at']}`) — {l['note']}")
        else:
            lines.append("- None")
        lines.extend(["", "## Open Cross-Agent Handoffs"])
        if handoffs:
            for h in handoffs:
                lines.append(f"- [{h['project']}] **{h['from_agent']} → {h['to_agent']}**: {h['summary']}")
                if h["next_actions"]:
                    lines.append(f"  - Next: {h['next_actions']}")
        else:
            lines.append("- None")
        lines.extend(["", "## Top Active Facts"])
        if memories:
            for m in memories:
                lines.append(f"- ({m['project']}/{m['type']}, `{m['provenance']}`) {m['content'][:180]}")
        else:
            lines.append("- None")
        content = "\n".join(lines) + "\n"
        self.warm_state_path.write_text(content, encoding="utf-8")
        return {"ok": True, "path": str(self.warm_state_path), "bytes": len(content.encode("utf-8"))}
