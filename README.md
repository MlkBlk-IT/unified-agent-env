<div align="center">

# Unified AI Agent Environment

**One Local-First Control Plane for MCP Routing, Shared Multi-Agent Memory, Context Economy & Security**

*Built for real daily workflows on a single 32 GB CPU-only laptop (`0 GPU`, `$0` budget).*

![Status](https://img.shields.io/badge/Status-v0.2.0_Runnable_%2B_Dashboard-17A398?style=for-the-badge&labelColor=0b1f4d)
![Architecture](https://img.shields.io/badge/Core-8_Frozen_MCP_Tools_%2B_Plugins-38bdf8?style=for-the-badge&labelColor=0b1f4d)
![Hardware](https://img.shields.io/badge/CPU_Only_%C2%B7_0_GPU-6be04b?style=for-the-badge&labelColor=0b1f4d)
![License](https://img.shields.io/badge/License-MIT-4285f4?style=for-the-badge&labelColor=0b1f4d)

<br/>

<img src="assets/unified-mcp-announcement.svg" width="100%" alt="Unified AI Agent Environment — Smart MCP Router, Unified Memory & Consolidated MCP Ecosystem" />

</div>

---

## Why This Project Exists

After building and running **8 separate MCP / AI-infrastructure projects** (`Smart-MCP-Router`, `Unified-Memory-MCP`, `IcyLoom`, `Osiris`, `IcyCache`, `KYRX`, `mcp-loom-mcp`, `Mcp-QadGraph`) across `Claude`, `Codex`, `Hermes`, `Antigravity`, and `OpenCode`, two hard truths became obvious:

1. **Fragmentation kills daily reliability.** Maintaining 6–8 separate servers, configs, dashboards, and ports creates RAM sprawl, broken imports, and overlapping features.
2. **Real AI agent bottlenecks are structural, not prompt-wording issues.** Agents fail daily because of **tool-schema bloat** (25k–62k tokens wasted before turn 1), **context amnesia** across tools, **stale/contradictory memories**, **silent security drift (tool poisoning / rug pulls)**, and **RAM spikes on CPU-only machines**.

This repository is the **unified home** where we fix every documented issue across all 8 legacy MCP projects and consolidate only the proven, high-ROI capabilities into **one simple, modular, local-first environment**.

---

## The Core Architecture (Simple, Modular, Effective)

Instead of creating a bloated monolith, the environment separates cleanly into **2 decoupled local engines** behind **1 unified CLI, config, and dashboard**:

```text
  AI Clients (Claude · Codex · Hermes · Antigravity · OpenCode · Any MCP Client)
        │                                             │
        │ 1 frozen MCP entry (~2 KB tools/list)       │ Shared MCP memory bus
        ▼                                             ▼
┌─────────────────────────────────────────┐   ┌─────────────────────────────────────────┐
│  ENGINE 1: SMART MCP GATEWAY            │   │  ENGINE 2: UNIFIED MEMORY & COORD BUS   │
│  4 frozen tools: discover/read/exec/st  │◄─►│  5 tools: recall/remember/handoff/lock  │
│  • Hybrid lexical+semantic discovery    │   │  • Tier 1: SQLite FTS5 (mandatory, <5ms)│
│  • Lazy-start, idle stop, RAM kill-sw   │   │  • Tier 2: Qdrant + CPU ONNX (optional) │
│  • Fail-closed unknown-tool denial      │   │  • Tier 3: Warm ACTIVE_STATE.md sync    │
│  • SHA-256 tool-hash quarantine         │   │  • Bi-temporal status (active/superseded│
│  • Read/Exec split + no blind retries   │   │  • Short-TTL advisory leases + handles  │
│  • Pinned fast-path + L1 read cache     │   │  • Zero-LLM deterministic provenance    │
└─────────────────────────────────────────┘   └─────────────────────────────────────────┘
                    │                                             │
                    └──────────────┬──────────────────────────────┘
                                   ▼
             Unified Local CLI · Single Config · Authenticated Dashboard
```

---

## Malik's 5 Laws (Design Theory)

Full rationale and step-by-step roadmap: **[docs/THEORY_AND_ROADMAP.md](docs/THEORY_AND_ROADMAP.md)**

1. **Freeze the Prefix, Load on Demand:** Never mutate `tools/list` mid-session. Keep the static tool prefix ~2 KB so provider KV prompt caching stays hot (validated by `RAG-MCP`, `ScaleMCP`, `Tool Attention`, Anthropic Tool Search).
2. **SQLite First, Vectors Second (Graceful Degradation):** Exact lexical recall (`SQLite FTS5`) works in <5 ms with zero RAM overhead; semantic embeddings (`Qdrant + CPU ONNX`) are an optional booster that unloads automatically after 60 s idle.
3. **Facts Have Lifecycles, Not Just Hashes:** SHA-256 deduplication stops exact duplicates, not outdated truth. Every memory carries deterministic `status` (`active` / `superseded` / `retracted`) and provenance (`verified` > `observed` > `inferred`) — zero LLM calls required on write (`Zep`, `Mem0`, `CRT`).
4. **Structural Security Over Heuristic Filters:** Pin tool definitions by SHA-256 (quarantine on drift), split read vs. mutating calls (`auto` never auto-executes), deny unknown tools fail-closed, frame all tool/memory outputs as untrusted data, and never silently retry timed-out writes (`Invariant Labs`, `CaMeL`, `arXiv:2506.08837`).
5. **Simple Beats Clever (KISS & Measured ROI):** Consolidate *proven capabilities*, never blind code merges. Cut any legacy middleware that costs more tokens/latency than native client features (e.g., short-session pinned fast-path, retiring redundant LLM prompt proxies).

---

## Documented Issues & Unified Solutions (All 8 MCP Projects)

Every real limitation audited across the existing repos — and its exact architectural fix — is tracked in **[docs/MCP_ISSUES_AND_SOLUTIONS.md](docs/MCP_ISSUES_AND_SOLUTIONS.md)**:

| Legacy Project | Primary Audited Issues | Unified Fix in This Environment |
|---|---|---|
| **Smart-MCP-Router** | `azure` 0-result discovery bug; read/exec false positives; unauthenticated `GET` state endpoints; `-28.1%` overhead on tiny 1–2 server traces; Windows-only tray/paths | Hybrid FTS5 + weighted semantic discovery + explicit server fallback; pinned fast-path; token-gated APIs; MCP annotation + override classifier; explicit `TIMEOUT_UNKNOWN_STATE` |
| **Unified-Memory-MCP** | No fact invalidation/superseding (stale contradictions); unauthenticated `GET` memory/handoff reads; rigid whole-project locks; hardcoded Windows fallback path | Bi-temporal `status` + `supersedes_id` + deterministic provenance; full local-token auth; short-TTL advisory file/scope leases; portable XDG/env paths |
| **IcyLoom** | Separate Python daemon duplicating gateway role; 21 tools exposed instead of 4 frozen tools | Merge its best security primitives (fail-closed unknown-tool denial, roles, root bounds, drift journal) directly into Engine 1 |
| **Osiris** | Extra middleware layer overlapping native prompt caching & compaction; PyPI/npm packaging drift | Keep only lightweight deterministic loop-credit + honest `unverified` state markers; drop heavy prompt middleware |
| **IcyCache** | Standalone LLM proxy superseded by native provider prompt caching (`1h` cache); FR/EN split & test-runner quirks | Retire proxy runtime; retain only compact response-compression / L1 deterministic read-cache lessons |
| **KYRX** | Standalone fleet plane with high adoption friction for solo/dual-agent daily work | Import its core primitive (**content-addressed handles** instead of dumping huge transcripts into handoffs) into Engine 2 |
| **mcp-loom-mcp** | Early v0.1.x not production-ready; fixed anchor overhead cost *more* tokens on small docs/models | Retire standalone repo; absorb clean SQLite FTS5 indexing patterns without mandatory anchor tax |
| **Mcp-QadGraph** | Pure-Python $O(n^2 \cdot d)$ cosine cap; tightly coupled to one Qdrant payload schema; read-only separate server | Fold lightweight vector-cluster & duplicate diagnostics into the unified dashboard (with bounded/sampled computation) |

---

## Deep Research Backing (`/deep-research`)

Every architectural decision in this repo is backed by a triangulated, adversarially reviewed research dossier in **[research/unified-agent-env/](research/unified-agent-env/)**:

- **[Research Plan & Falsifiable Hypotheses (H1–H4)](research/unified-agent-env/plan.md)**
- **[Full Triangulated Synthesis & Adversarial Critique](research/unified-agent-env/2026-12-17_architecture-synthesis.md)**
- **[Scored Source Index (14 sources)](research/unified-agent-env/sources.csv)** — covering `RAG-MCP` (`arXiv:2505.03275`), `ScaleMCP` (`arXiv:2505.06416`), `Dynamic ReAct` (`arXiv:2509.20386`), `Tool Attention` (`arXiv:2604.21816`), `Anthropic Tool Search & Caching`, `Mem0` (`arXiv:2504.19413`), `Zep/Graphiti` (`arXiv:2501.13956`), `CaMeL` (`arXiv:2503.18813`), `Design Patterns for Securing LLM Agents` (`arXiv:2506.08837`), `Invariant Labs Tool Poisoning`, `CoAgent/STORM`, `CRT`, and production MCP gateway failure modes.
- **[Atomic Findings (`F1–F4`)](research/unified-agent-env/findings/)** & **[Refresh Targets](research/unified-agent-env/refresh_targets.md)**

---

## Simple 4-Phase Execution Roadmap

| Phase | Goal | Concrete Deliverable & Exit Gate |
|---|---|---|
| **Phase 1 — Harden Core Gateway** | Fix real bugs & security gaps in Smart MCP Router | Fix `azure` 0-result discovery, add fail-closed unknown-tool denial (from `IcyLoom`), lock down `GET` endpoints, add explicit timeout error (no blind retries), add pinned fast-path. **Gate:** held-out discovery ≥95%, 0 unauth API leaks. |
| **Phase 2 — Upgrade Memory & Coordination** | Fix staleness, auth, and handoff bloat in Unified Memory | Add `status` (`active`/`superseded`) + `supersedes_id` + provenance (`CRT`/`Zep` model), short-TTL scope leases (`CoAgent`), content-addressed artifact handles (`KYRX`), full token auth, zero-Qdrant fallback verified. **Gate:** E2E test suite passing with & without Qdrant. |
| **Phase 3 — Unify CLI, Config & Dashboard** | One install, one config, one UI | Single `init` / `doctor` / `status` CLI across Claude, Codex, Hermes, Antigravity & OpenCode; unified dark dashboard with live calls, RAM kill-switch, memory lifecycle, handoffs & lightweight Qdrant diagnostics (from `Mcp-QadGraph`). **Gate:** <35% host RAM ceiling under load, sub-25ms loopback overhead. |
| **Phase 4 — Benchmark, Archive & Ship v1.0** | Prove real numbers & cleanly deprecate legacy repos | Publish honest held-out benchmarks (tokens, real p50/p95 latency, RAM RSS), tag v1.0 release, add migration notices to legacy MCP repos. **Gate:** reproducible benchmark script + `gitleaks` 0 findings + CI green on Win/Linux/macOS. |

---

## Quickstart — Full Unified MCP Server & Authenticated Dashboard (Zero Required Dependencies)

Everything runs out of the box on `Python 3.12+` stdlib + SQLite WAL/FTS5 (`~29–34 MB` RSS, zero GPU, `$0`):

```powershell
# 1. Start the unified Streamable HTTP MCP server (/mcp) + Authenticated 7-View Command Center Dashboard
$env:PYTHONPATH="src"
py -3.12 -m unified_agent_env.cli serve --transport http --host 127.0.0.1 --port 8790
# Open http://127.0.0.1:8790/ in your browser

# 2. Or run as a pure STDIO MCP server (for Claude Desktop / CLI clients)
py -3.12 -m unified_agent_env.cli serve --transport stdio

# 3. Health check, plugins & multi-client config detection (safe --dry-run default)
py -3.12 -m unified_agent_env.cli doctor
py -3.12 -m unified_agent_env.cli plugins
py -3.12 -m unified_agent_env.cli clients

# 4. Run full automated test suite (12/12 unit + E2E + STDIO bridge + strict auth + 4-client concurrency)
py -3.12 -m unittest discover -s tests -v

# 5. Optional: run live multi-AI tool-calling verification against any OpenAI-compatible local/free endpoint
py -3.12 scripts/verify_multi_ai.py
```

---

## Repository Layout

```text
├── README.md                                  # Project overview, architecture & quickstart
├── pyproject.toml                             # Python 3.12+ package (`uae` CLI, stdlib core + optional extras)
├── config.example.json                        # Unified local-first config template
├── src/unified_agent_env/
│   ├── cli.py                                 # Unified CLI (`serve`, `doctor`, `status`, `plugins`, `clients`, `init`)
│   ├── config.py                              # Portable UAE_HOME / XDG paths, API token & .bak helper
│   ├── kernel/
│   │   ├── bus.py                             # 8 frozen tools, L1 read cache, _router/more pagination & plugin hooks
│   │   └── storage.py                         # SQLite WAL + FTS5 brain (bi-temporal facts, leases, handles, pins, audit, SSE)
│   ├── gateway/
│   │   ├── bridge.py                          # Real external MCP STDIO & Streamable HTTP bridge with env allowlist
│   │   ├── discovery.py                       # Bilingual FR/EN weighted ScaleMCP discovery + server fallback
│   │   └── lifecycle.py                       # Cross-platform RAM monitor, lazy-start, kill-switch & TIMEOUT_UNKNOWN_STATE
│   ├── transport/
│   │   ├── protocol.py                        # Zero-dep MCP JSON-RPC 2.0 protocol handler (8 frozen tools + resources)
│   │   ├── stdio_server.py                    # MCP STDIO server (NDJSON & Content-Length framing)
│   │   └── http_server.py                     # Streamable HTTP (/mcp) + strictly X-UAE-Token-gated Dashboard API & SSE
│   ├── security/
│   │   └── guard.py                           # Fail-closed unknown denial, SHA-256 drift quarantine, read/exec, loop-guard, secret scan
│   ├── clients/
│   │   └── installer.py                       # 7 AI Clients Hub detector & safe .bak config generator
│   ├── plugins/
│   │   ├── sdk.py                             # Minimal Plugin & Hook contract (`before_call`, `after_call`, `on_drift`)
│   │   └── loader.py                          # Dynamic hot-reload loader with crash isolation
│   └── dashboard/
│       └── index.html                         # 7-view authenticated Command Center (Gateway, Playground, Memory, Handoffs, Topology/Qdrant, AI Clients)
├── plugins/                                   # Organic plug-and-play plugins
│   ├── security_guard/                        # Secret-pattern blocker & prompt-injection output advisory hook
│   ├── handles_store/                         # SHA-256 content-addressed handles (ex-KYRX)
│   ├── semantic_memory/                       # Optional Tier-2 Qdrant HTTP probe + CPU ONNX booster
│   └── vector_visualizer/                     # Bounded memory & provenance health diagnostics (ex-Mcp-QadGraph)
├── tests/
│   ├── test_kernel_skeleton.py                # 9 microkernel core unit tests
│   └── test_full_unified_mcp.py               # Full E2E: real STDIO child bridge, cache, pagination, strict auth & multi-client MCP
├── scripts/
│   └── verify_multi_ai.py                     # Live multi-AI tool-calling harness across OpenAI-compatible endpoints
├── docs/
│   ├── MCP_ISSUES_AND_SOLUTIONS.md            # Audited issues across all 8 MCP repos + unified fixes
│   └── THEORY_AND_ROADMAP.md                  # Malik's 5 Laws, YAGNI cut-list & step-by-step plan
├── research/
│   └── unified-agent-env/                     # Auditable /deep-research dossier (plan, 14 sources, findings, critique)
└── LICENSE                                    # MIT
```

---

<sub>Designed & orchestrated by **Malik Belkacemi ([MlkBlk-IT](https://github.com/MlkBlk-IT))** — Montréal · CPU-only, `$0` budget, evidence-first.</sub>
