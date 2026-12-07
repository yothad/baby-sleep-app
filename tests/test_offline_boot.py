"""Opening the app while the server can't be reached (issue #62).

A network error or a 5xx at boot used to land a signed-in parent on the log-in screen, and
dropped a pending invite from storage. Now the app shows a "can't connect" screen that keeps
retrying, and the invite token is removed only when the server says it's gone (404/410).

There is no browser test harness in CI yet (#42), so these tests read the source; the real
check is a Playwright run at 360 px (see the PR).
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_translations import _function_span

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
JS = (STATIC / "app.js").read_text("utf-8")
HTML = (STATIC / "index.html").read_text("utf-8")
NODE = shutil.which("node")
NODE_TEST = Path(__file__).resolve().parent / "js" / "offline_retry.test.cjs"


def _body(name: str) -> str:
    """The source of the top-level function `name` in app.js."""
    span = _function_span(JS, name)
    return JS[span.start : span.stop]


def test_offline_screen_exists_with_a_try_again_button() -> None:
    """index.html has the screen, with a button, and app.js knows it as a view."""
    section = re.search(r'<section id="view-offline".*?</section>', HTML, re.S)
    assert section, "add <section id='view-offline'> to index.html"
    assert 'id="offline-retry"' in section.group(0)
    views = re.search(r"const VIEWS = \[(.*?)\];", JS, re.S)
    assert views and '"offline"' in views.group(1)


def test_only_no_connection_and_server_errors_count_as_temporary() -> None:
    """status 0 (no response) and 5xx are temporary; a 4xx such as 401 or 404 is not."""
    body = _body("isTemporary")
    assert "status === 0" in body and "status >= 500" in body


def test_signed_in_boot_shows_offline_screen_instead_of_log_in() -> None:
    """route(): a temporary failure of /api/me (or of the invite lookup) shows the retry screen."""
    body = _body("route")
    me_catch = re.search(r'api\("/api/me"\);\s*\}\s*catch \(e\) \{(.*?)\}\n', body, re.S)
    assert me_catch, "route() should catch the /api/me failure"
    handler = me_catch.group(1)
    assert "isTemporary(e)" in handler and "showOffline(" in handler
    assert handler.index("showOffline(") < handler.index("showAuth()"), (
        "check for a temporary error before falling back to the log-in screen"
    )


def test_config_failure_at_boot_shows_offline_screen() -> None:
    """Without /api/config there's no sign-in at all, so a temporary failure retries too."""
    body = _body("connect")
    assert '"/api/config"' in body and "isTemporary(" in body and "showOffline(" in body


def test_pending_invite_is_dropped_only_when_the_server_says_it_is_gone() -> None:
    """pendingInviteInfo() deletes the token on 404/410 only, never on a network error."""
    body = _body("pendingInviteInfo")
    dels = [m.start() for m in re.finditer(r'store\.del\("pendingInvite"\)', body)]
    assert len(dels) == 1, "delete the stored invite in exactly one place"
    guard = body[body.rfind("if (", 0, dels[0]) : dels[0]]
    assert "404" in guard and "410" in guard, "only a 404/410 answer may delete the invite"
    assert "isTemporary(e)" in body and "throw e" in body, (
        "a temporary failure must reach route(), which shows the retry screen"
    )


def test_offline_screen_retries_by_itself() -> None:
    """A timer and the browser's `online` event both retry, besides the button."""
    assert "setTimeout(retryOffline" in _body("showOffline")
    assert re.search(r'addEventListener\("online"', JS)
    assert re.search(r'\$\("offline-retry"\)\.addEventListener\("click", retryOffline\)', JS)


def test_failed_retry_says_still_cant_connect() -> None:
    """#99: after a retry fails, the status reads "Still can't connect" instead of going blank."""
    show = _body("showOffline")
    assert 'offline.retrying ? t("offline.still") : ""' in show
    retry = _body("retryOffline")
    assert "offline.retrying = true" in retry and "offline.retrying = false" in retry
    assert retry.index("offline.retrying = true") < retry.index("await offline.retry()")
    # Reset in `finally`, so a retry that throws can't leave the flag stuck on.
    assert re.search(r"finally \{[^}]*offline\.retrying = false", retry)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_offline_retry_in_node() -> None:
    """The real offline functions in a sandbox: tests/js/offline_retry.test.cjs."""
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(NODE_TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_service_worker_cache_was_bumped() -> None:
    """#99 changed app.js, i18n.js and the locales: phones must fetch them again."""
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 27
