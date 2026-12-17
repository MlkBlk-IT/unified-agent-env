# Deep Research Plan — Unified Local-First AI Agent Environment

- **Date:** 2026-12-17
- **Slug:** `unified-agent-env`
- **Depth:** Medium-Deep (triangulated academic + primary industry + security + opposition sources)
- **Target Hardware & Constraint:** Single 32 GB RAM laptop, CPU-only (`0 GPU`), `$0` recurring budget, multi-client (`Claude`, `Codex`, `Hermes`, `Antigravity`, `OpenCode`).

## 1. Reframed Core Decision

> **How do we consolidate 8 fragmented MCP projects (`Smart-MCP-Router`, `Unified-Memory-MCP`, `IcyLoom`, `Osiris`, `IcyCache`, `KYRX`, `mcp-loom-mcp`, `Mcp-QadGraph`) into ONE simple, reliable, local-first AI agent environment that solves tool-schema bloat, cross-agent context amnesia, RAM exhaustion, coordination conflicts, and MCP security risks — without building an unmaintainable monolith?**

## 2. Falsifiable Hypotheses

| ID | Hypothesis | Falsification Criteria |
|---|---|---|
| **H1** | **Frozen Gateway + Dynamic Discovery**: Replacing *N* static MCP servers with 1 frozen gateway (`~2 KB` schema + on-demand discovery) cuts input tokens and improves tool accuracy on large catalogs (`>30` tools) while keeping LLM prompt-cache prefixes intact. | Refuted if discovery latency/round-trips or semantic misrouting cause net token loss or lower task completion even on large toolsets (`>30` tools). |
| **H2** | **Hybrid Local Memory Bus**: Combining SQLite FTS5 (lexical) + Qdrant/CPU ONNX (semantic with idle unload) + warm structured state (`ACTIVE_STATE.md` + handoffs + TTL locks) beats pure vector RAG and pure flat Markdown for cross-agent continuity on CPU-only hardware. | Refuted if bi-temporal staleness or lock contention breaks continuity without a full graph DB or LLM-in-the-loop extractor. |
| **H3** | **MCP Security Boundaries**: Tool-description hash pinning + read/exec split + env allowlists stop Tool Poisoning / Rug Pulls, **but** do not stop data-plane prompt injection inside tool outputs without output isolation / capability policies. | Refuted if static hash pinning alone prevents indirect prompt injection via returned data. |
| **H4** | **Modular Consolidation (KISS)**: Merging 8 standalone MCP tools into 1 modular control plane (2 core services + shared SQLite/Qdrant core) cuts RAM and operational friction *only if* modules stay decoupled and legacy features that cost more tokens than they save are pruned. | Refuted if unified gateway latency (`300–800 ms` multi-hop penalty) or tight coupling makes the unified system slower/fragiler than direct point-to-point MCP. |

## 3. Sourcing Strategy & Opposition Queries

- **Channels:** arXiv primary papers (`2025–2026`), official Anthropic/Claude engineering docs, security research disclosures (`Invariant Labs`, `CSA`, `ETH Zurich / Google DeepMind`), production engineering post-mortems & criticisms.
- **Triangulation Rule:** Every architectural claim requires ≥3 independent sources across at least 2 distinct source types (Academic, Primary Industry, Security, Production Criticism).
- **Opposition Queries Executed:** MCP router latency overhead (`300–800 ms`), dynamic schema drift & omission, non-idempotent blind retries, false confirmations on timeout, small-toolset negative token ROI (confirming Smart-MCP-Router's own `-28.1%` vs Baseline B finding).

## 4. Risk Register

| Risk | Mitigation in Architecture |
|---|---|
| **Monolith bloat** (porting everything blindly) | Strict YAGNI filter: keep only features with measured positive ROI; drop heavy/redundant layers. |
| **Discovery miss / schema drift** (`azure` 0-result bug) | Hybrid lexical + semantic tool index + fallback raw catalog scan + explicit schema version check. |
| **Stale / contradictory memory** | Add lightweight `status` (`active` / `superseded`) + `valid_from` / `valid_until` timestamps + provenance (Zep/CRT lesson) without requiring an LLM call on write. |
| **Data-plane prompt injection** | Treat all recalled memory & tool outputs as untrusted data; separate control flow (`mcp_read` vs `mcp_exec`) and never auto-execute mutating actions. |
| **Over-locking long agent turns** | Advisory leases with short TTL + explicit file/scope claims + structured handoffs instead of blocking mutexes (CoAgent/CRT lesson). |
