"""memory_ref resolution: the executing node pulls its own context.

A reference looks like `mem://<namespace>/<key>`. Providers are chosen by
namespace (with `*` as fallback) and registered by kind, so a new memory
backend is one function plus one config block.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

import httpx

from ..config import MemoryProviderConfig
from .errors import Refused

# namespace/key: letters and digits of any script (wiki pages have CJK titles), plus . _ - and / in the key
_REF_RE = re.compile(r"^mem://([\w.-]+)/([\w./-]+)$")

Provider = Callable[[MemoryProviderConfig, str, str], str]
PROVIDERS: dict[str, Provider] = {}


class MemoryRefError(Refused):
    """A memory_ref that cannot be served: malformed, no provider for it, or not found."""


MemoryError_ = MemoryRefError  # deprecated: the old name


def register_provider(kind: str) -> Callable[[Provider], Provider]:
    def deco(fn: Provider) -> Provider:
        PROVIDERS[kind] = fn
        return fn
    return deco


@register_provider("file")
def _file_provider(cfg: MemoryProviderConfig, namespace: str, key: str) -> str:
    if not cfg.root:
        raise MemoryRefError("file memory provider needs `root`")
    root = Path(cfg.root).resolve()
    base = (root / namespace / key).resolve()
    if not base.is_relative_to(root):
        raise MemoryRefError("memory key escapes the provider root")
    for candidate in (base, base.with_name(base.name + ".md"), base.with_name(base.name + ".txt")):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8", errors="replace")
    raise MemoryRefError(f"memory not found: {namespace}/{key}")


@register_provider("http")
def _http_provider(cfg: MemoryProviderConfig, namespace: str, key: str) -> str:
    if not cfg.url:
        raise MemoryRefError("http memory provider needs `url`")
    headers = {}
    if cfg.token_env and os.environ.get(cfg.token_env):
        headers["Authorization"] = f"Bearer {os.environ[cfg.token_env]}"
    r = httpx.get(cfg.url.format(namespace=namespace, key=key), headers=headers, timeout=20)
    r.raise_for_status()
    return r.text


@register_provider("memory-hub")
def _memory_hub_provider(cfg: MemoryProviderConfig, namespace: str, key: str) -> str:
    """A wiki page from personal-memory-hub: mem://<wiki name or id>/<page id>.

    Talks to the hub's knowledge service (default http://127.0.0.1:8424), the
    same API its own MCP server uses. `options` carries the hub identity:
    team_id, user_id, and optionally service_id.
    """
    base = (cfg.url or "http://127.0.0.1:8424").rstrip("/")
    opts = cfg.options
    headers = {"Authorization": f"Bearer {os.environ.get(cfg.token_env or '', '') or 'local'}",
               "x-tdai-service-id": opts.get("service_id", "default")}
    who = {"team_id": opts.get("team_id", "default"), "user_id": opts.get("user_id", "default")}

    def call(route: str, body: dict) -> dict:
        r = httpx.post(base + route, json={**who, **body}, headers=headers, timeout=20)
        payload = r.json() if r.content else {}
        if r.status_code >= 400 or payload.get("code") != 0:
            raise MemoryRefError(f"memory hub {route}: {payload.get('message') or r.status_code}")
        return payload.get("data") or {}

    wikis = call("/v3/wiki/list", {"limit": 100}).get("items", [])
    wiki = next((w for w in wikis if namespace in (w.get("wiki_id"), w.get("name"))), None) or next(
        (w for w in wikis if str(w.get("name", "")).lower() == namespace.lower()), None)
    if wiki is None:
        raise MemoryRefError(f"memory hub has no wiki '{namespace}' (available: {[w.get('name') for w in wikis]})")
    pages = call("/v3/wiki/page/read", {"wiki_id": wiki["wiki_id"], "refs": [key]}).get("items", [])
    if not pages or not pages[0].get("content"):
        raise MemoryRefError(f"memory not found: {namespace}/{key}")
    return pages[0]["content"]


class MemoryResolver:
    def __init__(self, providers: list[MemoryProviderConfig]):
        self.providers = [p for p in providers if p.enabled]

    def _locate(self, ref: str) -> tuple[MemoryProviderConfig, str, str]:
        """Check a reference's shape and find the provider that serves it."""
        m = _REF_RE.match(ref)
        if not m or ".." in ref:
            raise MemoryRefError(f"invalid memory_ref: {ref}")
        namespace, key = m.groups()
        cfg = next((p for p in self.providers if p.namespace == namespace), None) or next(
            (p for p in self.providers if p.namespace == "*"), None)
        if cfg is None:
            raise MemoryRefError(f"no memory provider for namespace '{namespace}'")
        if cfg.kind not in PROVIDERS:
            raise MemoryRefError(f"unknown memory provider kind '{cfg.kind}'")
        return cfg, namespace, key

    def validate(self, refs: list[str]) -> None:
        """Reject malformed or unservable references up front, without fetching anything."""
        for ref in refs:
            self._locate(ref)

    def resolve(self, ref: str) -> str:
        cfg, namespace, key = self._locate(ref)
        return PROVIDERS[cfg.kind](cfg, namespace, key)[: cfg.max_chars]

    def build_prompt(self, instruction: str, refs: list[str]) -> str:
        if not refs:
            return instruction
        parts = [f'<memory ref="{ref}">\n{self.resolve(ref)}\n</memory>' for ref in refs]
        return "Context retrieved from the memory hub:\n\n" + "\n\n".join(parts) + "\n\nTask:\n" + instruction
