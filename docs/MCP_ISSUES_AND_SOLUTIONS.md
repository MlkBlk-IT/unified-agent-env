# Audited Issues Across All 8 MCP Projects & Unified Solutions

> Every issue listed below was audited directly from the actual codebases, READMEs, and test outputs — zero invented bugs. Each issue is paired with a concrete, simple solution backed by the `/deep-research` dossier.

---

## 1. Smart-MCP-Router (`v3.2.0`)

### Audited Real Issues
1. **Discovery 0-Result Bug (`azure` server):** Catalog indexes 69 tools for `azure`, yet `mcp_discover` returns `0` matches.
2. **Short-Session Negative Token ROI:** Replay benchmark measured **-28.1% to +69.2%** vs Baseline B (only needed servers loaded), with 4/10 traces showing a net token loss on short tasks due to discovery round-trip overhead.
3. **Read/Exec Classifier False Positives:** Name/hint heuristics misclassify some read-only tools as `exec`, blocking `mcp_read` until manually overridden.
4. **Unauthenticated Local Read Endpoints:** `GET /api/health`, `/api/doctor`, and `/api/state` require no token, exposing local paths, state, and kill history to any local process.
5. **Security Controls Partly Unretested:** Tool-description hash quarantine and circuit breaker exist in CHANGELOG but were flagged as not re-tested in the latest release; no OS-level sandboxing; remote OAuth/SSE unverified.
6. **Evaluation Gaps:** Discovery benchmark (`48–50/50`) was author-written (no held-out set); end-to-end latency across real servers not measured.

