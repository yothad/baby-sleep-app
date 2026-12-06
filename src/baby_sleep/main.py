"""FastAPI app: JSON API under /api, installable phone app (PWA) at /.

Run locally:  uv run uvicorn baby_sleep.main:app --reload --host 0.0.0.0
"""

import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from baby_sleep import __version__
from baby_sleep.config import Settings, get_settings
from baby_sleep.deps import DB
from baby_sleep.routers import babies, chat, comments, invitations, me, sleep, stats

STATIC_DIR = Path(__file__).parent / "static"
log = logging.getLogger("baby_sleep")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def _init_sentry(settings: Settings) -> None:
    if not settings.sentry_dsn:
        return
    import sentry_sdk  # imported lazily: only needed when a DSN is configured

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.environment,
        release=__version__,
        send_default_pii=False,  # don't ship emails / IPs / request bodies to Sentry
        traces_sample_rate=0.0,  # errors only
    )
    log.info("Sentry error reporting enabled")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    _init_sentry(settings)

    app = FastAPI(
        title="Baby Sleep Log",
        version=__version__,
        # The interactive API docs are handy locally but not needed on the internet.
        docs_url=None if settings.is_prod else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_prod else "/openapi.json",
    )

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if settings.is_prod:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    for r in (
        me.router,
        babies.router,
        invitations.router,
        sleep.router,
        stats.router,
        comments.router,
        chat.router,
    ):
        app.include_router(r)

    @app.get("/api/health", tags=["meta"], response_model=None)
    def health(db: DB) -> dict[str, str] | JSONResponse:
        """For uptime monitors and Render's health check. Also checks the database,
        which keeps the Supabase project from being paused for inactivity."""
        try:
            db.execute(text("SELECT 1"))
        except Exception:
            log.exception("Health check: database unreachable")
            return JSONResponse(
                {"status": "error", "database": "unreachable"},
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return {"status": "ok", "database": "ok", "version": __version__}

    # The service worker must be served from the root so it can control the whole app.
    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json"
        )

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()
