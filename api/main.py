"""FastAPI application entrypoint.

Exposes a ``/health`` endpoint that verifies database connectivity and, in
production, serves the built frontend bundle. Feature routers are mounted in
later phases.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from shared.version import APP_VERSION
from fastapi.responses import JSONResponse
from sqlalchemy import text

from shared import request_cache
from shared.config import settings
from shared.db import engine

logging.basicConfig(level=settings.log_level)
logger = logging.getLogger("api")


async def _seed_admin_from_env() -> None:
    """Create a first admin from ADMIN_USERNAME/ADMIN_PASSWORD when no users exist."""
    if not (settings.admin_username and settings.admin_password):
        return
    from sqlalchemy import func, select

    from shared.db import SessionLocal
    from shared.models import AppUser
    from shared.security import hash_password

    async with SessionLocal() as session:
        count = await session.scalar(select(func.count()).select_from(AppUser))
        if count:
            return
        session.add(
            AppUser(
                username=settings.admin_username,
                password_hash=hash_password(settings.admin_password),
                role="admin",
            )
        )
        await session.commit()
        logger.info("Seeded initial admin user '%s'.", settings.admin_username)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Run database migrations to head before serving traffic."""
    if os.getenv("RUN_MIGRATIONS_ON_STARTUP", "true").lower() != "false":
        try:
            from shared.migrate import upgrade_to_head

            upgrade_to_head()
        except Exception as exc:  # pragma: no cover - startup diagnostics
            logger.error("Migration on startup failed: %s", exc)
    try:
        await _seed_admin_from_env()
    except Exception as exc:  # pragma: no cover - startup diagnostics
        logger.error("Admin seeding failed: %s", exc)
    yield


# Same definition as Settings.is_production, so APP_ENV=prod also switches the docs off.
_PRODUCTION = settings.is_production

app = FastAPI(
    title="Microsoft Copilot Insights",
    version=APP_VERSION,
    description=(
        "Collects Microsoft Copilot conversation history from Microsoft Graph "
        "and serves a Cowork insights dashboard."
    ),
    lifespan=lifespan,
    # Interactive API docs are for development; production doesn't advertise the API.
    docs_url=None if _PRODUCTION else "/docs",
    redoc_url=None if _PRODUCTION else "/redoc",
    openapi_url=None if _PRODUCTION else "/openapi.json",
)

# The SPA loads only its own scripts. Styles allow inline because branding
# injects a <style> element and charts set style attributes; images allow
# data:/blob: for logo previews.
_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)
_DOC_PATHS = ("/docs", "/redoc", "/openapi.json")


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    headers = response.headers
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("X-Frame-Options", "DENY")
    headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    # Swagger UI (development only) loads from a CDN, so it keeps its own policy.
    if not request.url.path.startswith(_DOC_PATHS):
        headers.setdefault("Content-Security-Policy", _CSP)
    forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if (forwarded or request.url.scheme) == "https":
        headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.middleware("http")
async def request_scope(request, call_next):
    """One request, one organisation baseline.

    The only place that knows where a request begins and ends, which is why the
    cache is opened here rather than inside the metrics layer that uses it. The
    scope closes as the response goes out, so nothing computed for one reader is
    ever served to the next one (:mod:`shared.request_cache`).
    """
    with request_cache.scope():
        return await call_next(request)


@app.get("/health", tags=["system"])
async def health() -> JSONResponse:
    """Liveness/readiness probe: returns 200 only when the database is reachable.

    No authentication, so the body says only whether it is up. The reason for a
    failure (a database error can name the host and user) goes to the log.
    """
    db_ok = False
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception as exc:
        logger.warning("Health check failed: database unavailable: %s", exc)

    return JSONResponse(
        status_code=200 if db_ok else 503,
        content={"status": "ok" if db_ok else "degraded", "database": db_ok},
    )


def _register_routers() -> None:
    """Mount feature routers (kept in a function so imports stay lazy-free)."""
    from api.routers import admin, auth, branding, costs, metrics
    from api.routers import outcomes

    app.include_router(outcomes.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(costs.router)
    app.include_router(metrics.exec_router)
    app.include_router(metrics.router)
    app.include_router(metrics.common_router)
    app.include_router(metrics.me_router)
    # Branding must be registered here, before _mount_frontend() below.
    # After it, the SPA catch-all would swallow these paths and return
    # index.html with a 200 — which looks like success everywhere except
    # the browser.
    app.include_router(branding.public_router)
    app.include_router(branding.admin_router)


_register_routers()


def _mount_frontend() -> None:
    """Serve the built SPA bundle when it exists (production single-container).

    Static assets are served directly; any other GET path falls back to
    ``index.html`` so the client-side router handles deep links (e.g. /settings).
    API routes registered above always take precedence.
    """
    dist = settings.frontend_dist
    index_path = os.path.join(dist, "index.html")
    if not os.path.isfile(index_path):
        logger.info("Frontend bundle not found at %s (dev mode)", dist)
        return

    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    # Cache policy, and why it is split.
    #
    # Vite gives every asset a content hash in its filename, so an asset URL
    # never changes meaning: it can be cached forever. index.html is the
    # opposite — its URL never changes but its contents do, because it names
    # the current hashed bundle.
    #
    # Serving index.html with no cache directive at all (which is what this
    # did) lets the browser apply its own heuristic and hold on to it. The
    # result is an upgraded deployment where the server has the new bundle,
    # says so correctly, and the browser keeps asking for the old one it still
    # remembers — indistinguishable, from the outside, from a deploy that
    # silently failed.
    ASSET_CACHE = "public, max-age=31536000, immutable"
    HTML_CACHE = "no-cache"  # revalidate every time; the file is ~0.5 KB

    class ImmutableAssets(StaticFiles):
        async def get_response(self, path: str, scope):
            response = await super().get_response(path, scope)
            if response.status_code == 200:
                response.headers["Cache-Control"] = ASSET_CACHE
            return response

    assets_dir = os.path.join(dist, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", ImmutableAssets(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str) -> FileResponse:
        candidate = os.path.join(dist, full_path)
        if full_path and os.path.isfile(candidate):
            # Files served from the bundle root (favicon, logos, the suite
            # thumbnails) keep their names across releases, so they have to
            # revalidate too or a refreshed logo never arrives.
            return FileResponse(candidate, headers={"Cache-Control": HTML_CACHE})
        return FileResponse(index_path, headers={"Cache-Control": HTML_CACHE})

    logger.info("Serving frontend bundle from %s", dist)


_mount_frontend()
