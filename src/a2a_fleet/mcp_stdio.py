"""stdio <-> HTTP bridge for the fleet's MCP endpoint.

Every agent harness can launch a stdio MCP server; not every one can attach a
bearer token to a remote HTTP server. This bridge makes them all equal:

    fleet --url http://10.147.0.2:8765 mcp-stdio      (token in FLEET_TOKEN)

It carries no logic. The node's `/mcp` endpoint is stateless and answers each
JSON-RPC message in a single HTTP response, so the bridge forwards one line in,
one line out. Tools, auth, policy and audit all stay on the node.
"""
from __future__ import annotations

import json
import sys
from typing import TextIO

import httpx


def _error(msg_id, text: str) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32000, "message": text}})


def forward(client: httpx.Client, line: str) -> str | None:
    """Send one JSON-RPC message to the node; return the line to print, if any."""
    try:
        msg = json.loads(line)
    except json.JSONDecodeError:
        return _error(None, "invalid JSON")
    msg_id = msg.get("id") if isinstance(msg, dict) else None
    try:
        r = client.post("/mcp", content=line.encode("utf-8"))
    except httpx.HTTPError as e:
        return None if msg_id is None else _error(msg_id, f"fleet node unreachable: {type(e).__name__}")
    if r.status_code == 401:
        return None if msg_id is None else _error(msg_id, "fleet node rejected the token (set FLEET_TOKEN)")
    if not r.content:  # notifications are accepted without a body
        return None
    if r.status_code >= 400 and msg_id is not None and "jsonrpc" not in r.text:
        return _error(msg_id, f"fleet node answered {r.status_code}: {r.text[:300]}")
    return r.text.strip().replace("\n", " ")


def run(url: str, token: str, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
    # UTF-8 with bare newlines whatever the console's code page: the protocol is line-delimited JSON.
    stdin = stdin or open(sys.stdin.fileno(), encoding="utf-8", newline="\n", closefd=False)
    stdout = stdout or open(sys.stdout.fileno(), "w", encoding="utf-8", newline="\n", closefd=False)
    with httpx.Client(base_url=url.rstrip("/"), timeout=httpx.Timeout(90, connect=5), headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream"}) as client:
        for line in stdin:
            if not line.strip():
                continue
            out = forward(client, line.strip())
            if out is not None:
                stdout.write(out + "\n")
                stdout.flush()
