"""A toast shown while a sheet is open is seen, not hidden behind the sheet (#151).

A sheet is a ``<dialog>`` opened with ``showModal()``, which the browser puts in its top layer,
above every z-index: the toast, outside it, was covered ("Link copied" on the Family sheet was
never seen). ``toast()`` now moves the toast into the open sheet. The flows run in node with the
real functions from app.js (``tests/js/toast_over_sheet.test.cjs``; skipped where node isn't
installed, CI has it). The browser check (the toast is the element on top at its centre, over
the Family and Add sheets, EN + HE at 360 px) is listed in the PR. The checks below pin the page
pieces it relies on.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "toast_over_sheet.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_toast_over_sheet_in_node() -> None:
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


def test_sheets_are_modal_dialogs_and_the_toast_is_one_element() -> None:
    """The fix moves the one ``#toast`` into an open ``dialog``; there is no second toast."""
    html = (STATIC / "index.html").read_text("utf-8")
    assert html.count('id="toast"') == 1
    assert re.search(r'<div id="toast" class="toast" role="status" hidden>', html)
    assert re.search(r'<dialog id="family-dialog" class="sheet">', html)
    js = (STATIC / "app.js").read_text("utf-8")
    # Sheets open with showModal() (top layer), never show(): toastHome() looks for dialog[open].
    assert ".show()" not in js


def test_sheet_does_not_trap_the_fixed_toast() -> None:
    """Inside a sheet the toast keeps its place under the top bar only while the sheet has no
    transform, filter or contain (any of these would make position: fixed relative to the sheet)."""
    css = (STATIC / "styles.css").read_text("utf-8")
    for m in re.finditer(r"(?:^|\})\s*([^{}]*\.sheet[^{}]*)\{([^}]*)\}", css):
        for prop in ("transform", "filter", "contain", "perspective", "will-change"):
            assert not re.search(rf"(?:^|;|\s){prop}\s*:", m.group(2)), (m.group(1), prop)
