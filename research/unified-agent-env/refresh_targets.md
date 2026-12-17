# Refresh Targets — `unified-agent-env`

Use this checklist on future `update unified-agent-env` runs to refresh only what changed instead of re-running the full investigation.

## 1. Protocol & Standards Watchlist
- **MCP Spec — Dynamic Tool Discovery (`SEP-1821` / `tools/filtering`)**: Track whether native MCP clients standardize server-side filtering and how it impacts the 4-tool gateway design.
- **MCP Security Spec**: Track official client-side tool-description signing / capability manifests vs local hash pinning.
- **Anthropic / OpenAI / Gemini Native Tool Search & Prompt Caching**: Monitor changes to KV-cache prefix invalidation rules and cache-read pricing.

## 2. Benchmarks & Quantitative Baselines to Re-Measure
- **Smart MCP Router Discovery Accuracy**: Build a held-out FR/EN test set (not author-written) and re-measure after fixing the `azure` 0-result discovery bug.
- **End-to-End Router Latency**: Measure real p50/p95 per-server latency across STDIO + Streamable HTTP (currently unmeasured outside replay).
- **RAM Budget on 32 GB CPU-Only Host**: Measure combined RSS of `Router + Unified Memory (idle vs ONNX active) + Qdrant` against the 35% hard / 45% max host RAM ceiling.
- **Memory Recall Precision**: Benchmark SQLite FTS5 alone vs FTS5 + ONNX hybrid recall on 50 real multi-agent handoff queries.

## 3. Adversarial Triggers (Re-Evaluate Architecture If True)
- All major clients (`Claude`, `Codex`, `Hermes`, `Antigravity`, `OpenCode`) adopt a shared cross-client MCP lifecycle + RAM manager natively.
- Local SQLite vector extensions (`sqlite-vec` / embedded HNSW) mature enough on Windows Python/Node to replace the separate Qdrant process cleanly with lower RAM.
