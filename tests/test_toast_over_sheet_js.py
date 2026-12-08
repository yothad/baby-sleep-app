"""A toast shown while a sheet is open is seen, not hidden behind the sheet (#151).

A sheet is a ``<dialog>`` opened with ``showModal()``, which the browser puts in its top layer,
above every z-index: the toast, outside it, was covered ("Link copied" on the Family sheet was
never seen). ``toast()`` now moves the toast into the open sheet, and ``onSheetClose()`` moves
it out when that sheet closes while it is showing. The flows run in node with the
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


def test_one_toast_and_sheets_are_modal() -> None:
    """The fix moves the one ``#toast`` into an open sheet; there is no second toast."""
    html = (STATIC / "index.html").read_text("utf-8")
    assert html.count('id="toast"') == 1
    js = (STATIC / "app.js").read_text("utf-8")
    # Sheets open with showModal() (top layer), never show(): toastHome() looks for dialog[open].
    assert ".show()" not in js


# Properties that make an element the containing block of its position: fixed children, so the
# toast inside a sheet would be placed from the sheet's top instead of under the top bar.
_TRAPS = {
    "transform": "none",
    "translate": "none",
    "rotate": "none",
    "scale": "none",
    "perspective": "none",
    "filter": "none",
    "backdrop-filter": "none",
    "contain": "none",
    "container-type": "normal",
}


def _sheet_traps(css: str) -> list[tuple[str, str, str]]:
    """(selector, property, value) of every rule on a sheet that would trap the fixed toast.

    A sheet rule is one whose selector names ``.sheet``, ``dialog`` or a ``#…-dialog`` id (not
    its ``::backdrop``, which has no children). Rules inside ``@media`` count too: only the
    innermost ``{…}`` blocks are read. ``will-change`` naming one of the properties also counts.
    """
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    found = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        sel = sel.strip()
        if sel.startswith("@") or not re.search(r"\.sheet\b|\bdialog\b|#[\w-]+-dialog\b", sel):
            continue
        if all("::backdrop" in part for part in sel.split(",")):
            continue
        for decl in body.split(";"):
            prop, _, value = decl.partition(":")
            prop, value = prop.strip().lower(), value.strip().lower()
            traps = prop in _TRAPS and value != _TRAPS[prop]
            hinted = prop == "will-change" and any(t in value for t in _TRAPS)
            if traps or hinted:
                found.append((sel, prop, value))
    return found


def test_trap_finder_sees_the_cases_it_is_for() -> None:
    """The checker itself: what would trap the toast is found, ``none`` and the backdrop aren't."""
    assert _sheet_traps(".sheet { transform: none; filter: none; }") == []
    assert _sheet_traps(".sheet::backdrop { backdrop-filter: blur(2px); }") == []
    assert _sheet_traps(".toast { transform: translateX(-50%); }") == []
    for css in (
        ".sheet { backdrop-filter: blur(4px); }",
        ".sheet { container-type: size; }",
        "#family-dialog { transform: translateY(0); }",
        "dialog { filter: blur(1px); }",
        "/* x */ @media (min-width: 600px) { .sheet { transform: scale(1); } }",
        ".sheet { will-change: transform; }",
    ):
        assert _sheet_traps(css), css


def test_sheet_does_not_trap_the_fixed_toast() -> None:
    """Inside a sheet the toast keeps its place under the top bar only while no sheet rule has a
    transform, filter, contain or the like (a rough guard until the browser tests, #42)."""
    assert _sheet_traps((STATIC / "styles.css").read_text("utf-8")) == []
