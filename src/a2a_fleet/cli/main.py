"""`fleet` command: node administration and a small REST client.

Onboarding commands (setup, discover, pair, connect, autostart) are in setup.py.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from ..auth import hash_token, new_token
from ..config import INIT_TEMPLATE, config_path, load_config, toml_str


def _append_token(path: Path, name: str, role: str, forwarder: bool = False) -> str:
    token = new_token()
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"\n[[auth.tokens]]\nname = {toml_str(name)}\nrole = {toml_str(role)}\n"
                f"token_sha256 = {toml_str(hash_token(token))}\n" + ("forwarder = true\n" if forwarder else ""))
    return token


def cmd_init(a: argparse.Namespace) -> None:
    path = config_path(a.config)
    if path.exists() and not a.force:
        sys.exit(f"{path} already exists (use --force to overwrite)")
    workdir = str(Path(a.workdir).resolve()).replace("\\", "/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(INIT_TEMPLATE.format(
        node_name=toml_str(a.node_name), bind_host=toml_str(a.bind),
        workdir=toml_str(workdir), workdir_glob=toml_str(workdir + "/**")), encoding="utf-8")
    token = _append_token(path, "admin", "admin")
    load_config(path)  # validate what we wrote
    print(f"Wrote {path}\nAdmin token (shown once, store it safely):\n\n  {token}\n")
    print(f"Next: fleet serve --config \"{path}\"")


def cmd_token(a: argparse.Namespace) -> None:
    path = config_path(a.config)
    if any(t.name == a.name for t in load_config(path).auth.tokens):
        sys.exit(f"a token named '{a.name}' already exists")
    token = _append_token(path, a.name, a.role, a.forwarder)
    print(f"Token '{a.name}' ({a.role}) - shown once:\n\n  {token}\n\nRestart the node to load it.")


def cmd_serve(a: argparse.Namespace) -> None:
    import uvicorn

    from ..app import create_app

    cfg = load_config(a.config)
    host = a.host or cfg.bind_host
    if host in ("0.0.0.0", "::") and not a.allow_any_interface:
        sys.exit("Refusing to bind to every interface: that exposes remote execution to every "
                 "network this machine is on. Bind to your overlay IP, or pass "
                 "--allow-any-interface if a firewall already restricts access.")
    if not cfg.auth.tokens:
        sys.exit("No tokens configured. Run: fleet token new --name admin --role admin")
    uvicorn.run(create_app(cfg), host=host, port=a.port or cfg.port, log_level=a.log_level)


def cmd_audit_verify(a: argparse.Namespace) -> None:
    from ..core.store import open_store

    result = open_store(load_config(a.config)).verify_audit()
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["ok"] else 1)


# ---- REST client ----
def local_endpoint(a: argparse.Namespace) -> tuple[str, str | None]:
    """Which node to talk to, and with which token.

    --url / FLEET_URL / FLEET_TOKEN win. Without them, use this machine's own
    node: its address from the config and the admin token `fleet setup` saved.
    """
    from .. import state

    url, token = a.url or os.environ.get("FLEET_URL"), os.environ.get("FLEET_TOKEN")
    path = config_path(a.config)
    if not (url and token) and path.is_file():
        cfg = load_config(path)
        url = url or f"http://{cfg.bind_host}:{cfg.port}"
        token = token or state.read_admin_token(path)
    return (url or "http://127.0.0.1:8765").rstrip("/"), token


def _client(a: argparse.Namespace) -> httpx.Client:
    url, token = local_endpoint(a)
    if not token:
        sys.exit("No token: run `fleet setup` on this machine, or set FLEET_TOKEN (and FLEET_URL).")
    c = httpx.Client(base_url=url + "/api/v1", timeout=30, headers={"Authorization": f"Bearer {token}"})
    c.node_url = url
    return c


def _call(c: httpx.Client, method: str, path: str, **kw: Any) -> Any:
    kw["params"] = {k: v for k, v in kw.get("params", {}).items() if v is not None}
    try:
        r = c.request(method, path, **kw)
    except httpx.ConnectError:
        sys.exit(f"No node is answering at {getattr(c, 'node_url', c.base_url)}. Start it with `fleet serve`.")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text
        sys.exit(f"error {r.status_code}: {detail}")
    return r.json()


def _show(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _row(t: dict[str, Any]) -> str:
    when = time.strftime("%m-%d %H:%M", time.localtime(t["created_at"]))
    text = t["packet"]["instruction"].replace("\n", " ")[:60]
    return f"{t['id']}  {t['status']:<16}  {t['node']:<12}  {t['packet']['agent']:<8}  {when}  {text}"


def cmd_nodes(a: argparse.Namespace) -> None:
    for n in _call(_client(a), "GET", "/nodes"):
        # configured but not usable shows too: "agents: -" alone gave no clue why (CLI not installed)
        agents = ", ".join(x["name"] if x["available"] else f"{x['name']} (not installed)"
                           for x in n.get("agents", []))
        state = "online " if n.get("online") else "OFFLINE"
        up = f"  up since {time.strftime('%m-%d %H:%M', time.localtime(n['started_at']))}" if n.get("started_at") else ""
        print(f"{n['name']:<16} {state}  running={n.get('running', '-')} queued={n.get('queued', '-')}"
              f"  agents: {agents or n.get('error', '-')}{up}")


def cmd_run(a: argparse.Namespace) -> None:
    c = _client(a)
    instruction = sys.stdin.read() if a.instruction == "-" else a.instruction
    task = _call(c, "POST", "/tasks", json={
        "target_node": a.node, "agent": a.agent, "instruction": instruction, "workdir": a.workdir,
        "memory_ref": a.mem, "resume_session": a.resume, "callback": a.callback,
        "timeout_s": a.timeout, "idempotency_key": a.key})
    print(f"{task['id']}  {task['status']}  (node {task['node']})", file=sys.stderr)
    if not a.wait:
        return print(task["id"])
    while task["status"] in ("queued", "running", "pending_approval"):
        time.sleep(2)
        task = _call(c, "GET", f"/tasks/{task['id']}", params={"node": a.node})
    print(task.get("summary") or task.get("error") or "")
    print(f"status={task['status']} session_id={task.get('session_id')}", file=sys.stderr)
    sys.exit(0 if task["status"] == "succeeded" else 1)


def cmd_ask(a: argparse.Namespace) -> None:
    """Talk to an agent on another machine from this terminal."""
    c = _client(a)
    message = sys.stdin.read() if a.message == "-" else a.message
    r = _call(c, "POST", "/ask", json={"message": message, "node": a.node, "agent": a.agent,
                                       "thread_id": a.thread, "workdir": a.workdir, "wait_s": 45}, timeout=70)
    while r["status"] in ("working", "needs_approval"):
        if r["status"] == "needs_approval":
            print("waiting for approval...", file=sys.stderr)
        r = _call(c, "GET", f"/ask/{r['thread_id']}", params={"wait_s": 45}, timeout=70)
    print(r.get("reply") or f"failed: {r.get('detail')}")
    print(f"thread={r['thread_id']} ({r['agent']} on {r['node']})  continue with: --thread {r['thread_id']}",
          file=sys.stderr)
    sys.exit(0 if r["status"] == "replied" else 1)


def cmd_mcp_stdio(a: argparse.Namespace) -> None:
    from ..entry.mcp_stdio import run

    run(a.url or os.environ.get("FLEET_URL") or "http://127.0.0.1:8765", os.environ.get("FLEET_TOKEN", ""))


def cmd_status(a: argparse.Namespace) -> None:
    _show(_call(_client(a), "GET", f"/tasks/{a.task_id}", params={"node": a.node}))


def cmd_ls(a: argparse.Namespace) -> None:
    for t in _call(_client(a), "GET", "/tasks", params={"node": a.node, "status": a.status, "limit": a.limit}):
        print(_row(t))


def cmd_log(a: argparse.Namespace) -> None:
    c, offset = _client(a), 0
    while True:
        chunk = _call(c, "GET", f"/tasks/{a.task_id}/log",
                      params={"node": a.node, "offset": offset, "stream": a.stream})
        sys.stdout.write(chunk["text"])
        sys.stdout.flush()
        offset = chunk["next_offset"]
        if chunk["eof"] or (not a.follow and not chunk["text"]):
            return
        if not chunk["text"]:
            time.sleep(1)


def cmd_cancel(a: argparse.Namespace) -> None:
    t = _call(_client(a), "POST", f"/tasks/{a.task_id}/cancel", params={"node": a.node})
    print(f"{t['id']}  {t['status']}")


def cmd_decide(a: argparse.Namespace) -> None:
    t = _call(_client(a), "POST", f"/tasks/{a.task_id}/approval", params={"node": a.node},
              json={"decision": a.cmd, "reason": a.reason})
    print(f"{t['id']}  {t['status']}")


def main(argv: list[str] | None = None) -> None:
    if sys.platform == "win32":
        for s in (sys.stdout, sys.stderr):
            if s:  # a program without a console has none
                s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="fleet", description="Governed agent delegation across your machines.")
    p.add_argument("--config", help="path to fleet.toml (default: $FLEET_CONFIG or ~/.a2a-fleet/fleet.toml)")
    p.add_argument("--url", help="node URL for client commands (default: $FLEET_URL)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create a node config and an admin token")
    s.add_argument("--node-name", default=platform.node().lower() or "node")
    s.add_argument("--bind", default="127.0.0.1", help="IP to listen on (use your overlay IP)")
    s.add_argument("--workdir", default=".", help="directory tasks may run in")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("token", help="manage tokens")
    ts = s.add_subparsers(dest="token_cmd", required=True)
    n = ts.add_parser("new", help="add a token to the config")
    n.add_argument("--name", required=True)
    n.add_argument("--role", choices=["viewer", "operator", "admin"], default="operator")
    n.add_argument("--forwarder", action="store_true",
                   help="for a peer node: lets it pass on the original caller's name")
    n.set_defaults(fn=cmd_token)

    s = sub.add_parser("serve", help="run the node daemon")
    s.add_argument("--host")
    s.add_argument("--port", type=int)
    s.add_argument("--allow-any-interface", action="store_true")
    s.add_argument("--log-level", default="info")
    s.set_defaults(fn=cmd_serve)

    s = sub.add_parser("audit-verify", help="check the audit log hash chain")
    s.set_defaults(fn=cmd_audit_verify)

    s = sub.add_parser("nodes", help="list fleet nodes")
    s.set_defaults(fn=cmd_nodes)

    s = sub.add_parser("run", help="start a task ('-' reads the instruction from stdin)")
    s.add_argument("instruction")
    s.add_argument("--node")
    s.add_argument("--agent", default="claude")
    s.add_argument("--workdir")
    s.add_argument("--mem", action="append", default=[], help="mem://namespace/key (repeatable)")
    s.add_argument("--resume", help="session id to continue")
    s.add_argument("--callback", action="append", default=[])
    s.add_argument("--timeout", type=int)
    s.add_argument("--key", help="idempotency key")
    s.add_argument("--wait", action="store_true", help="wait and print the summary")
    s.set_defaults(fn=cmd_run)

    for name, fn, helptext in (("status", cmd_status, "show a task"), ("cancel", cmd_cancel, "cancel a task"),
                               ("approve", cmd_decide, "approve a pending task"),
                               ("reject", cmd_decide, "reject a pending task")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("task_id")
        s.add_argument("--node")
        if fn is cmd_decide:
            s.add_argument("--reason", default="")
        s.set_defaults(fn=fn)

    s = sub.add_parser("ask", help="talk to an agent on another machine ('-' reads the message from stdin)")
    s.add_argument("message")
    s.add_argument("--node")
    s.add_argument("--agent", default="claude")
    s.add_argument("--thread", help="continue an earlier thread")
    s.add_argument("--workdir")
    s.set_defaults(fn=cmd_ask)

    s = sub.add_parser("mcp-stdio", help="stdio MCP server that forwards to a node (for any harness)")
    s.set_defaults(fn=cmd_mcp_stdio)

    s = sub.add_parser("ls", help="list tasks")
    s.add_argument("--node")
    s.add_argument("--status", action="append")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_ls)

    s = sub.add_parser("log", help="print a task log")
    s.add_argument("task_id")
    s.add_argument("--node")
    s.add_argument("--stream", default="stdout", choices=["stdout", "stderr"])
    s.add_argument("-f", "--follow", action="store_true")
    s.set_defaults(fn=cmd_log)

    from . import setup, tray  # onboarding commands and the Windows icon live in their own modules

    setup.register(sub)
    tray.register(sub)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
