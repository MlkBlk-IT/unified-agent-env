"""Zero-dependency MCP STDIO server loop (supports NDJSON & Content-Length framing)."""

from __future__ import annotations

import json
import sys
from typing import BinaryIO

from unified_agent_env.kernel.bus import UnifiedKernel
from unified_agent_env.transport.protocol import MCPProtocolHandler


def serve_stdio(
    kernel: UnifiedKernel,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    client_name: str = "stdio-client",
) -> int:
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer
    handler = MCPProtocolHandler(kernel)
    kernel.start_janitor()
    try:
        while True:
            line = in_stream.readline()
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue
            use_content_length = False
            if stripped.lower().startswith(b"content-length:"):
                use_content_length = True
                length = int(stripped.split(b":", 1)[1].strip())
                while True:
                    hdr = in_stream.readline()
                    if not hdr or hdr in (b"\r\n", b"\n"):
                        break
                payload = in_stream.read(length)
            else:
                payload = stripped

            if not payload:
                continue
            try:
                msg = json.loads(payload.decode("utf-8"))
            except json.JSONDecodeError:
                resp = handler._error(None, -32700, "Parse error")
            else:
                if isinstance(msg, list):
                    responses = [r for m in msg if (r := handler.handle_message(m, client_name=client_name)) is not None]
                    resp = responses if responses else None
                else:
                    resp = handler.handle_message(msg, client_name=client_name)

            if resp is None:
                continue
            encoded = json.dumps(resp, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            if use_content_length:
                out_stream.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
            else:
                out_stream.write(encoded + b"\n")
            out_stream.flush()
    finally:
        kernel.close()
    return 0
