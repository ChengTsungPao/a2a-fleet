"""Built-in adapter kinds: claude, codex, antigravity, command, action."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

from ..models import Task
from . import AgentAdapter, AgentResult, Invocation, register, resolve_command, tail


def _json_lines(path: Path) -> Iterator[dict[str, Any]]:
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.startswith("{"):
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def _denied(agent: str, actions: list[str], flag: str, said: str) -> str:
    """Why a run that was refused a permission did not do the job. A headless agent has nobody to
    ask, so it stops (Antigravity in its default request-review mode) or works around it."""
    names = ", ".join(dict.fromkeys(actions)) or "an action"
    return ((said.strip() + "\n\n") if said.strip() else "") + (
        f"{agent} was not allowed to: {names}. Nobody can approve it while fleet runs it, so the task "
        f"did not finish. To let it act on its own, add to this node's fleet.toml:\n"
        f"  [agents.<name>]\n  extra_args = [{flag}]\nand restart the node (it then runs commands and edits "
        f"files without asking).")


class _CliAdapter(AgentAdapter):
    default_command = ""

    def _base(self) -> list[str]:
        command = self.cfg.command or self.default_command
        argv = resolve_command(command)
        if argv is None:
            raise FileNotFoundError(f"'{command}' not found on PATH; set agents.{self.name}.command "
                                    "to an absolute path")
        return argv

    def available(self) -> bool:
        return resolve_command(self.cfg.command or self.default_command) is not None


@register("claude")
class ClaudeAdapter(_CliAdapter):
    """Headless Claude Code. Permissions come from the node's own settings.json
    allow/deny lists (or `extra_args`), never from the caller."""

    default_command = "claude"

    def build(self, task: Task, prompt: str) -> Invocation:
        argv = [*self._base(), "-p", "--output-format", "stream-json", "--verbose", *self.cfg.extra_args]
        if task.packet.resume_session:
            argv += ["--resume", task.packet.resume_session]
        return Invocation(argv, stdin=prompt, env=self.cfg.env)

    def parse(self, stdout: Path, stderr: Path, exit_code: int) -> AgentResult:
        result, session = None, None
        for ev in _json_lines(stdout):
            session = ev.get("session_id") or session
            if ev.get("type") == "result":
                result = ev
        if result is None:
            return AgentResult(False, tail(stderr) or tail(stdout) or "agent produced no result", session)
        meta = {k: result[k] for k in ("total_cost_usd", "num_turns", "duration_ms") if k in result}
        ok = exit_code == 0 and not result.get("is_error")
        summary = str(result.get("result") or result.get("subtype") or "")
        denials = result.get("permission_denials") or []
        if denials:
            ok = False
            summary = _denied("Claude Code", [d.get("tool_name", "") for d in denials if isinstance(d, dict)],
                              '"--permission-mode", "bypassPermissions"', summary)
        return AgentResult(ok, summary, session, meta, cost_usd=result.get("total_cost_usd"))


@register("codex")
class CodexAdapter(_CliAdapter):
    """Headless Codex. The events parsed here carry no price, so `cost_usd` stays None."""

    default_command = "codex"

    def build(self, task: Task, prompt: str) -> Invocation:
        argv = [*self._base(), "exec"]
        if task.packet.resume_session:
            argv += ["resume", task.packet.resume_session]
        argv += ["--json", "--skip-git-repo-check", *self.cfg.extra_args, "-"]
        return Invocation(argv, stdin=prompt, env=self.cfg.env)

    def parse(self, stdout: Path, stderr: Path, exit_code: int) -> AgentResult:
        session, last, error = None, None, None
        for ev in _json_lines(stdout):
            if ev.get("type") == "thread.started":
                session = ev.get("thread_id")
            item = ev.get("item") or {}
            if ev.get("type") == "item.completed" and item.get("type") == "agent_message":
                last = item.get("text")
            if ev.get("type") in ("error", "turn.failed"):
                error = json.dumps(ev.get("error") or ev.get("message") or ev, ensure_ascii=False)
        if exit_code != 0 or last is None:
            return AgentResult(False, error or tail(stderr) or last or "agent produced no result", session)
        return AgentResult(True, last, session)


@register("antigravity")
class AntigravityAdapter(_CliAdapter):
    """Antigravity CLI (`agy`). Its print mode takes the prompt as an argument, so the
    NDJSON stream mode is used instead: the prompt still travels on stdin.
    Its result event has turns and duration but no price, so `cost_usd` stays None."""

    default_command = "agy"

    def build(self, task: Task, prompt: str) -> Invocation:
        argv = [*self._base(), "--input-format", "stream-json", "--output-format", "stream-json",
                *self.cfg.extra_args]
        if task.packet.resume_session:
            argv += ["--conversation", task.packet.resume_session]
        message = {"event": "user", "message": {"role": "user", "content": prompt}}
        return Invocation(argv, stdin=json.dumps(message, ensure_ascii=False) + "\n", env=self.cfg.env)

    def parse(self, stdout: Path, stderr: Path, exit_code: int) -> AgentResult:
        result, session = None, None
        for ev in _json_lines(stdout):
            session = ev.get("conversation_id") or (ev.get("step_update") or {}).get("conversation_id") or session
            if ev.get("event") == "result":
                result = ev.get("result") or {}
        if result is None:
            return AgentResult(False, tail(stderr) or tail(stdout) or "agent produced no result", session)
        session = result.get("conversation_id") or session
        ok = exit_code == 0 and result.get("status") == "SUCCESS"
        text = str(result.get("response") or result.get("error") or "").strip()
        meta = {k: result[k] for k in ("num_turns", "duration_seconds") if k in result}
        denied = result.get("denied_actions") or []
        if denied:  # seen live: status SUCCESS, an empty response, and nothing done
            ok = False
            text = _denied("Antigravity", [d.get("display_name") or d.get("action", "") for d in denied if isinstance(d, dict)],
                           '"--dangerously-skip-permissions"', text)
        return AgentResult(ok, text, session, meta)


@register("command")
class CommandAdapter(AgentAdapter):
    """Any CLI that reads its prompt from stdin (local LLM runners, custom scripts)."""

    def available(self) -> bool:  # reported in list_nodes and used by automatic placement
        return bool(self.cfg.argv) and resolve_command(self.cfg.argv[0]) is not None

    def build(self, task: Task, prompt: str) -> Invocation:
        if not self.cfg.argv:
            raise ValueError(f"agents.{self.name}.argv is empty")
        head = resolve_command(self.cfg.argv[0]) or [self.cfg.argv[0]]
        return Invocation([*head, *self.cfg.argv[1:]], stdin=prompt, env=self.cfg.env)


@register("action")
class ActionAdapter(AgentAdapter):
    """Whitelisted one-tap actions. The instruction selects an entry; it is never executed as text."""

    def build(self, task: Task, prompt: str) -> Invocation:
        name = task.packet.instruction.strip()
        argv = self.cfg.actions.get(name)
        if not argv:
            raise ValueError(f"unknown action '{name}'; available: {sorted(self.cfg.actions)}")
        head = resolve_command(argv[0]) or [argv[0]]
        return Invocation([*head, *argv[1:]], env=self.cfg.env)
