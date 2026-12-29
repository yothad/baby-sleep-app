"""The helpers app.js and trends.js share, in ``static/shared.js`` (#129).

``noonUtc`` ("a sleep day at noon UTC") and ``typicalLine`` (the "7-day median: …" line) used to
be written out in both files. ``tests/js/shared.test.cjs`` runs them in node (skipped where node
isn't installed; CI has it), here in three zones: noon UTC must print the same date in a zone
14 hours ahead of UTC and in one 10 hours behind. The checks below pin the wiring: both files
import them, neither writes them out again, and the service worker saves shared.js for offline.
"""

import os
import re
from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test, static_text

TEST = Path(__file__).resolve().parent / "js" / "shared.test.cjs"
# A sleep day written out at noon UTC: what noonUtc replaces.
WRITTEN_OUT_NOON = re.compile(r"new Date\(`\$\{\w+\}T12:00:00Z`\)")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("tz", ["UTC", "Pacific/Kiritimati", "Pacific/Honolulu"])
def test_shared_helpers_in_node(tz: str) -> None:
    run_node_test(TEST, env={**os.environ, "TZ": tz})


@pytest.mark.parametrize(
    ("name", "imported"),
    [("app.js", 'from "/shared.js";'), ("trends.js", 'from "./shared.js";')],
)
def test_app_and_trends_use_the_shared_helpers(name: str, imported: str) -> None:
    """Both import noonUtc and typicalLine, and neither writes them out again."""
    js = static_text(name)
    found = re.search(r"import \{ ([\w, ]+) \} " + re.escape(imported), js)
    assert found, f"{name} doesn't import from shared.js"
    assert {"noonUtc", "typicalLine"} <= set(found.group(1).split(", "))
    assert not WRITTEN_OUT_NOON.search(js), WRITTEN_OUT_NOON.findall(js)
    assert '"card.typicalMean"' not in js


def test_app_writes_clock_times_through_clock_text() -> None:
    """Every hour app.js shows goes through clockText, so it has a colon (Yotam, 29 Dec):
    no toLocaleTimeString, and fmtTime / fmtHm / fmtStamp call clockText."""
    js = static_text("app.js")
    assert "toLocaleTimeString" not in js
    for name in ("fmtTime", "fmtHm", "fmtStamp"):
        line = re.search(rf"^const {name} = .*$", js, re.M)
        assert line and "clockText(" in line.group(0), name


def test_shared_js_is_saved_for_offline() -> None:
    """app.js needs shared.js to start, so it is in the service worker's app shell."""
    shell = re.search(r"const SHELL = \[(.*?)\];", static_text("sw.js"), re.S)
    assert shell and '"/shared.js"' in shell.group(1)
