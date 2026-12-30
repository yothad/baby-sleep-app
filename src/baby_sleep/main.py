"""FastAPI app: JSON API under /api, installable phone app (PWA) at /.

Run locally:  uv run uvicorn baby_sleep.main:app --reload --host 0.0.0.0
"""

import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import sentry_sdk
from fastapi import FastAPI, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber
from sqlalchemy import text

from baby_sleep import __version__
from baby_sleep.config import Settings, get_settings
from baby_sleep.deps import DB, AccountConflict
from baby_sleep.routers import (
    babies,
    chat,
    comments,
    invitations,
    me,
    prompts,
    sleep,
    stats,
    unread_comments,
)
from baby_sleep.routers.invitations import InvitationRefused
from baby_sleep.routers.sleep import SleepConflict
from baby_sleep.schemas import RefusalOut
from baby_sleep.services.invite_redaction import (
    TOKEN_VARIABLE_NAMES,
    holds_invite_token,
    mask_invite_tokens_in_access_log,
    scrub_invite_tokens,
    stripped_event,
)
from baby_sleep.services.private_events import drop_private_text

STATIC_DIR = Path(__file__).parent / "static"
# App icons that have a marked twin in static/icons/staging/ (same file names).
ICON_FILES = ("icon-192.png", "icon-512.png", "icon-maskable-512.png")
STAGING_SUFFIX = " (staging)"
log = logging.getLogger("baby_sleep")

