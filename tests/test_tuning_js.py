"""The phone app's tunable waits and limits live in one file, ``static/tuning.js`` (#152).

``tuning.py`` gathers the server's fixed values Yotam may want to change; the phone app can't
import Python, so its own values (timeouts, retry waits, how long a toast stays...) are in
``static/tuning.js``. These tests check, as text, that:

- every value the issue lists is defined there, once, and in no other file of the app;
- ``app.js`` imports them from it (so the app uses that one copy);
- the service worker saves the file for offline use (it is part of the app shell);
- ``tuning.py``'s header points to it, so whoever opens one file finds the other.

The values themselves are unchanged by the move; the tests that check what each wait does
(``tests/js/*.test.cjs``) still read them, now from ``tuning.js`` (``tests/js/helpers.cjs``).
"""

import re

import pytest
from fastapi.testclient import TestClient

from baby_sleep.services.export import TEMPLATE_HELP
from baby_sleep.tuning import BULK_MAX_ROWS, NOTES_MAX
from tests.helpers import ROOT, STATIC, static_text

# The values moved from app.js into tuning.js (issue #152, slice B).
MOVED = (
    "UNDO_MS",
    "REFUSALS_TOAST_MS",
    "LOADING_SLOW_MS",
    "LOADING_STUCK_MS",
    "SIGN_IN_WAIT_MS",
    "STATUS_RETRY_MS",
    "MISTAP_MINUTES",
    "TAP_RETRY_MS",
    "TAP_TIMEOUT_MS",
    "TAP_CHECK_WAIT_MS",
    "TAP_CHECK_TIMEOUT_MS",
    "TAP_RECHECK_MS",
    "TAP_MAX_AGE_MS",
    "SYNC_RETRY_MS",
    "SYNC_RETRY_MAX_MS",
    "CHAT_RETRY_DELAY_MS",
    "CHAT_ANSWERING_POLL_MS",
    "CHAT_ANSWERING_MAX_WAIT_MS",
    "TAGS_SAVE_TIMEOUT_MS",
    "DASH_DAYS",
    "DASH_MIN_COMPLETE",
    "UNREAD_SHOWN",
)


def _definitions(name: str) -> list[str]:
    """Every script in ``static/`` (vendor files aside) that declares ``name`` as a
    ``const`` / ``let`` / ``var``, with or without ``export``."""
    pattern = re.compile(
        rf"^(?:export\s+)?(?:const|let|var)\s+(?:[A-Z_]+\s*=[^,;]*,\s*)*{name}\s*=", re.M
    )
    return sorted(
        path.name for path in STATIC.glob("*.js") if pattern.search(path.read_text("utf-8"))
    )


@pytest.mark.parametrize("name", MOVED)
def test_each_value_is_defined_once_in_tuning_js(name: str) -> None:
    """A grep finds one definition of each moved value: ``export const NAME = …;`` in
    ``tuning.js``, and none left in ``app.js`` or any other script."""
    assert _definitions(name) == ["tuning.js"]
    assert re.search(rf"^export const {name} = .+;$", static_text("tuning.js"), re.M)


def test_app_js_imports_the_moved_values() -> None:
    """``app.js`` takes every moved value from ``/tuning.js`` (one ``import`` line)."""
    line = re.search(r'^import \{([^}]*)\} from "/tuning\.js";$', static_text("app.js"), re.M)
    assert line, "app.js has no import from /tuning.js"
    imported = {part.strip() for part in line.group(1).split(",")}
    assert imported == set(MOVED)


def test_tuning_js_works_offline() -> None:
    """The service worker saves ``tuning.js`` with the rest of the app shell: ``app.js``
    imports it, so a phone offline after an update needs it to open the app."""
    shell = re.search(r"^const SHELL = \[(.*)\];$", static_text("sw.js"), re.M)
    assert shell and '"/tuning.js"' in shell.group(1)


@pytest.mark.smoke
def test_the_app_serves_tuning_js(client: TestClient) -> None:
    """The server hands out ``/tuning.js`` like the other app files (app.js can't start
    without it)."""
    r = client.get("/tuning.js")
    assert r.status_code == 200
    assert "javascript" in r.headers["content-type"]
    assert "export const UNDO_MS" in r.text


def test_tuning_py_points_to_tuning_js() -> None:
    """Whoever opens ``tuning.py`` learns that the app's own values are in ``tuning.js``."""
    header = (ROOT / "src" / "baby_sleep" / "tuning.py").read_text("utf-8").split('"""')[1]
    assert "static/tuning.js" in header


def test_template_help_states_the_tuned_limits() -> None:
    """The Excel template's help sheet says the notes and rows limits that are in force:
    the text follows ``tuning.NOTES_MAX`` and ``tuning.BULK_MAX_ROWS`` (#152 review)."""
    source = (ROOT / "src" / "baby_sleep" / "services" / "export.py").read_text("utf-8")
    assert f"up to {NOTES_MAX} characters" in "\n".join(TEMPLATE_HELP)
    assert f"At most {BULK_MAX_ROWS} sleeps per file" in "\n".join(TEMPLATE_HELP)
    # Written from the constants, not as fixed numbers, so changing one changes the text.
    assert "up to 2000 characters" not in source
    assert "At most 200 sleeps" not in source
