# Malik's Theory & Simple Execution Plan

> **Guiding Rule:** *Simple, measurable, and resilient beats clever and fragile.* Every feature must either **save real tokens**, **protect RAM/security**, or **eliminate cross-agent friction** — verified by tests on a single 32 GB CPU-only laptop (`$0` budget).

---

## 1. The Core Theory (Why Current AI Agent Setups Break)

Most developers treat AI agent engineering as **prompt engineering** or **stacking more MCP servers**. In real daily work across multiple AI clients (`Claude`, `Codex`, `Hermes`, `Antigravity`, `OpenCode`), that approach collapses under four physical laws:

1. **The Context Tax Law (Tool Bloat Destroys Both Budget and Intelligence):**
   Loading 50–200 MCP tools upfront wastes 25k–62k tokens on turn 1, degrades attention ("lost in the middle"), and breaks KV prompt caching whenever a server is toggled.
   - *Solution:* **One Frozen Gateway (`~2 KB`, 4 tools)** + hybrid on-demand discovery + pinned fast-path for tiny sessions.

2. **The Multi-Agent Amnesia Law (Transcripts Don't Scale; Structured State Does):**
   Switching from Agent A to Agent B forces the human to become a manual copy-paste router. Dumping raw transcripts wastes tokens; pure vector RAG returns outdated contradictions.
   - *Solution:* **Three-Tier Local Memory** — Hot Working State (`ACTIVE_STATE.md` + handoffs + advisory scope leases) + Tier-1 Exact Lexical (`SQLite FTS5`, <5 ms, always on) + Tier-2 Optional Semantic (`Qdrant + CPU ONNX` with 60 s idle unload) + deterministic bi-temporal fact status (`active` / `superseded`).

3. **The Structural Security Law (Never Trust Text — Enforce Boundaries in Code):**
   LLMs cannot reliably separate system instructions from hostile tool descriptions (Tool Poisoning / Rug Pulls) or malicious tool outputs (Indirect Prompt Injection).
   - *Solution:* **Code-enforced boundaries** — SHA-256 hash pinning with quarantine on drift, strict `read` vs `exec` separation (`auto` never writes), fail-closed denial of unknown tools, least-privilege env allowlists, token-gated local APIs, untrusted-output framing, and honest timeout errors (zero blind retries).

4. **The CPU-Only Sovereignty Law (RAM Is a First-Class Constraint):**
   On a 32 GB laptop running IDE + browser + agents with 0 GPU, resident background daemons kill the machine fast.
   - *Solution:* **Lazy everything** — start MCP servers on first call, kill idle children, enforce hard RAM kill-switch caps (`35%` soft / `45%` hard), and unload CPU ONNX embedding models after 60 s of inactivity.

5. **The Anti-Monolith Law (Unify Capabilities, Not Bloated Codebases):**
   Merging 8 repos blindly creates a fragile Second-System monolith.
   - *Solution:* **2 decoupled engines + 1 CLI + 1 Dashboard.** Keep the Gateway Engine and Memory Engine independently testable with crisp contracts, and ruthlessly delete legacy layers that no longer beat native client features.

---

## 2. What We Explicitly Will NOT Build (YAGNI Guardrails)

To keep the project **simple and shippable**, we explicitly reject:
- ❌ **No LLM-in-the-loop memory extraction on every write** (burns `$`/latency; deterministic provenance + explicit `supersedes_id` is faster, free, and auditable).
- ❌ **No HTTP LLM completion proxy** (retiring `IcyCache`-style interception; native provider prompt caching is cleaner and faster).
- ❌ **No heavy Graph DB or mandatory Qdrant** (SQLite FTS5 must work 100% standalone; Qdrant is an optional booster).
- ❌ **No pessimistic multi-minute mutex locks** (advisory short-TTL scope leases + conflict warnings prevent deadlocks).
- ❌ **No unverified marketing benchmarks** (every number published must come from a reproducible script on a held-out dataset).

---

## 3. Step-by-Step Execution Plan (4 Clean Phases)

### Phase 1 — Harden the Gateway Engine (Smart MCP Router Core)
**Focus:** Fix all real bugs and merge the security core from `IcyLoom`.
1. Fix the `azure` 0-result discovery bug by upgrading `mcp_discover` to **hybrid FTS5 + weighted token/semantic scoring + explicit server-name fallback**.
2. Merge `IcyLoom`'s **fail-closed unknown-tool denial**, **tool-drift SHA-256 quarantine**, and **root-path bounds** — with automated tests verifying every guard.
3. Add **Pinned Fast-Path** (zero discovery overhead when using 1–2 pinned core servers) so short sessions never suffer negative token ROI.
4. Lock down all `/api/*` endpoints behind `X-Auth-Token` (including `GET`), add explicit `TIMEOUT_UNKNOWN_STATE` (zero silent retries on `mcp_exec`), and add lightweight loop-credit detection (from `Osiris`).
- **Exit Gate:** `node --test` 100% green · held-out FR/EN discovery ≥95% · `azure` discovery fixed · 0 unauthenticated `/api/*` endpoints.

### Phase 2 — Harden the Memory & Coordination Engine (Unified Memory Core)
**Focus:** Fix staleness, portability, auth, and handoff token cost.
1. Add deterministic **fact lifecycle columns** (`status`, `supersedes_id`, `valid_until`, `provenance`) to SQLite + update `memory_recall` to filter `active` by default and rank `verified` > `observed` > `inferred`.
2. Upgrade `memory_lock` to **advisory scope leases** (`project` + optional `scope` glob, 15-min TTL) and surface active lease warnings inside `memory_recall`.
3. Add **content-addressed artifact handles** (ported from `KYRX`) so `memory_handoff` attaches compact hashes/summaries instead of giant prose dumps.
4. Gate all read + SSE endpoints behind the local token, remove hardcoded Windows paths, and add automatic catch-up sync for `qdrant_synced = 0` when Qdrant reconnects.
- **Exit Gate:** E2E tests pass in **both** modes (SQLite-only without Qdrant, and SQLite + Qdrant ONNX) · ONNX idle unload returns RAM to baseline · 0 hardcoded paths.

### Phase 3 — One Unified CLI, Config & Dashboard
**Focus:** Turn 2 solid engines into 1 effortless daily experience.
1. Create a single CLI entry point (`init --all --dry-run`, `status`, `doctor`, `start`, `stop`, `undo`) supporting `Claude`, `Codex`, `Hermes`, `Antigravity`, and `OpenCode` with automatic `.bak` backups.
2. Merge into **1 clean English web dashboard** with 5 focused views:
   - **Overview** (gateway + memory health, live token/cache savings, host RAM %)
   - **Tools & Security** (quarantined drift alerts, read/exec overrides, kill-switch log)
   - **Memory & Handoffs** (active facts, superseded history, open handoffs, active leases)
   - **Vector Diagnostics** (bounded duplicate/cluster inspector replacing standalone `Mcp-QadGraph`)
   - **Doctor & Config** (atomic edits + one-click rollback)
- **Exit Gate:** One-command install works cleanly · combined idle RSS under host RAM budget · loopback overhead verified `<25 ms` p95.

### Phase 4 — Reproducible Benchmarks, Migration & Public v1.0
**Focus:** Ship with runtime proof and zero tech debt.
1. Run and publish reproducible benchmarks:
   - Held-out discovery accuracy + token savings (vs Static A and Minimal B, including pinned fast-path)
   - Real end-to-end p50/p95 latency across STDIO + Streamable HTTP
   - Combined RAM footprint (idle vs active ONNX vs kill-switch trip)
   - Memory recall precision (FTS5-only vs FTS5 + ONNX hybrid)
2. Run `gitleaks` (0 findings) + cross-platform CI (Windows, Linux, macOS).
3. Publish `v1.0.0` release and add clean archival/migration banners pointing legacy repos (`icy-loom`, `osiris`, `icycache`, `kyrx`, `mcp-loom-mcp`, `Mcp-QadGraph`) to this unified environment.
