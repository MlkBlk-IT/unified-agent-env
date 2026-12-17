# F1 — Dynamic Tool Routing & Prefix Cache Preservation

Frozen meta-tools + lazy schema discovery eliminate 50%-99.6% schema bloat on large toolsets (>30 tools) and preserve KV-cache prefixes (sources 01-05), but require hybrid lexical+semantic retrieval (fixing 0-result bugs) and a pinned fast-path for short 1-2 server sessions (source 14).