# Every API router, in the order they are added (tests read this list too).
API_ROUTERS = (
    me.router,
    babies.router,
    invitations.router,
    prompts.router,  # /sleep/prompt..., before /sleep/{sleep_id} so it is never read as an id
    sleep.router,
    stats.router,
    comments.router,
    unread_comments.router,  # /comments/unread, /comments/seen (#20)
    chat.router,
)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def drop_invite_breadcrumbs(crumb: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    """Sentry ``before_breadcrumb``: drop the breadcrumbs of the calls that email an
    invitation through Supabase (#172). Sentry's httpx integration records every request
    with its URL and query, and for these that holds our invite token (``redirect_to``):
    anyone with the token can join the family, so it must never reach Sentry. Our own log
    line about the result stays."""
    data = crumb.get("data") or {}
    where = " ".join(
        str(x) for x in (data.get("url"), data.get("http.query"), crumb.get("message"))
    )
    return None if holds_invite_token(where) else crumb


def scrub_invite_events(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any]:
    """Sentry ``before_send``: mask our invite tokens in an error event (#178). An error
    while answering ``/?invite=<token>`` or ``/api/invitations/<token>`` carries the token
    in the request URL and query, and in the stack frames' local variables.

    If masking itself fails, a stripped-down event (error types and code locations only)
    is sent instead: the error is still seen, and nothing that may hold a token goes out.

    It also drops the request body and frame variables of an event from a request that may
    carry a baby's details note (#455, ``services.private_events``); a failure there gets
    the same stripped-down event. Since #465 no event has a body or frame variables in the
    first place (``sentry_options``); this stays as a second layer."""
    try:
        return drop_private_text(scrub_invite_tokens(event))
    except Exception:
        return stripped_event(event)


def _event_scrubber() -> EventScrubber:
    """Sentry's own scrubber, with its default list plus the local variable names that
    hold an invite token while one is created (#178): their values become
    ``[Filtered]``. That token is in no URL yet, so ``scrub_invite_events`` can't find it."""
    return EventScrubber(denylist=[*DEFAULT_DENYLIST, *TOKEN_VARIABLE_NAMES])


def sentry_options(settings: Settings) -> dict[str, Any]:
    """The options ``sentry_sdk.init`` gets (a function, so a test can check them)."""
    return {
        "dsn": settings.sentry_dsn,
        "environment": settings.environment,
        "release": __version__,
        # No request body and no frame variables go to Sentry (#465). The error's message
        # still does, and a validation or database error's message can quote the values
        # involved (#540). ``send_default_pii`` keeps cookies, the sign-in header, the user
        # and their IP out of the event's request data only; the frame variables (``scope``,
        # ``request``) carried the headers too, sign-in token included, until
        # ``include_local_variables=False`` below. The next two options keep out the body
        # and the variables.
        # Warning: moving to sentry-sdk's ``data_collection`` makes Sentry ignore our
        # ``event_scrubber``, and its defaults send bodies (set ``http_bodies: []`` and
        # ``stack_frame_variables: False``, at least).
        "send_default_pii": False,
        # No request body in any event: notes, comments, chat questions, emails, names.
        "max_request_body_size": "never",
        # No stack frame's local variables in any event: they hold the body too (FastAPI's
        # ``body_bytes`` / ``json_body``, the route's ``body``) and the rows it reads. The
        # error type, message, code locations (file, function, line) and URL stay.
        "include_local_variables": False,
        "traces_sample_rate": 0.0,  # errors only
        "before_breadcrumb": drop_invite_breadcrumbs,
        "before_send": scrub_invite_events,
        "event_scrubber": _event_scrubber(),
    }


def _init_sentry(settings: Settings) -> None:
    if not settings.sentry_dsn:
        return
    sentry_sdk.init(**sentry_options(settings))
    log.info("Sentry error reporting enabled")


class AsciiJSONResponse(JSONResponse):
    """JSON with every non-ASCII character written as a ``\\uXXXX`` escape.

    Still the same JSON for the client (``res.json()`` reads it back unchanged), but encoding
    can't fail: a lone surrogate such as ``\\ud800`` has no UTF-8 form, so the normal
    ``JSONResponse`` raised a ``UnicodeEncodeError`` (a 500) when one reached a message (#145).
    """

    def render(self, content: Any) -> bytes:
        return json.dumps(content, ensure_ascii=True, separators=(",", ":")).encode("ascii")


async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 for a request that fails validation: FastAPI's usual ``{"detail": [...]}`` without
    each error's ``input`` (#145).

    FastAPI's own handler copies back what the client sent as ``input``. Nobody reads it (the
    app uses ``loc``, ``msg`` and ``ctx``), it can be a whole request body, and a lone surrogate
    in it made the response impossible to encode, turning the 422 into a 500.
    """
    errors = [{k: v for k, v in e.items() if k != "input"} for e in exc.errors()]
    return AsciiJSONResponse(
        {"detail": jsonable_encoder(errors)},
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )


async def refused_with_code(
    request: Request, exc: SleepConflict | AccountConflict | InvitationRefused
) -> JSONResponse:
    """A refused sleep change or sign-in (409), or invitation (403, 409 or 410 accept; 409,
    422 or 429 invite): ``{"detail": <English text>, "code": <code>}``, plus
    ``retry_after_minutes`` on the invite rate limit.

    FastAPI's own handler would send only ``detail``. The ``code`` lets the app show its own
    translated words (the Add / Edit sheet, #112; the log-in screen, #289; the invitation
    screen, #478 / #555; the invite form and "Add a family", #360) instead of the English text. A
    refusal with no code yet answers exactly as before, ``{"detail": ...}``.
    """
    minutes = exc.retry_after_minutes if isinstance(exc, InvitationRefused) else None
    body = RefusalOut(detail=str(exc.detail), code=exc.code, retry_after_minutes=minutes)
    return JSONResponse(
        body.model_dump(exclude_none=True), status_code=exc.status_code, headers=exc.headers
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    _init_sentry(settings)
    mask_invite_tokens_in_access_log()  # here, so plain `uvicorn baby_sleep.main:app` gets it

    app = FastAPI(
        title="Baby Sleep Log",
        version=__version__,
        # The interactive API docs are handy locally but not needed on the internet.
        docs_url=None if settings.is_prod else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_prod else "/openapi.json",
    )

    app.exception_handler(RequestValidationError)(validation_error)
    app.exception_handler(SleepConflict)(refused_with_code)
    app.exception_handler(AccountConflict)(refused_with_code)
    app.exception_handler(InvitationRefused)(refused_with_code)

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if settings.is_prod:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    for r in API_ROUTERS:
        app.include_router(r)

    # HEAD as well as GET (#414): uptime monitors often send HEAD, which would otherwise
    # fall through to the static files and get 404. HEAD runs the same database check
    # and gets the same status; the server leaves out the body. Two decorators rather than
    # one api_route(methods=[...]): that would give both the same OpenAPI operation id.
    # HEAD is left out of the API docs; it is the same endpoint.
    @app.get("/api/health", tags=["meta"], response_model=None)
    @app.head("/api/health", include_in_schema=False, response_model=None)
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

    staging = settings.app_variant == "staging"

    @app.get("/manifest.webmanifest", include_in_schema=False, response_model=None)
    def manifest() -> FileResponse | JSONResponse:
        """The PWA manifest; on staging the installed app gets a "(staging)" name."""
        path = STATIC_DIR / "manifest.webmanifest"
        if not staging:
            return FileResponse(path, media_type="application/manifest+json")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["name"] = data["name"] + STAGING_SUFFIX
        data["short_name"] = data["short_name"] + STAGING_SUFFIX
        return JSONResponse(data, media_type="application/manifest+json")

    def _icon_route(filename: str) -> Callable[[], FileResponse]:
        """Serve /icons/<filename>: the marked staging twin on staging, the normal one elsewhere."""
        folder = STATIC_DIR / "icons" / ("staging" if staging else "")

        def icon() -> FileResponse:
            return FileResponse(folder / filename, media_type="image/png")

        return icon

    # Registered before the static mount, so these win over the plain files on staging.
    for filename in ICON_FILES:
        app.get(f"/icons/{filename}", include_in_schema=False)(_icon_route(filename))

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()
