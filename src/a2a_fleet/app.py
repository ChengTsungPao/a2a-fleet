"""Assemble the ASGI app: auth -> REST + MCP + web UIs over one FleetService."""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings

from . import __version__, bots, plugins, pool
from .auth import Authenticator, AuthMiddleware, caller
from .config import Config
from .conversations import ConversationManager
from .core.errors import FleetError
from .core.service import FleetService
from .entry.api import build_public_router, build_router
from .entry.mcp_server import build_mcp
from .net.fleet import Fleet
from .net.link import LinkClient
from .net.pairing import PairingManager

WEB_DIR = Path(__file__).parent / "web"
log = logging.getLogger("a2a_fleet.app")


def asset_version() -> str:
    """A short hash of the UI's files. The page loads its script and stylesheet from
    /static/<version>/, so an upgrade changes their address and no browser can keep running
    the old ones (a cache filled before the files carried Cache-Control would otherwise win)."""
    digest = hashlib.sha256()
    for f in sorted(p for p in WEB_DIR.rglob("*") if p.is_file()):
        digest.update(f.relative_to(WEB_DIR).as_posix().encode() + b"\0" + f.read_bytes())
    return digest.hexdigest()[:12]


class RevalidatedStatic(StaticFiles):
    """The UI's files, asked for again on every load (an unchanged file costs a 304).

    Without a Cache-Control header a browser picks its own freshness from Last-Modified
    and keeps the old scripts after an upgrade: a phone showed the new page with the old
    app.js and style.css."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


class FleetApp(AuthMiddleware):
    """The served ASGI app: the auth layer wrapping the FastAPI app.

    `inner` is the app below authentication. Only the reverse link uses it,
    after setting the caller identity itself.
    """

    inner: FastAPI
    service: FleetService
    fleet: Fleet
    conversations: ConversationManager
    pairing: PairingManager
    links: list[LinkClient]


def _mount_remote(app: FastAPI, cfg: Config, service: FleetService) -> None:
    """Serve pc_remote (its API and its page) from this node.

    pc_remote is a separate package. This is the only place the fleet touches it:
    the `[remote]` table is validated here, fleet identity and audit are adapted
    to its `Host`, and a node without the package simply has no remote control.
    """
    try:
        import pc_remote
    except ImportError:
        log.info("pc_remote is not installed: this node runs without remote control")
        return
    try:
        settings = pc_remote.RemoteConfig.model_validate(cfg.remote)
    except ValueError as e:
        raise ValueError(f"the [remote] table of the config is not valid: {e}") from e
    if not settings.enabled:
        return

    def require(permission: str) -> str:
        p = caller()
        p.require("read" if permission == "view" else "control")
        return p.name

    host = pc_remote.Host(require=require,
                          audit=lambda actor, action, detail: service.store.audit(actor, action, None, **detail),
                          token_key="fleet.token",  # the Fleet UI's key: signed in there is signed in here
                          home={"label": "Fleet", "href": "/"})
    app.include_router(pc_remote.build_router(settings, host))
    pc_remote.mount_page(app, host)
    service.remote_features = list(settings.features)


async def _run(hooks: list[plugins.Hook]) -> None:
    for hook in hooks:
        result = hook()
        if inspect.isawaitable(result):
            await result


def create_app(cfg: Config, link_http: httpx.AsyncClient | None = None) -> FleetApp:
    plugin_modules = plugins.load(cfg)  # first: the parts built below look up the kinds these register
    service = FleetService(cfg)
    fleet = Fleet(cfg, service)
    conversations = ConversationManager(fleet)
    authenticator = Authenticator(cfg.auth)
    pairing = PairingManager(cfg, fleet, authenticator)
    mcp = build_mcp(fleet, conversations)
    # Requests are authenticated by bearer token and the server binds to an
    # overlay IP, so the SDK's localhost-only Host check is turned off.
    mcp_app = mcp.streamable_http_app(
        stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    links: list[LinkClient] = []
    startup: list[plugins.Hook] = []  # filled by optional features and plugins, below
    shutdown: list[plugins.Hook] = []

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        service.start()
        conversations.resume_all()
        await _run(startup)
        link_tasks = [asyncio.create_task(link.run()) for link in links]
        async with mcp.session_manager.run():
            yield
        await _run(shutdown[::-1])
        for t in link_tasks:
            t.cancel()
        for link in links:
            await link.aclose()
        await conversations.aclose()
        await fleet.aclose()
        service.stop()

    app = FastAPI(title="a2a-fleet", version=__version__, lifespan=lifespan)

    # Errors meant for the caller carry their status (core/errors.py); anything else is a 500.
    @app.exception_handler(FleetError)
    async def fleet_error(_, exc: FleetError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.exception_handler(PermissionError)
    async def forbidden(_, exc: PermissionError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=403)

    app.include_router(build_router(fleet, conversations, pairing))
    app.include_router(build_public_router(pairing))
    _mount_remote(app, cfg, service)

    # Optional features and the user's plugins attach the same way: setup(ctx).
    ctx = plugins.PluginContext(cfg=cfg, service=service, fleet=fleet, conversations=conversations,
                                add_router=app.include_router,
                                on_startup=startup.append, on_shutdown=shutdown.append)
    bots.setup(ctx)
    pool.setup(ctx)
    for name, module in plugin_modules.items():
        if hasattr(module, "setup"):  # without one, importing it (registering kinds) is all it does
            module.setup(replace(ctx, settings=cfg.plugin_settings.get(name, {})))

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "node": cfg.node_name}

    assets = f"/static/{asset_version()}"
    page = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    page = page.replace('href="/static/style.css"', f'href="{assets}/style.css"').replace(
        'src="/static/app.js"', f'src="{assets}/app.js"')

    @app.get("/", include_in_schema=False)
    async def index() -> HTMLResponse:
        return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

    # Home-screen and web-app wrappers (e.g. Hermit, iOS) look for a PNG at these fixed
    # addresses rather than reading the page; they cannot use the SVG icon.
    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        return FileResponse(WEB_DIR / "icon-192.png", media_type="image/png")

    @app.get("/apple-touch-icon.png", include_in_schema=False)
    @app.get("/apple-touch-icon-precomposed.png", include_in_schema=False)
    async def touch_icon() -> FileResponse:
        return FileResponse(WEB_DIR / "apple-touch-icon.png", media_type="image/png")

    # the versioned address first: the plain /static mount would otherwise claim it
    app.mount(assets, RevalidatedStatic(directory=WEB_DIR), name="assets")
    app.mount("/static", RevalidatedStatic(directory=WEB_DIR), name="static")  # icons, manifest, old pages
    app.mount("/", mcp_app)  # serves /mcp

    outer = FleetApp(app, authenticator)
    outer.inner, outer.service, outer.fleet, outer.conversations = app, service, fleet, conversations
    outer.pairing = pairing
    links.extend(LinkClient(up, app, link_http) for up in cfg.uplinks)
    outer.links = links
    return outer
