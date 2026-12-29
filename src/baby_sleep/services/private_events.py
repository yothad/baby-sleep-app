"""Keeping the baby details note out of Sentry (#455).

The note ("Anything else we should know?") is a parent's free text about their child.
Sentry sends a JSON request body with an error event even with ``send_default_pii=False``,
and the stack frames' local variables hold the body too (FastAPI keeps ``body_bytes`` and
``json_body`` while it reads a request). So an error while adding a baby or saving its
details would carry the note.

``drop_private_text`` removes, from an event of a request that may carry the note, the
request body and every frame's local variables. The error type, message, code locations
and the URL stay, so the error can still be found and fixed.

Since #465 Sentry collects neither for any request (``max_request_body_size="never"`` and
``include_local_variables=False`` in ``main.sentry_options``), so this is a second layer for
the note: it still holds if one of those options is ever turned back on.
"""

import re
from typing import Any
from urllib.parse import urlsplit

# The requests whose body may hold the note: POST /api/babies (with the details) and
# PUT /api/babies/{id}/details.
_PRIVATE_PATH = re.compile(r"^/api/babies(?:/[^/]+/details)?/?$")


def carries_private_text(url: str) -> bool:
    """Whether a request to ``url`` (full URL or path) may have the note in its body."""
    return bool(_PRIVATE_PATH.match(urlsplit(url).path))


def drop_private_text(event: dict[str, Any]) -> dict[str, Any]:
    """``event`` without its request body and frame variables when its request may carry
    the note; any other event unchanged. Changes ``event`` in place and returns it."""
    request = event.get("request")
    if not isinstance(request, dict) or not carries_private_text(str(request.get("url", ""))):
        return event
    request.pop("data", None)
    for exc in (event.get("exception") or {}).get("values") or []:
        for frame in ((exc or {}).get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    for thread in (event.get("threads") or {}).get("values") or []:
        for frame in ((thread or {}).get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    return event
