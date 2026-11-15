"""Run pc-remote by itself, without a2a-fleet: one token, one computer.

    PC_REMOTE_TOKEN=... pc-remote serve --config remote.toml --host 10.147.0.2
"""
from __future__ import annotations

import argparse
import hmac
import logging
import os
import sys
import tomllib
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .api import Host, build_router
from .config import RemoteConfig

WEB_DIR = Path(__file__).parent / "web"
log = logging.getLogger("pc_remote")


def create_app(cfg: RemoteConfig, token: str) -> FastAPI:
    app = FastAPI(title="pc-remote")

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            kind, _, given = request.headers.get("authorization", "").partition(" ")
            if kind.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), token.encode()):
                return JSONResponse({"detail": "missing or invalid bearer token"}, status_code=401)
        return await call_next(request)

    @app.exception_handler(PermissionError)
    async def forbidden(_, exc: PermissionError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=403)

    host = Host(require=lambda permission: "owner",
                audit=lambda actor, action, detail: log.info("%s %s %s", actor, action, detail))
    app.include_router(build_router(cfg, host))

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/remote/")

    app.mount("/remote", StaticFiles(directory=WEB_DIR, html=True), name="remote")
    return app


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="pc-remote", description="Operate this computer from your phone.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--config", help="TOML file with the same keys as the [remote] table")
    s.add_argument("--host", default="127.0.0.1", help="IP to listen on (use your overlay IP)")
    s.add_argument("--port", type=int, default=8770)
    s.add_argument("--allow-any-interface", action="store_true")
    a = p.parse_args(argv)

    token = os.environ.get("PC_REMOTE_TOKEN")
    if not token or len(token) < 16:
        sys.exit("Set PC_REMOTE_TOKEN to a secret of at least 16 characters.")
    if a.host in ("0.0.0.0", "::") and not a.allow_any_interface:
        sys.exit("Refusing to listen on every interface. Bind to your overlay IP, or pass "
                 "--allow-any-interface if a firewall already restricts access.")
    cfg = RemoteConfig()
    if a.config:
        with open(a.config, "rb") as f:
            data = tomllib.load(f)
        cfg = RemoteConfig.model_validate(data.get("remote", data))
    import uvicorn

    logging.basicConfig(level=logging.INFO)
    uvicorn.run(create_app(cfg, token), host=a.host, port=a.port)


if __name__ == "__main__":
    main()