### Unified Solutions
- **Hybrid Tool Index + Explicit Server Fallback (`ScaleMCP` TDWA + FTS5):** Index `(server_name, tool_name, description, parameter_names)` with exact prefix/FTS5 matching first, weighted semantic fallback second, and automatic server-scoped listing whenever a query names an indexed server (eliminates the `azure` 0-result class of bugs).
- **Pinned Fast-Path (Fix Short-Session Tax):** Allow pinning 1–2 ultra-frequent local servers/tools into a tiny direct profile so short 2-call tasks pay zero discovery round-trips.
- **Deterministic Read/Exec Classification:** Combine MCP standard annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`) + static verb rules + persisted per-tool overrides, with **fail-closed default (`exec`)** for unknown tools (ported from `IcyLoom`).
- **Full Loopback Auth + Untrusted Output Framing:** Require `X-Auth-Token` on **all** `/api/*` endpoints (including `GET`), keeping only minimal `/health -> {"ok": true}` unauthenticated; wrap returned tool payloads with explicit untrusted-data boundaries (`CaMeL` / `arXiv:2506.08837`).
- **Honest Timeout Handling (Zero Blind Retries):** If an `mcp_exec` call times out, return explicit `TIMEOUT_UNKNOWN_STATE` + idempotency warning so agents never hallucinate "done" or double-execute writes (`sources/14_mcp-gateway-criticism.md`).
- **Automated Regression Tests & Held-Out Benchmark:** Add automated tests specifically for hash-drift quarantine, circuit-breaker trip/recovery, timeout honesty, and a held-out 50-query FR/EN discovery suite.

---

## 2. Unified-Memory-MCP

### Audited Real Issues
1. **No Fact Lifecycle / Contradiction Handling:** `memories` table deduplicates only exact normalized text (`content_hash` SHA-256). Updating a decision or fixing an outdated fact leaves both old and new entries active in recall, causing stale contradictions.
2. **Unauthenticated Local Read Endpoints:** `GET /api/memories`, `/api/recall`, `/api/handoffs`, `/api/locks`, `/api/warm`, and `/api/events` have no CSRF/token check — only mutating `POST`/`DELETE` routes check `X-Memory-Token`.
3. **Coarse Whole-Project Locks:** `memory_lock` locks an entire `project` string with a 30-min TTL, which can block parallel agents working on unrelated files in the same repo.
4. **Hardcoded Windows Path Fallback:** `HERMES_MEM_DIR` falls back to a hardcoded user-specific Windows path instead of portable user-home/XDG resolution, breaking portability on Linux/macOS/other machines.
5. **Dual-Engine Sync Drift Risk:** `qdrant_synced` tracks sync status, but if Qdrant is temporarily offline, semantic recall degrades silently without an explicit catch-up reconciliation queue.

### Unified Solutions
- **Zero-LLM Bi-Temporal Fact Lifecycle (`Zep` + `CRT`):** Add `status` (`active` | `superseded` | `retracted`), `supersedes_id`, `valid_until`, and `provenance` (`verified` | `observed` | `inferred`) columns to SQLite. Default `memory_recall` returns only `active` facts ranked by provenance + recency + relevance; historical records remain auditable by ID. Zero LLM tokens spent on write.
- **Full Token Protection on All Local Routes:** Gate all `/api/*` reads and SSE `/api/events` behind the local session token (injected only into the served loopback dashboard HTML or via header for hooks/CLI).
- **Advisory Scope Leases Instead of Hard Repo Deadlocks (`CoAgent` / `STORM`):** Upgrade locks to optional `scope` (e.g., `project:path/glob`) with short default TTL (15 min) + conflict warnings surfaced directly inside `memory_recall` so a second agent patches its plan early instead of blocking or colliding at merge time.
- **Portable Config & Automatic Qdrant Backfill:** Replace hardcoded paths with `os.path.expanduser` / XDG / env overrides, and run a lightweight background sync pass for `qdrant_synced = 0` entries whenever Qdrant comes back online (while guaranteeing **100% full functionality on SQLite FTS5 alone** when Qdrant is off).

---

## 3. IcyLoom (`v2.4.0`)

### Audited Real Issues
1. **Duplicate Gateway Role:** Overlaps directly with `Smart-MCP-Router` as a second standalone MCP gateway daemon.
2. **Higher Tool Surface:** Exposes `21` MCP tools instead of a minimal frozen `4`-tool prefix, adding unnecessary schema tokens to every client prompt.
3. **Maintenance Overhead:** Separate Python codebase, SQLite DB, PyPI package, and npm wrapper to keep synced alongside `Smart-MCP-Router`.

### Unified Solutions
- **Consolidate Best Primitives Into Engine 1, Retire Standalone Daemon:** Port IcyLoom's strongest battle-tested security features — **fail-closed denial of unknown tools**, **tool-drift journal**, **role/root path boundaries**, and **honest token-savings ledger** — directly into the unified Smart MCP Gateway (`4` frozen tools), then mark `icy-loom` as superseded by the unified environment.

---

## 4. Osiris (`v0.2.0`)

### Audited Real Issues
1. **Overlap With Native Client Features:** Modern agent runtimes (`Claude`, `Hermes` native `prompt_caching` + `micro_compact`) already handle prefix caching and compaction natively, making a heavy external context proxy redundant or counterproductive.
2. **Packaging Drift:** GitHub `v0.2.0` published while PyPI/npm distribution remained under repair.
3. **Cognitive / Setup Friction:** Requiring agents to manage another standalone MCP server just for context budgeting adds extra tool-call turns.

### Unified Solutions
- **Extract Only Deterministic Guards, Drop Heavy Proxy Layer:** Keep Osiris's highest-signal lightweight ideas — **loop-credit guard** (detecting repeated failing tool signatures in the gateway) and **honest `unverified` vs `verified` state markers** (in Unified Memory provenance) — without running a separate context server.

---

## 5. IcyCache (`v0.6.0`)

### Audited Real Issues
1. **Superseded by Native Provider Caching:** Intercepting raw LLM HTTP traffic to cache full completions breaks streaming UX, complicates multi-provider auth, and yields lower ROI than native 90%-discount KV prompt caching.
2. **Test & Codebase Friction:** Mixed FR/EN codebase; standalone `test_cacheforge*.py` scripts calling `sys.exit()` at import time outside pytest; async test runner quirks.

### Unified Solutions
- **Retire Standalone LLM Proxy:** Do **not** put an HTTP LLM proxy in front of model APIs. Instead, keep the two ideas that genuinely pay off: (1) **deterministic L1 tool-output caching** for read-only MCP calls inside Engine 1, and (2) **compact output truncation + handle retrieval (`_router/more`)** so huge tool outputs never flood the LLM context.

---

## 6. KYRX (`v0.4.0`)

### Audited Real Issues
1. **High Adoption Friction for Daily Solo/Dual-Agent Work:** Full content-addressed fleet reducers + WASM sandbox are impressive for large multi-agent fleets, but too heavy for everyday switching between `Claude`, `Codex`, `Hermes`, and `Antigravity`.
2. **Isolated State Store:** Maintains its own coordination ledger disconnected from `Unified-Memory-MCP` and `Smart-MCP-Router`.

### Unified Solutions
- **Adopt the "Handles, Not Prose" Primitive in Engine 2:** Bring KYRX's highest-ROI insight — storing large outputs/diffs/logs locally behind short **content-addressed handles (`blake3`/`sha256` refs)** so handoffs and cross-agent messages pass tiny pointers instead of raw transcripts — directly into Unified Memory's handoff protocol. Keep the heavy WASM fleet engine optional/archived rather than forcing it into the daily core.

---

## 7. mcp-loom-mcp (`v0.1.x`)

### Audited Real Issues
1. **Not Production-Ready:** Explicitly flagged as under repair; earlier `94–99%` savings claims were invalidated because they measured anchor size alone without total prompt overhead.
2. **Negative Token ROI on Small Models/Docs:** Fixed anchor overhead cost **more** tokens than the raw baseline on small local models and short documents.
3. **French-Only Internals:** Code, comments, and docs in French while README is English, limiting external contributors.

### Unified Solutions
- **Retire Repo & Keep Only Proven SQLite FTS5 Patterns:** Drop the anchor-rewriting tax completely; preserve clean SQLite FTS5 tokenization and exact-match ranking inside Engine 2 (`Unified Memory`), fully standardized in English code/docs.

---

## 8. Mcp-QadGraph (`v0.1.1`)

### Audited Real Issues
1. **$O(n^2 \cdot d)$ Pure-Python Cosine Ceiling:** Computing pairwise similarity in pure Python scales poorly and forces strict point caps.
2. **Tight Schema Coupling:** Hardcoded to Qdrant + one specific memory payload schema (`type`, `session`, `text`/`summary`).
3. **Thin Test Coverage & Separate Process:** Only dashboard security tests (`tests/test_security.py`) run without Qdrant; adds yet another port and server to manage.

### Unified Solutions
- **Fold Lightweight Memory Diagnostics Into the Unified Dashboard:** Embed a clean, bounded **Memory Health & Duplicate Inspector** tab inside the unified dashboard (using Qdrant's native server-side nearest-neighbor search instead of $O(n^2)$ Python loops, plus SQLite duplicate/stale-fact counts) so you see the shape of your memory with **zero extra server processes**.

---

## Cross-Cutting Systemic Issues Fixed by Unification

| Systemic Pain Point | Root Cause Across 8 Repos | Unified Architectural Fix |
|---|---|---|
| **RAM Exhaustion (>35% cap on 32 GB)** | Running 6–8 resident Python/Node daemons + heavy embedders simultaneously | 2 lightweight engines + lazy child-server spawning + idle shutdown + 60s ONNX idle unload + host RAM kill-switch |
| **Config & Port Sprawl** | Different ports, tokens, JSON configs per client (`Claude`, `Codex`, `Hermes`, `Antigravity`, `OpenCode`) | One unified config file + one CLI (`--init --all --dry-run` with `.bak` & `--undo`) |
| **FR/EN Inconsistency** | Mixed French dashboards/errors with English READMEs | 100% English code, CLI, errors, and dashboard UI (with optional localized README summary) |
| **Security Inconsistency** | Different CSRF/token rules per server; unprotected `GET` routes | Single shared security contract: loopback-only bind, token required on all `/api/*`, SHA-256 tool pinning, fail-closed defaults, `gitleaks` CI gate |
