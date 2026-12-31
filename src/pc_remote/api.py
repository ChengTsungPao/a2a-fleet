"""HTTP API for pc-remote. The same routes serve the web page today and a
native app later."""
from __future__ import annotations

import platform
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import system
from .config import FEATURES, POWER_ACTIONS, RemoteConfig


@dataclass
class Host:
    """What the embedding application provides.

    require(permission): "view" or "control". Returns the caller's name or
        raises PermissionError.
    audit(actor, action, detail): record a state-changing operation.
    token_key: the localStorage key the web page keeps its token under. A host
        with a page of its own on the same origin names that page's key, so one
        sign-in serves both.
    home: a link back to the host's own page, as {"label": ..., "href": ...}.

    The page learns the last two from `host.json` before anyone signs in (see
    `mount_page`) and who is calling from `/info`, so it never has to call the
    host's API.
    """

    require: Callable[[str], str]
    audit: Callable[[str, str, dict[str, Any]], None] = lambda actor, action, detail: None
    token_key: str = "pc_remote.token"
    home: dict[str, str] | None = None


WEB_DIR = Path(__file__).parent / "web"


class _RevalidatedStatic(StaticFiles):
    """Asked for again on every load (an unchanged file is a 304), so an upgrade reaches a
    phone that would otherwise keep running the old script."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def mount_page(app: FastAPI, host: Host, path: str = "/remote") -> None:
    """Serve the web page, and `host.json` beside it.

    The page must know which localStorage key holds the token before it can make
    an authenticated call, so these two host settings are served without one.
    They are names and a link, never data about the computer.
    """
    @app.get(f"{path}/host.json", include_in_schema=False)
    async def page_host() -> dict[str, Any]:
        return {"token_key": host.token_key, "home": host.home}

    app.mount(path, _RevalidatedStatic(directory=WEB_DIR, html=True), name="remote")


class ClipboardBody(BaseModel):
    text: str = Field(..., max_length=1_000_000)


class ConfirmBody(BaseModel):
    confirm: bool = False


_SAFE_NAME = re.compile(r"[^\w.\- ()\[\]]+", re.UNICODE)


def build_router(cfg: RemoteConfig, host: Host, prefix: str = "/api/v1/remote") -> APIRouter:
    r = APIRouter(prefix=prefix)

    def gate(feature: str, permission: str) -> str:
        if not cfg.has(feature):
            raise HTTPException(404, f"'{feature}' is not enabled on this computer")
        return host.require(permission)

    def os_call(fn: Callable[..., Any], *args: Any) -> Any:
        """Run an operating-system operation; one with no implementation here is a 501,
        one whose OS tool failed or timed out is a 503."""
        try:
            return fn(*args)
        except system.Unsupported as e:
            raise HTTPException(501, str(e)) from e
        except RuntimeError as e:
            raise HTTPException(503, str(e)) from e

    def may(permission: str) -> bool:
        try:
            host.require(permission)
        except PermissionError:
            return False
        return True

    @r.get("/info")
    def info() -> dict[str, Any]:
        name = host.require("view")
        return {"hostname": platform.node(), "platform": platform.system(),
                "caller": {"name": name, "role": "control" if may("control") else "view"},
                "token_key": host.token_key, "home": host.home,
                "features": [f for f in FEATURES if cfg.has(f)],
                "actions": sorted(cfg.actions) if cfg.has("actions") else [],
                "power": [p for p in POWER_ACTIONS if p in cfg.power] if cfg.has("power") else [],
                "media": sorted(system.MEDIA_KEYS) if cfg.has("media") else [],
                "can_upload": cfg.has("files") and bool(cfg.inbox_dir)}

    @r.get("/status")
    def status() -> dict[str, Any]:
        gate("status", "view")
        return system.status()

    @r.post("/actions/{name}")
    def run_action(name: str) -> dict[str, Any]:
        actor = gate("actions", "control")
        argv = cfg.actions.get(name)
        if not argv:
            raise HTTPException(404, f"unknown action '{name}'")
        result = system.run_action(argv, cfg.action_timeout_s)
        host.audit(actor, "remote.action", {"name": name, "exit_code": result["exit_code"]})
        return result

    @r.get("/clipboard")
    def clipboard_get() -> dict[str, str]:
        actor = gate("clipboard", "control")  # reading can expose secrets, so it is not a "view"
        text = os_call(system.clipboard_get)
        host.audit(actor, "remote.clipboard.read", {"chars": len(text)})
        return {"text": text}

    @r.put("/clipboard")
    def clipboard_set(body: ClipboardBody) -> dict[str, int]:
        actor = gate("clipboard", "control")
        os_call(system.clipboard_set, body.text)
        host.audit(actor, "remote.clipboard.write", {"chars": len(body.text)})
        return {"chars": len(body.text)}

    @r.get("/screenshot")
    def screenshot(scale: float = 0.5) -> Response:
        actor = gate("screenshot", "control")
        data = os_call(system.screenshot_jpeg, scale)
        host.audit(actor, "remote.screenshot", {"bytes": len(data)})
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @r.post("/media/{key}")
    def media(key: str) -> dict[str, str]:
        gate("media", "control")
        if key not in system.MEDIA_KEYS:
            raise HTTPException(404, f"unknown media key '{key}'")
        os_call(system.media_key, key)
        return {"sent": key}

    @r.post("/power/{action}")
    def power(action: str, body: ConfirmBody) -> dict[str, str]:
        actor = gate("power", "control")
        if action not in cfg.power or action not in POWER_ACTIONS:
            raise HTTPException(404, f"power action '{action}' is not enabled")
        if not body.confirm:
            raise HTTPException(400, "send {\"confirm\": true} to proceed")
        host.audit(actor, "remote.power", {"action": action})
        system.power(action)
        return {"started": action}

    @r.get("/files")
    def files(path: str | None = None) -> dict[str, Any]:
        gate("files", "view")
        if not path:
            return {"path": None, "parent": None, "entries": [
                {"name": root, "path": str(Path(root).resolve()), "is_dir": True, "size": 0, "modified": 0}
                for root in cfg.file_roots if Path(root).is_dir()]}
        p = system.resolve_under(path, cfg.file_roots)
        if not p.is_dir():
            raise HTTPException(404, "not a folder")
        roots = {Path(x).resolve() for x in cfg.file_roots}
        return {"path": str(p), "parent": None if p in roots else str(p.parent),
                "entries": system.list_dir(p)}

    @r.get("/files/download")
    def download(path: str) -> FileResponse:
        actor = gate("files", "control")
        p = system.resolve_under(path, cfg.file_roots)
        if not p.is_file():
            raise HTTPException(404, "not a file")
        host.audit(actor, "remote.file.download", {"path": str(p), "bytes": p.stat().st_size})
        return FileResponse(p, filename=p.name)

    @r.put("/files/upload")
    async def upload(request: Request, name: str) -> dict[str, Any]:
        """Raw body upload (no multipart): PUT the bytes, pass the file name in the query."""
        actor = gate("files", "control")
        if not cfg.inbox_dir:
            raise HTTPException(404, "no inbox folder is configured")
        clean = _SAFE_NAME.sub("_", Path(name).name).strip(". ") or "upload"
        inbox = Path(cfg.inbox_dir)
        inbox.mkdir(parents=True, exist_ok=True)
        target, n = inbox / clean, 1
        while target.exists():  # never overwrite
            target = inbox / f"{Path(clean).stem} ({n}){Path(clean).suffix}"
            n += 1
        limit, size = cfg.max_upload_mb * 2**20, 0
        try:
            with open(target, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f"file is larger than {cfg.max_upload_mb} MB")
                    f.write(chunk)
        except BaseException:  # too large, or the connection was lost: keep no partial file
            target.unlink(missing_ok=True)
            raise
        host.audit(actor, "remote.file.upload", {"path": str(target), "bytes": size})
        return {"name": target.name, "path": str(target), "bytes": size}

    return r
