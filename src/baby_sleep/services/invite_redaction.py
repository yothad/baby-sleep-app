"""Keeping raw invite tokens out of the server log and out of Sentry (#172, #178).

Whoever holds a pending invite token can join the baby's log as a parent or consultant,
so the token must never be written anywhere but the invite link itself. It travels in
URLs in three shapes, and this module is the one place that knows them:

- our invite link: ``/?invite=<token>``;
- the same link URL-encoded inside Supabase's ``redirect_to``: ``…%3Finvite%3D<token>``
  (or encoded twice, ``invite%253D<token>``, if something re-encodes the link);
- our own API: ``/api/invitations/<token>`` (preview) and ``…/<token>/accept``.

The token may also arrive with some of its characters percent-escaped (``_`` as ``%5F``):
the browser decodes them, so the link still works, and the mask must cover them too.

``mask_invite_tokens`` replaces the token in any text with ``***``; ``holds_invite_token``
tells whether a text carries one; ``scrub_invite_tokens`` masks a whole Sentry event. The
token itself stays in the URL: moving it would break the invite links already sent.

Known limit (review of #193): a stray escaped ``%`` right after the ``=``
(``invite=%25<token>``) isn't masked. No link we or Supabase build has that shape.
"""

import logging
import re
from typing import Any
from urllib.parse import unquote

from baby_sleep.security import INVITE_TOKEN_LENGTH

MASK = "***"

# The Supabase Auth paths whose request URL carries our invite token (#172).
TOKEN_PATHS = ("/auth/v1/invite", "/auth/v1/otp")

# Local variable names that hold the raw token or the invite link while an invitation is
# created (``family.create_invitation``: ``raw``; ``routers/babies.py``: ``raw_token``,
# ``link``). Sentry's event scrubber replaces their values with ``[Filtered]``.
TOKEN_VARIABLE_NAMES = ("raw", "raw_token", "link")

# Token characters: ``secrets.token_urlsafe`` output.
_TOKEN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")

# Where a token starts: ``invite=``, ``invite%3D``, ``invite%253D`` (encoded once more per
# ``25``), or the invitation API path. The value is taken greedily as token characters and
# ``%XX`` escapes (``%255F`` when double-encoded); ``_token_part`` then trims it back to the
# escapes that stand for token characters, so a following ``%26`` (an encoded ``&``) and
# the rest of an encoded ``redirect_to`` are kept.
_TOKEN_IN_URL = re.compile(
    r"(invite(?:=|%(?:25)*3D)|/api/invitations/)"
    r"((?:[A-Za-z0-9_-]|%(?:25)*[0-9A-Fa-f]{2})+)",
    re.IGNORECASE,
)
_PIECE = re.compile(r"[A-Za-z0-9_-]|%(?:25)*[0-9A-Fa-f]{2}")


def _decode(text: str) -> str:
    """``text`` with its escapes undone, as many times as it was encoded
    (``abc%255Fdef`` -> ``abc_def``)."""
    while "%" in text and text != unquote(text):
        text = unquote(text)
    return text


def _token_part(value: str) -> str:
    """The leading part of a matched value that is the token: token characters, and
    escapes that decode to one. ``abc%5Fdef%26type`` -> ``abc%5Fdef``."""
    end = 0
    for piece in _PIECE.finditer(value):
        if _decode(piece.group()) not in _TOKEN_CHARS:
            break
        end = piece.end()
    return value[:end]


def _mask_match(m: re.Match[str]) -> str:
    token = _token_part(m.group(2))
    if not token:
        return m.group(0)
    return m.group(1) + MASK + m.group(2)[len(token) :]


def mask_invite_tokens(text: str) -> str:
    """``GET /api/invitations/abc…/accept`` -> ``GET /api/invitations/***/accept``, and
    ``/?invite=abc…`` -> ``/?invite=***``. Text without a token comes back unchanged."""
    return _TOKEN_IN_URL.sub(_mask_match, text)


def holds_invite_token(text: str) -> bool:
    """True for a URL (or log line) of a request that carries our invite token."""
    return any(p in text for p in TOKEN_PATHS) or mask_invite_tokens(text) != text


def _real_tokens(text: str) -> set[str]:
    """The decoded tokens in ``text`` that have the shape of a real one (43 token
    characters). A value like ``?invite=get_invitation_by_token`` doesn't, so a function of
    that name isn't masked throughout the event."""
    found = set()
    for m in _TOKEN_IN_URL.finditer(text):
        token = _decode(_token_part(m.group(2)))
        if len(token) == INVITE_TOKEN_LENGTH and set(token) <= _TOKEN_CHARS:
            found.add(token)
    return found


