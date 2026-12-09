"""Keeping raw invite tokens out of the server log and out of Sentry (#172, #178).

Whoever holds a pending invite token can join the baby's log as a parent or consultant,
so the token must never be written anywhere but the invite link itself. It travels in
URLs in three shapes, and this module is the one place that knows them:

- our invite link: ``/?invite=<token>``;
- the same link URL-encoded inside Supabase's ``redirect_to``: ``…%3Finvite%3D<token>``;
- our own API: ``/api/invitations/<token>`` (preview) and ``…/<token>/accept``.

``mask_invite_tokens`` replaces the token in any text with ``***``; ``holds_invite_token``
tells whether a text carries one. The token itself stays in the URL: moving it would break
the invite links already sent.
"""

import logging
import re
from typing import Any

MASK = "***"

# The Supabase Auth paths whose request URL carries our invite token (#172).
TOKEN_PATHS = ("/auth/v1/invite", "/auth/v1/otp")

# A token is ``secrets.token_urlsafe`` output (letters, digits, ``-`` and ``_``), so the
# match stops at ``/``, ``&``, ``?``, a space or a quote; ``***`` itself never matches.
_TOKEN_IN_URL = re.compile(r"(invite=|invite%3D|/api/invitations/)([A-Za-z0-9_-]+)", re.I)

# Real tokens are 20-100 characters (the router refuses others). Only strings at least this
# long are hunted down elsewhere in a Sentry event, so a stray ``?invite=1`` can't turn
# every ``1`` in the event into ``***``.
_MIN_TOKEN_LENGTH = 20


def mask_invite_tokens(text: str) -> str:
    """``GET /api/invitations/abc…/accept`` -> ``GET /api/invitations/***/accept``, and
    ``/?invite=abc…`` -> ``/?invite=***``. Text without a token comes back unchanged."""
    return _TOKEN_IN_URL.sub(lambda m: m.group(1) + MASK, text)


def holds_invite_token(text: str) -> bool:
    """True for a URL (or log line) of a request that carries our invite token."""
    return any(p in text for p in TOKEN_PATHS) or _TOKEN_IN_URL.search(text) is not None


def _strings(value: Any) -> list[str]:
    """Every string inside nested dicts and lists (a Sentry event is plain JSON)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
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
        return {k: _replace_everywhere(v, tokens) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_replace_everywhere(v, tokens) for v in value]
    return value


def scrub_invite_tokens(event: dict[str, Any]) -> dict[str, Any]:
    """Mask every invite token in a Sentry event.

    An error during ``/api/invitations/<token>`` carries the token in the request URL and
    query, but also, bare, in the stack frames' local variables (``token``, the route's
    path parameters). So the tokens are first found where they sit in a URL, then that
    exact string is masked wherever else it appears."""
    tokens = {
        m.group(2)
        for s in _strings(event)
        for m in _TOKEN_IN_URL.finditer(s)
        if len(m.group(2)) >= _MIN_TOKEN_LENGTH
    }
    scrubbed: dict[str, Any] = _replace_everywhere(event, tokens)
    return scrubbed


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
