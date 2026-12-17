# Anthropic: Tool Search, Code Execution with MCP & Prompt Caching

- **Identifier:** `anthropic.com / claude.com (2025-2026)`
- **Type:** Industry Primary
- **Credibility:** Very High
- **Maps to:** H1, H4

## Grounded Summary

Documents defer_loading / Tool Search to avoid upfront 25k-50k+ schema tax while injecting tool_reference blocks after the static prefix so KV prompt caching (~90% read discount) stays intact. Highlights Context Engineering and tail-end state updates.