def _strings(value: Any) -> list[str]:
    """Every string inside nested dicts and lists, keys included (a Sentry event is JSON)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in [*_strings(k), *_strings(v)]]
    if isinstance(value, list | tuple):
        return [s for v in value for s in _strings(v)]
    return []


def _replace_everywhere(value: Any, tokens: set[str]) -> Any:
    """A copy of ``value`` with each token, and each token-shaped URL part, masked."""
    if isinstance(value, str):
        for token in tokens:
            value = value.replace(token, MASK)
        return mask_invite_tokens(value)
    if isinstance(value, dict):
        return {
            _replace_everywhere(k, tokens): _replace_everywhere(v, tokens) for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [_replace_everywhere(v, tokens) for v in value]
    return value


def scrub_invite_tokens(event: dict[str, Any]) -> dict[str, Any]:
    """Mask every invite token in a Sentry event.

    An error during ``/api/invitations/<token>`` carries the token in the request URL and
    query, but also, bare, in the stack frames' local variables (``token``, the route's
    path parameters). So the tokens are first found where they sit in a URL, then that
    exact string is masked wherever else it appears."""
    tokens = {t for s in _strings(event) for t in _real_tokens(s)}
    scrubbed: dict[str, Any] = _replace_everywhere(event, tokens)
    return scrubbed


# What's left of an event when scrubbing it failed: enough to see that, and where, an error
# happened, without the request, local variables, breadcrumbs or messages that may hold a
# token.
_SAFE_EVENT_KEYS = ("event_id", "timestamp", "level", "platform", "release", "environment")


_STRIPPED_MESSAGE = "Event stripped: masking invite tokens in it failed (#178)."


def _as_list(value: Any) -> list[Any]:
    """``value`` if it is a list, else an empty list (events can be malformed)."""
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> dict[str, Any]:
    """``value`` if it is a dict, else an empty dict (events can be malformed)."""
    return value if isinstance(value, dict) else {}


def _stripped_exception(exc: dict[str, Any]) -> dict[str, Any]:
    """An exception's type and code locations (file, function, line), nothing else."""
    frames = _as_list(_as_dict(exc.get("stacktrace")).get("frames"))
    return {
        "type": str(exc.get("type", "")),
        "value": "(hidden)",
        "stacktrace": {
            "frames": [
                {k: f[k] for k in ("filename", "function", "lineno") if k in f}
                for f in frames
                if isinstance(f, dict)
            ]
        },
    }


def stripped_event(event: Any) -> dict[str, Any]:
    """A minimal copy of ``event``, sent instead of dropping it when the scrub fails: the
    error types and the code locations, nothing else.

    It never raises: it runs only because something about the event was unexpected, so
    every shape is checked, and if anything still goes wrong a fixed minimal event (just
    the message) is returned."""
    try:
        event = _as_dict(event)
        out: dict[str, Any] = {
            k: event[k]
            for k in _SAFE_EVENT_KEYS
            if isinstance(event.get(k), str | int | float) and not isinstance(event[k], bool)
        }
        out["message"] = _STRIPPED_MESSAGE
        values = _as_list(_as_dict(event.get("exception")).get("values"))
        exceptions = [_stripped_exception(exc) for exc in values if isinstance(exc, dict)]
        if exceptions:
            out["exception"] = {"values": exceptions}
        return out
    except Exception:
        return {"level": "error", "message": _STRIPPED_MESSAGE}


class MaskInviteTokens(logging.Filter):
    """A log filter that masks invite tokens in the line and keeps it.

    uvicorn's access log keeps the request path in ``record.args`` (its formatter reads it
    from there), so the arguments are masked as well as the message."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask_invite_tokens(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                mask_invite_tokens(a) if isinstance(a, str) else a for a in record.args
            )
        return True


ACCESS_LOGGER = "uvicorn.access"


def mask_invite_tokens_in_access_log() -> None:
    """Install ``MaskInviteTokens`` on uvicorn's access log, once (#178).

    Called when the app is created, so it works with the plain production start command
    (``uvicorn baby_sleep.main:app``). uvicorn sets up its logging before it imports the
    app, and a later ``dictConfig`` doesn't remove filters, so the filter stays on. Each
    line is still written, only with ``***`` in place of the token."""
    access = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, MaskInviteTokens) for f in access.filters):
        access.addFilter(MaskInviteTokens())
