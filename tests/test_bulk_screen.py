"""The "Add several sleeps" screen (#38, slice 1).

The behaviour runs in node with the real functions from app.js, a fake page and a fake
server (``tests/js/bulk_screen.test.cjs``; skipped where node isn't installed, CI has it):
rows read on the baby's clock (DST nights included), the server's per-row problems shown
under the right row, and each row's result after a save. The checks below keep the screen,
the server and the locale files in step. The browser runs (EN + HE, 360 px) are in the PR.
"""

import json
import re
import typing
from pathlib import Path

import pytest

from baby_sleep.schemas import BULK_MAX_ROWS, SleepBulkProblem
from tests.helpers import NODE, STATIC, run_node_test, static_text

APP_JS = static_text("app.js")
TEST = Path(__file__).resolve().parent / "js" / "bulk_screen.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_bulk_screen_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)


def test_the_app_and_the_server_have_the_same_row_limit() -> None:
    m = re.search(r"^const BULK_MAX_ROWS = (\d+);", APP_JS, re.M)
    assert m, "BULK_MAX_ROWS not found in app.js"
    assert int(m.group(1)) == BULK_MAX_ROWS


def _problem_keys() -> dict[str, str]:
    m = re.search(r"^const BULK_PROBLEM_KEYS = \{(.*?)^\};", APP_JS, re.M | re.S)
    assert m, "BULK_PROBLEM_KEYS not found in app.js"
    return dict(re.findall(r'(\w+): "([\w.]+)"', m.group(1)))


def _strings(lang: str) -> dict[str, str]:
    data: dict[str, str] = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    return data


def test_every_problem_the_server_sends_has_a_translated_text() -> None:
    keys = _problem_keys()
    types = typing.get_args(SleepBulkProblem.model_fields["type"].annotation)
    assert set(keys) == set(types)
    for lang in ("en", "he"):
        strings = _strings(lang)
        for key in keys.values():
            assert strings.get(key), (lang, key)
        # The overlap names the other row: {n} must be in the text.
        assert "{n}" in strings["bulk.err.overlapsRow"], lang
        # The long-sleep warning shows the length.
        assert "{dur}" in strings["bulk.warn.long"] and strings.get("bulk.err.checkLong"), lang


def test_reached_from_the_add_sheet() -> None:
    html = static_text("index.html")
    sheet = html[
        html.index('<form id="manual-form"') : html.index(
            "</form>", html.index('<form id="manual-form"')
        )
    ]
    assert 'id="manual-several"' in sheet
    assert '<section id="view-bulk"' in html
    assert '"bulk"' in re.search(r"^const VIEWS = \[[^\]]*\];", APP_JS, re.M | re.S).group(0)  # type: ignore[union-attr]


def test_service_worker_cache_was_bumped() -> None:
    sw = static_text("sw.js")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 36


def test_duplicates_only_has_its_own_summary_in_both_languages() -> None:
    """#164: 0 added and n skipped reads "Nothing new to add: …", not "Added 0 sleeps"."""
    for lang in ("en", "he"):
        strings = _strings(lang)
        assert "{n}" in strings["bulk.nothingNew"], lang
        assert strings.get("bulk.nothingNew.one"), lang
    assert _strings("en")["bulk.nothingNew.one"] == "Nothing new to add: 1 duplicate skipped."
    assert _strings("en")["bulk.nothingNew"] == "Nothing new to add: {n} duplicates skipped."


def test_the_long_sleep_question_under_the_buttons_is_amber() -> None:
    """#164: "Is this right?" is a question, not an error: the footer line is amber (--warn)
    when it says so, and stays a red `.error` line with role="alert" for a real problem."""
    css = static_text("styles.css")
    rule = re.search(r"#bulk-error\.is-warning\s*\{([^}]*)\}", css)
    assert rule, "no amber rule for the Add several footer"
    assert "color: var(--warn)" in rule.group(1)
    html = static_text("index.html")
    assert '<p class="error" id="bulk-error" role="alert">' in html
