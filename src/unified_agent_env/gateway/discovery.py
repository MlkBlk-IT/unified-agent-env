"""Hybrid tool discovery with weighted scoring and explicit server-name fallback (fixes 0-result bugs)."""

from __future__ import annotations

import re
from typing import Any


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[0-9a-zA-ZÀ-ÿ_]{2,}", text.lower()))


def discover_tools(
    tools: list[dict[str, Any]],
    query: str,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """
    ScaleMCP-inspired weighted discovery:
    1) Explicit server match always surfaces that server's tools (eliminates 0-result bugs like 'azure').
    2) Weighted token overlap: tool name (4x) + server name (3x) + description/schema keys (1x).
    """
    q = query.strip().lower()
    if not q:
        return tools[:limit]

    q_toks = _tokens(q)
    scored: list[tuple[float, dict[str, Any]]] = []
    for t in tools:
        srv = t["server"].lower()
        name = t["name"].lower()
        desc = t.get("description", "").lower()
        score = 0.0
        if q == srv or srv in q_toks or q in srv:
            score += 10.0
        if q in name:
            score += 8.0
        name_toks = _tokens(name.replace("_", " "))
        desc_toks = _tokens(desc)
        score += 4.0 * len(q_toks & name_toks)
        score += 3.0 * len(q_toks & _tokens(srv))
        score += 1.0 * len(q_toks & desc_toks)
        if score > 0:
            scored.append((score, t))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["server"], pair[1]["name"]))
    return [t for _, t in scored[:limit]]
