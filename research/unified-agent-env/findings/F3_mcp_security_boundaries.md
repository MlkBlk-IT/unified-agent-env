# F3 — Structural Defense Against Tool Poisoning & Output Injection

SHA-256 tool-definition hash pinning stops Rug Pulls (source 09), while CaMeL-style control/data separation (sources 10, 11) requires strict read/exec splitting, fail-closed unknown tool denial, env allowlists, untrusted output framing, and explicit timeout errors (zero blind retries, source 14).
