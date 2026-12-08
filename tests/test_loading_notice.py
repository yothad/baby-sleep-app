"""The loading screen while the server wakes up (issue #137).

On the Render free plan a sleeping server takes up to about a minute to answer the first
request. The loading screen used to show only the logo the whole time. Now, after a couple of
seconds, it says the server is waking up; after about a minute it offers "Try again".

There is no browser test harness in CI yet (#42), so these tests read the source and run the
real timer code in node (tests/js/loading_notice.test.cjs); the screenshots are in the PR.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_translations import _function_span, _load

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
JS = (STATIC / "app.js").read_text("utf-8")
HTML = (STATIC / "index.html").read_text("utf-8")
NODE = shutil.which("node")
NODE_TEST = Path(__file__).resolve().parent / "js" / "loading_notice.test.cjs"
SW_NODE_TEST = Path(__file__).resolve().parent / "js" / "sw_slow_server.test.cjs"


def _body(name: str) -> str:
    """The source of the top-level function `name` in app.js."""
    span = _function_span(JS, name)
    return JS[span.start : span.stop]


def _run_node(test_file: Path) -> None:
    """Runs one node test file and fails with its output unless every test in it passed."""
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(test_file)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def _loading_section() -> str:
    section = re.search(r'<section id="view-loading".*?</section>', HTML, re.S)
    assert section, "index.html should have <section id='view-loading'>"
    return section.group(0)


def test_loading_screen_has_hidden_text_and_retry() -> None:
    """The text and the button start hidden (a quick start shows only the logo), and are
    translated like every other string. The text is a live region, so a screen reader reads it."""
    section = _loading_section()
    text = re.search(r"<p [^>]*id=\"loading-text\"[^>]*>", section)
    assert text, "add <p id='loading-text'> inside #view-loading"
    assert "hidden" in text.group(0) and 'data-i18n="loading.slow"' in text.group(0)
    assert 'role="status"' in text.group(0)
    button = re.search(r"<button [^>]*id=\"loading-retry\"[^>]*>", section)
    assert button, "add <button id='loading-retry'> inside #view-loading"
    assert "hidden" in button.group(0) and "data-i18n=" in button.group(0)


def test_strings_exist_in_english_and_real_hebrew() -> None:
    en, he = _load("en"), _load("he")
    for key in ("loading.slow", "loading.stuck"):
        assert key in en and key in he, key
        assert re.search("[א-ת]", he[key]), f"{key} should be in Hebrew"
    assert "minute" in en["loading.slow"]


def test_boot_starts_the_notice_and_every_other_screen_stops_it() -> None:
    # Counted from when the app was opened: see startLoadingNotice.
    assert "startLoadingNotice(performance.now())" in _body("boot")
    assert "stopLoadingNotice()" in _body("show")


def test_try_again_reloads_the_app() -> None:
    """A request held by a waking server has no time limit, so starting over is the clean retry."""
    wiring = r'\$\("loading-retry"\)\.addEventListener\("click", [^;]*location\.reload\(\)'
    assert re.search(wiring, JS)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_loading_notice_in_node() -> None:
    """The real timer functions in a sandbox: tests/js/loading_notice.test.cjs."""
    _run_node(NODE_TEST)


def test_service_worker_cache_was_bumped() -> None:
    """#137 changed index.html, app.js, styles.css and the locales: phones must fetch them again."""
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 45


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_service_worker_with_a_slow_server_in_node() -> None:
    """The app's files open from the phone's saved copy while the server wakes up, so the
    loading screen (and its text) shows at all: tests/js/sw_slow_server.test.cjs."""
    _run_node(SW_NODE_TEST)
