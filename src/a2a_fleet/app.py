"""Assemble the ASGI app: auth -> REST + MCP + web UI over one FleetService."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings

from . import __version__
from .api import build_router
from .auth import Authenticator, AuthMiddleware
from .config import Config
from .fleet import Fleet
from .mcp_server import build_mcp
from .policy import PolicyError
from .service import Conflict, FleetService, NotFound
from .transports import PeerError

WEB_DIR = Path(__file__).parent / "web"


def create_app(cfg: Config) -> FastAPI:
    service = FleetService(cfg)
    fleet = Fleet(cfg, service)
    mcp = build_mcp(fleet)
    # Requests are authenticated by bearer token and the server binds to an
    # overlay IP, so the SDK's localhost-only Host check is turned off.
    mcp_app = mcp.streamable_http_app(
        stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        service.start()
        async with mcp.session_manager.run():
            yield
        await fleet.aclose()
        service.stop()

    app = FastAPI(title="a2a-fleet", version=__version__, lifespan=lifespan)
    app.state.service, app.state.fleet = service, fleet

    def _err(status: int):
        async def handler(_, exc: Exception) -> JSONResponse:
            return JSONResponse({"detail": str(exc)}, status_code=getattr(exc, "status", status))
        return handler

    app.add_exception_handler(NotFound, _err(404))
    app.add_exception_handler(Conflict, _err(409))
    app.add_exception_handler(PermissionError, _err(403))
    app.add_exception_handler(PolicyError, _err(422))
    app.add_exception_handler(ValueError, _err(422))
    app.add_exception_handler(PeerError, _err(502))

    app.include_router(build_router(fleet))

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "node": cfg.node_name}

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    app.mount("/", mcp_app)  # serves /mcp
    app.add_middleware(AuthMiddleware, authenticator=Authenticator(cfg.auth))
    return app
