"""The where/how chips in the phone app (#21).

The chip flows run in node with the real functions from app.js (``tests/js/sleep_tags.test.cjs``;
skipped where node isn't installed, CI has it). The API side is in ``test_sleep_tags.py``; the
browser runs (EN + HE at 360 px) are listed in the PR. The checks below pin the page pieces and
keep the app's lists in step with the server's.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from baby_sleep.models import FellAsleepHow, FellAsleepWhere

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "sleep_tags.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_sleep_tags_in_node() -> None:
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_app_lists_match_the_server() -> None:
    """The chips offer exactly the values the API accepts, in the order of the enums."""
    js = (STATIC / "app.js").read_text("utf-8")
    m = re.search(r"^const SLEEP_TAGS = (\{.*\});$", js, flags=re.M)
    assert m
    lists = json.loads(re.sub(r"(\w+):", r'"\1":', m.group(1)))
    assert lists == {
        "where": [v.value for v in FellAsleepWhere],
        "how": [v.value for v in FellAsleepHow],
    }


@pytest.mark.parametrize("lang", ["en", "he"])
def test_every_chip_has_a_label(lang: str) -> None:
    strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for group, enum_cls in (("where", FellAsleepWhere), ("how", FellAsleepHow)):
        assert f"tags.{group}" in strings
        for v in enum_cls:
            assert strings.get(f"tags.{group}.{v.value}"), f"{lang}: tags.{group}.{v.value}"


def test_page_has_the_card_and_the_sheet_chips() -> None:
    html = (STATIC / "index.html").read_text("utf-8")
    for el in ("tags-card", "tags-title", "tags-same", "tags-chips", "tags-close", "manual-tags"):
        assert f'id="{el}"' in html, el
    # The card sits under the big button and Add (not in a modal, not above them): on a short
    # phone they must stay on screen without scrolling (#17, QA on PR #154; Log and Ask are
    # tabs since #309). It comes before the "last night" card.
    main = html.split('id="view-main"')[1].split('id="view-chat"')[0]
    assert main.index('id="big-btn"') < main.index('id="manual-btn"') < main.index('id="tags-card"')
    assert main.index('id="tags-card"') < main.index('id="dash-main"')


def test_chips_wrap_at_small_widths() -> None:
    """Nine chips can't fit on one line at 360 px: each row wraps instead of widening the page."""
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "styles.css").read_text("utf-8"), flags=re.S)
    m = re.search(r"\.tag-chips \{([^}]*)\}", css)
    assert m and "flex-wrap: wrap" in m.group(1) and "min-width: 0" in m.group(1)
