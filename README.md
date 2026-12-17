<div align="center">

<img src="assets/unified-mcp-announcement.svg" width="100%" alt="Unified Agent Env" />

# Unified Agent Env (UAE)

**One local MCP microkernel for AI agents: a frozen 8-tool gateway and a shared memory.**
Python stdlib only · CPU-only · local-first · `$0`

**English** · [Français](README.fr.md)

</div>

> **Status: v0.2.0 — early development, solo project, 4 commits.**
> A working skeleton (kernel, STDIO/HTTP transports, 4 plugins, dashboard, 12 passing tests). It is **not benchmarked yet**. See [What is measured](#what-is-measured-and-what-is-not).

---

## What it is

Running 6–8 separate MCP servers (router, memory, cache, graph…) means 6–8 configs, ports, dashboards and failure modes. UAE consolidates only the capabilities that proved useful into **one process** that any MCP client (Claude, Codex, Hermes, OpenCode, Antigravity…) can talk to over STDIO or Streamable HTTP.

- **Gateway** — one frozen `tools/list`; downstream MCP servers are discovered and called on demand instead of being loaded up front.
- **Memory** — shared SQLite (WAL + FTS5) store with handoffs between agents and short advisory leases. Optional semantic search (Qdrant + CPU ONNX) via plugin.
- **Dashboard** — authenticated local web UI, 7 views.

## The 8 frozen tools

| Engine | Tools |
|---|---|
| Gateway (4) | `mcp_discover` · `mcp_read` · `mcp_exec` · `mcp_status` |
| Memory (4) | `memory_recall` · `memory_remember` · `memory_handoff` · `memory_lease` |

The list never changes during a session, so provider prompt caching is not invalidated when a downstream server is toggled. Verified by probing `tools/list` over STDIO: 8 tools, ≈5.5 KB of JSON.

## Architecture

```
 MCP clients (Claude · Codex · Hermes · OpenCode · …)
            │  STDIO  or  Streamable HTTP (/mcp)
 ┌──────────▼───────────────────────────────────────────┐
 │ transport/   protocol · stdio_server · http_server   │
 ├──────────────────────────────────────────────────────┤
 │ kernel/      bus · storage (SQLite WAL + FTS5)       │
 │ gateway/     discovery · bridge · lifecycle (RAM caps)│
 │ security/    guard (fail-closed)                     │
 │ plugins/     security_guard · handles_store ·        │
 │              semantic_memory · vector_visualizer     │
 └──────────┬───────────────────────────────────────────┘
            │ on demand, idle children killed
      downstream MCP servers (config.json → "servers")
```

## Security model — and its limits

| Mechanism | What it does | Limit (honest) |
|---|---|---|
| Fail-closed unknown tools | Calls to tools not in the index are denied | — |
| `read` / `exec` split | `mcp_read` never executes mutating tools | Classification can be wrong; overridable |
| SHA-256 tool pinning | Quarantines a tool whose schema drifts | **Trust-on-first-use**: detects drift *after* first sight, not a malicious tool from day one. Pre-seed `pinned_servers` to avoid it |
| Provenance (`verified > observed > inferred`) | Labels how reliable a stored fact is | **Self-declared by the calling agent.** The server does not verify it |
| Local token-gated API | Dashboard/HTTP endpoints need a token | Local trust model only; not hardened for network exposure |
| Env isolation | Children do not inherit env by default | — |

## What is measured and what is not

| Item | Value | Status |
|---|---|---|
| Automated tests | 12 / 12 pass (2.6 s, Python 3.12.10) | **MEASURED** 2026-12-17 |
| Frozen tools | 8 (4 + 4) | **MEASURED** |
| `tools/list` payload | ≈5.5 KB (8 tools) | **MEASURED** 2026-12-17 |
| Dependencies | 0 required (`mcp`, `fastembed`, `qdrant-client` optional) | **VERIFIED** (`pyproject.toml`) |
| FTS5 recall latency (“<5 ms”) | — | NOT MEASURED (target) |
| Idle RSS (“~30 MB”) | — | NOT MEASURED in this release |
| Discovery accuracy ≥95 % held-out | — | NOT MEASURED (Phase 1 gate) |
| “25k–62k tokens wasted by 50–200 tools” | — | Literature claim, not measured here; sources in `research/` |
| Legacy router overhead on tiny traces | −28.1 % (worse) | Measured in the legacy repo, **not re-run here** |

RAM caps in `config.example.json` (35 % soft / 45 % host, 350 MB per child, 180 s idle shutdown) are **settings**, not results.

## Quickstart

Requires Python ≥ 3.12. No install step needed to try it.

**PowerShell**
```powershell
$env:PYTHONPATH = "$PWD\src"
python -m unified_agent_env.cli doctor            # runtime, FTS5, security defaults, plugins
python -m unified_agent_env.cli serve             # HTTP /mcp + dashboard on 127.0.0.1:8790
python -m unified_agent_env.cli serve --transport stdio   # for Claude Desktop / CLI clients
python -m unittest discover -s tests              # 12 tests
```

**bash (Linux / macOS)** — *the code is portable; only the Windows path has been run so far*
```bash
export PYTHONPATH="$PWD/src"
python3 -m unified_agent_env.cli doctor
python3 -m unified_agent_env.cli serve
python3 -m unified_agent_env.cli serve --transport stdio
python3 -m unittest discover -s tests
```

Other subcommands: `status`, `plugins`, `clients` (detect/install client config, `--dry-run` by default), `init` (portable `UAE_HOME`, `--dry-run` by default). `pip install -e .` also exposes the `uae` command (declared in `pyproject.toml`).

Dashboard views: overview · servers · tools · memory · handoffs · ecosystem · observatory.

## Roadmap

| Phase | Goal | Exit gate | State |
|---|---|---|---|
| 1 — Harden gateway | Fix legacy router bugs, fail-closed, token-gated APIs, pinned fast-path | Discovery ≥95 % held-out; 0 unauthenticated API leaks | Skeleton present; **gate not measured** |
| 2 — Memory & coordination | Fact lifecycle (`supersedes_id`), advisory leases, content-addressed handoffs | See [`docs/THEORY_AND_ROADMAP.md`](docs/THEORY_AND_ROADMAP.md) | Partially implemented; not benchmarked |
| 3 — One CLI, config, dashboard | `init` / `doctor` / `status`, 7-view dashboard | See docs | CLI + dashboard present; no gate run |
| 4 — Cross-platform packaging | Windows / Linux / macOS | See docs | Not started |

**Next:** a reproducible benchmark for Phase 1 (held-out discovery set + tools/list size + latency + RSS), then port the remaining router/memory capabilities.

---

## The journey — where this comes from

UAE is the end of a chain, not a first idea. Dates are first-commit dates from the local git histories.

| Date | Project | What it tried | Outcome |
|---|---|---|---|
| 2026-08-22 | **Lab-SRV1** | Home lab / infra groundwork | Foundation; where the habit of documenting everything started |
| 2026-10-21 | **mcp-loom-mcp** (Loom) | Index documents with anchors to cut tokens | v0.1.x; anchors cost *more* tokens on small docs → retired, FTS5 indexing kept |
| 2026-10-22 | **CacheForge → IcyCache** | LLM gateway / response cache | Overtaken by native provider prompt caching → retired, compression lessons kept |
| 2026-10-22 | **Mcp-QadGraph** | Vector-cluster diagnostics over Qdrant | O(n²·d) pure-Python cap, one payload schema → folded into the dashboard (bounded/sampled) |
| 2026-10-28 | **Icy-Loom** | Python daemon with security primitives (roles, root bounds, drift journal) | Duplicated the gateway; 21 tools exposed → primitives merged into the kernel |
| 2026-10-31 | **Osiris** | Middleware: loop credit, honest `unverified` markers | Overlapped native caching/compaction → keep only loop credit + `unverified` markers |
| 2026-11-22 | **KYRX** | Fleet plane for multi-agent work | Too much friction solo → keep one idea: content-addressed handles |
| — | **Smart-MCP-Router**, **Unified-Memory-MCP** | On-demand tool router; shared agent memory | Real bugs found (0-result discovery, unauthenticated `GET`s, no fact invalidation) → this is what UAE fixes. *(no git history locally; no dates)* |
| 2026-12-17 | **unified-agent-env** | Merge only what proved its ROI | This repo |

### Why I got here

1. **Fragmentation hurt daily work.** Each tool solved a real problem, but together they meant many configs, ports and dashboards across several AI clients.
2. **Tool bloat is a structural cost.** Loading many tool schemas up front costs context and breaks prompt caching whenever a server is toggled.
3. **Some of my own projects lost to the platform.** Native prompt caching beat my cache proxy; my anchor scheme lost on small documents; my router added overhead on tiny sessions. I recorded those failures instead of hiding them (see [`docs/MCP_ISSUES_AND_SOLUTIONS.md`](docs/MCP_ISSUES_AND_SOLUTIONS.md)) and the rule became: *only keep what has proven ROI.*

### The pipeline I follow

`read the real current state → dated research → cross-check read vs found → explain → propose a minimal delta → validate → execute → verify with evidence.` Every claim in this README is tagged MEASURED / VERIFIED / NOT MEASURED for that reason. The research dossier (14 scored sources, adversarial review — **I have not verified every arXiv reference one by one**) is in [`research/unified-agent-env/`](research/unified-agent-env/).

### Evolution in one line

Many specialised servers → audit of what actually worked → retire the losers, absorb the winners → one kernel with a frozen interface → *(next)* prove it with a benchmark.

## Legacy projects

| Legacy | Fate |
|---|---|
| Smart-MCP-Router, Unified-Memory-MCP | Ported into Engine 1 / Engine 2 (port in progress) |
| IcyLoom, KYRX, QadGraph | Best parts absorbed |
| Osiris, mcp-loom-mcp, IcyCache | Retired; one small idea each kept |

**Deprecation checklist (not done yet):** deprecation note in each legacy README; `npm deprecate` / PyPI notice for any published package; then archive on GitHub.

## Design principles

1. **Freeze the interface.** Never mutate `tools/list` mid-session.
2. **SQLite first, vectors second.** Lexical recall works with zero extra RAM; semantic search is optional.
3. **Facts have lifecycles.** Hash dedup stops duplicates, not stale truth — facts can be superseded.
4. **Enforce in code, not in prompts.** Pinning, read/exec split, fail-closed denial.
5. **Simple beats clever.** Consolidate proven capabilities, never blind code merges; cut anything without measured ROI.

Full write-up: [`docs/THEORY_AND_ROADMAP.md`](docs/THEORY_AND_ROADMAP.md).

## Repository layout

```
src/unified_agent_env/   kernel · gateway · security · transport · plugins · clients · dashboard · cli
plugins/                 security_guard · handles_store · semantic_memory · vector_visualizer
tests/                   test_kernel_skeleton · test_full_unified_mcp
scripts/                 verify_multi_ai.py (live tool-calling check, optional)
docs/                    MCP_ISSUES_AND_SOLUTIONS · THEORY_AND_ROADMAP
research/                deep-research dossier
config.example.json      defaults (copy to your UAE_HOME)
```

<sub>MIT · by **Malik Belkacemi** ([MlkBlk-IT](https://github.com/MlkBlk-IT)) · Montréal · CPU-only, `$0` budget, evidence-first.</sub>