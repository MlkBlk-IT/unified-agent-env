"""Hybrid ScaleMCP-inspired tool discovery with bilingual FR/EN expansion and explicit server-name fallback."""

from __future__ import annotations

import json
import re
from typing import Any

# Lightweight FR <-> EN synonym normalization so bilingual queries never return 0 hits.
SYNONYMS: dict[str, set[str]] = {
    "memoire": {"memory", "recall", "remember", "fact"},
    "memory": {"memoire", "recall", "remember", "semantic"},
    "securite": {"security", "guard", "secret", "audit"},
    "security": {"securite", "guard", "secret"},
    "fichier": {"file", "read", "path", "handle"},
    "graphe": {"graph", "vector", "topology", "qdrant", "visualizer"},
    "graph": {"graphe", "vector", "topology", "visualizer"},
    "vecteur": {"vector", "qdrant", "semantic", "embedding"},
    "passation": {"handoff", "agent", "handle"},
    "verrou": {"lease", "lock", "scope"},
    "statut": {"status", "health", "inspect"},
    "chercher": {"search", "find", "discover", "query"},
    "base": {"sql", "sqlite", "database", "query"},
    "azure": {"cloud", "foundry", "az"},
}


def _tokens(text: str) -> set[str]:
    base = set(re.findall(r"[0-9a-zA-ZÀ-ÿ]{2,}", text.lower().replace("_", " ").replace("-", " ")))
    return base


def _expand_query_tokens(tokens: set[str]) -> set[str]:
    expanded = set(tokens)
    for tok in tokens:
        if tok in SYNONYMS:
            expanded |= SYNONYMS[tok]
    return expanded


def _schema_keys(schema_json: str) -> set[str]:
    if not schema_json or schema_json == "{}":
        return set()
    try:
        parsed = json.loads(schema_json)
    except (json.JSONDecodeError, TypeError):
        return set()
    props = parsed.get("properties") if isinstance(parsed, dict) else None
    if isinstance(props, dict):
        return _tokens(" ".join(props.keys()))
    return set()


def discover_tools(
    tools: list[dict[str, Any]],
    query: str,
    limit: int = 8,
    server: str = "",
    mode: str = "",
) -> list[dict[str, Any]]:
    """
    ScaleMCP-inspired weighted discovery:
    1) Explicit server/mode filters narrow results cleanly.
    2) Direct server-name match always surfaces that server's tools (eliminates 0-result bugs like 'azure').
    3) Weighted token overlap: tool name (4x) + server (3x) + schema params (2x) + description (1x).
    """
    filtered = tools
    if server.strip():
        srv_low = server.strip().lower()
        filtered = [t for t in filtered if srv_low in t["server"].lower()]
    if mode.strip() in ("read", "exec"):
        filtered = [t for t in filtered if t.get("mode") == mode.strip()]

    q = query.strip().lower()
    if not q:
        return [dict(t, _score=1.0) for t in filtered[:limit]]

    raw_toks = _tokens(q)
    q_toks = _expand_query_tokens(raw_toks)
    scored: list[tuple[float, dict[str, Any]]] = []

    for t in filtered:
        srv = t["server"].lower()
        name = t["name"].lower()
        desc = t.get("description", "").lower()
        score = 0.0
        if q == srv or srv in raw_toks or q in srv:
            score += 12.0
        if q == name:
            score += 10.0
        elif q in name:
            score += 8.0
        name_toks = _tokens(name)
        srv_toks = _tokens(srv)
        desc_toks = _tokens(desc)
        param_toks = _schema_keys(t.get("schema_json", "{}"))
        score += 4.0 * len(q_toks & name_toks)
        score += 3.0 * len(q_toks & srv_toks)
        score += 2.0 * len(q_toks & param_toks)
        score += 1.0 * len(q_toks & desc_toks)
        if score > 0:
            item = dict(t)
            item["_score"] = round(score, 2)
            scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["server"], pair[1]["name"]))
    return [t for _, t in scored[:limit]]
