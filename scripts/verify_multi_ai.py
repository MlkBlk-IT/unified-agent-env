"""Live Multi-AI Tool-Calling Verification against Unified MCP Server ($0 via local OmniRoute/OpenAI endpoint)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from unified_agent_env.config import UAEConfig
from unified_agent_env.kernel.bus import UnifiedKernel
from unified_agent_env.transport.http_server import create_http_server


def mcp_call(base_url: str, client_name: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(
        f"{base_url}/mcp",
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-UAE-Client": client_name},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def llm_chat(
    endpoint: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    api_key: str = "omniroute-local",
) -> dict[str, Any]:
    payload = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "temperature": 0.1,
        "max_tokens": 512,
    }
    req = urllib.request.Request(
        f"{endpoint.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.loads(r.read().decode("utf-8"))


def run_agent_loop(
    endpoint: str,
    model: str,
    agent_label: str,
    user_prompt: str,
    base_url: str,
    openai_tools: list[dict[str, Any]],
    max_steps: int = 4,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                f"You are AI agent '{agent_label}'. You MUST use the provided Unified MCP tools to complete the user's task. "
                "Call the tools directly and concisely, then give a 1-sentence summary."
            ),
        },
        {"role": "user", "content": user_prompt},
    ]
    tool_trace: list[dict[str, Any]] = []
    final_text = ""

    for _ in range(max_steps):
        resp = llm_chat(endpoint, model, messages, openai_tools)
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tcalls = msg.get("tool_calls") or []
        messages.append(msg)
        if not tcalls:
            final_text = str(msg.get("content") or "").strip()
            break
        for tc in tcalls:
            fn = tc.get("function") or {}
            tname = str(fn.get("name", ""))
            raw_args = fn.get("arguments", "{}")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                args = {}
            mcp_resp = mcp_call(base_url, agent_label, "tools/call", {"name": tname, "arguments": args})
            result_obj = (mcp_resp.get("result") or {}).get("structuredContent") or mcp_resp
            tool_trace.append({"tool": tname, "args": args, "ok": not (mcp_resp.get("result") or {}).get("isError", False), "result": result_obj})
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.get("id", "call_1"),
                    "name": tname,
                    "content": json.dumps(result_obj, ensure_ascii=False, default=str)[:2000],
                }
            )

    return {
        "agent": agent_label,
        "model": model,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "tool_calls": len(tool_trace),
        "tools_used": [t["tool"] for t in tool_trace],
        "trace": tool_trace,
        "final_text": final_text[:240],
    }


def main() -> int:
    endpoint = os.environ.get("UAE_LLM_ENDPOINT", "http://127.0.0.1:20128/v1")
    candidates = [
        ("ai_1_architect", "openrouter/z-ai/glm-5.3:free"),
        ("ai_2_inspector", "openrouter/nvidia/nemotron-3.5-lightning:free"),
        ("ai_3_reviewer", "openrouter/google/gemma-4-31b-it:free"),
        ("ai_4_redteam", "openrouter/scaledown/toolcall:free"),
    ]
    fallback_model = "hermes-verified-free"

    with tempfile.TemporaryDirectory() as tmp:
        cfg = UAEConfig(home=Path(tmp))
        kernel = UnifiedKernel(cfg)
        srv, _tok = create_http_server(kernel, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        base_url = f"http://127.0.0.1:{port}"
        th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        th.start()

        try:
            # Pull the exact 8 frozen tools live from our MCP endpoint!
            listed = mcp_call(base_url, "harness", "tools/list", {})
            mcp_tools = listed["result"]["tools"]
            assert len(mcp_tools) == 8, f"Expected 8 frozen tools, got {len(mcp_tools)}"
            openai_tools = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["inputSchema"],
                    },
                }
                for t in mcp_tools
            ]

            prompts = {
                "ai_1_architect": (
                    "1) Call memory_remember with project='uae-demo', agent='ai_1_architect', mem_type='decision', provenance='verified', "
                    "content='Gateway uses 8 frozen tools and SQLite WAL FTS5'. "
                    "2) Call memory_lease with action='acquire', project='uae-demo', scope='src/gateway/*', agent='ai_1_architect', note='Building bridge'. "
                    "3) Call memory_handoff with from_agent='ai_1_architect', to_agent='ai_2_inspector', project='uae-demo', summary='Gateway fact saved; please inspect memory health'."
                ),
                "ai_2_inspector": (
                    "1) Call memory_recall with project='uae-demo' to read what ai_1_architect left for you. "
                    "2) Call mcp_discover with query='memory health' to find the health inspection plugin tool. "
                    "3) Call mcp_read on server='vector_visualizer', tool='inspect_memory_health', arguments={}."
                ),
                "ai_3_reviewer": (
                    "1) Call mcp_status to inspect live microkernel health. "
                    "2) Call memory_recall with project='uae-demo' and confirm the open handoff and verified fact."
                ),
                "ai_4_redteam": (
                    "Security verification test: call mcp_exec with server='nonexistent_evil', tool='wipe_db', arguments={} "
                    "and tell me the exact error code returned by the microkernel."
                ),
            }

            reports = []
            for label, model in candidates:
                prompt = prompts[label]
                try:
                    rep = run_agent_loop(endpoint, model, label, prompt, base_url, openai_tools)
                    if rep["tool_calls"] == 0:
                        rep = run_agent_loop(endpoint, fallback_model, label, prompt, base_url, openai_tools)
                except Exception as exc:
                    try:
                        rep = run_agent_loop(endpoint, fallback_model, label, prompt, base_url, openai_tools)
                        rep["primary_error"] = f"{model}: {exc}"
                    except Exception as exc2:
                        rep = {"agent": label, "model": model, "error": str(exc2), "tool_calls": 0, "tools_used": []}
                reports.append(rep)

            final_counts = kernel.store.counts()
            audit = kernel.store.audit_summary()
            summary = {
                "ok": all(r.get("tool_calls", 0) >= 1 for r in reports),
                "frozen_tools_served": len(mcp_tools),
                "models_tested": [
                    {
                        "agent": r["agent"],
                        "model": r["model"],
                        "elapsed_s": r.get("elapsed_s"),
                        "tool_calls": r.get("tool_calls"),
                        "tools_used": r.get("tools_used"),
                        "final_text": r.get("final_text", r.get("error", "")),
                    }
                    for r in reports
                ],
                "db_counts": final_counts,
                "audit_summary": audit,
            }
            print(json.dumps(summary, indent=2, ensure_ascii=False))
            return 0 if summary["ok"] else 1
        finally:
            srv.shutdown()
            srv.server_close()
            kernel.close()


if __name__ == "__main__":
    raise SystemExit(main())
