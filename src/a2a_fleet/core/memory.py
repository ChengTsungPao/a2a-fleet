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

_REF_RE = re.compile(r"^mem://([A-Za-z0-9._-]+)/([A-Za-z0-9._/-]+)$")

Provider = Callable[[MemoryProviderConfig, str, str], str]
PROVIDERS: dict[str, Provider] = {}


class MemoryError_(Exception):
    pass


def register_provider(kind: str) -> Callable[[Provider], Provider]:
    def deco(fn: Provider) -> Provider:
        PROVIDERS[kind] = fn
        return fn
    return deco


@register_provider("file")
def _file_provider(cfg: MemoryProviderConfig, namespace: str, key: str) -> str:
    if not cfg.root:
        raise MemoryError_("file memory provider needs `root`")
    root = Path(cfg.root).resolve()
    base = (root / namespace / key).resolve()
    if not base.is_relative_to(root):
        raise MemoryError_("memory key escapes the provider root")
    for candidate in (base, base.with_name(base.name + ".md"), base.with_name(base.name + ".txt")):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8", errors="replace")
    raise MemoryError_(f"memory not found: {namespace}/{key}")


@register_provider("http")
def _http_provider(cfg: MemoryProviderConfig, namespace: str, key: str) -> str:
    if not cfg.url:
        raise MemoryError_("http memory provider needs `url`")
    headers = {}
    if cfg.token_env and os.environ.get(cfg.token_env):
        headers["Authorization"] = f"Bearer {os.environ[cfg.token_env]}"
    r = httpx.get(cfg.url.format(namespace=namespace, key=key), headers=headers, timeout=20)
    r.raise_for_status()
    return r.text


class MemoryResolver:
    def __init__(self, providers: list[MemoryProviderConfig]):
        self.providers = providers

    def _locate(self, ref: str) -> tuple[MemoryProviderConfig, str, str]:
        """Check a reference's shape and find the provider that serves it."""
        m = _REF_RE.match(ref)
        if not m or ".." in ref:
            raise MemoryError_(f"invalid memory_ref: {ref}")
        namespace, key = m.groups()
        cfg = next((p for p in self.providers if p.namespace == namespace), None) or next(
            (p for p in self.providers if p.namespace == "*"), None)
        if cfg is None:
            raise MemoryError_(f"no memory provider for namespace '{namespace}'")
        if cfg.kind not in PROVIDERS:
            raise MemoryError_(f"unknown memory provider kind '{cfg.kind}'")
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
