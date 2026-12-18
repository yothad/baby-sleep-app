"""Guards for the 320-360 px layout fixes (#49).

The repo has no browser test framework yet (#42), so the real check is a Playwright run that
measures the boxes (see the PR). These tests pin the CSS rules and the label lengths that the
fix relies on, so a later edit that drops one of them fails here first.
"""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"


def _declarations(selector: str) -> dict[str, str]:
    """All declarations of every ``selector { ... }`` block in styles.css, later blocks winning.

    Only exact, top-level selectors are matched (no media queries), which is all these tests need.
    """
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "styles.css").read_text("utf-8"), flags=re.S)
    found: dict[str, str] = {}
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if sel.strip() != selector:
            continue
        for decl in body.split(";"):
            if ":" in decl:
                prop, value = decl.split(":", 1)
                found[prop.strip()] = value.strip()
    return found


def test_add_family_button_never_wraps() -> None:
    """The consultant's "Add a family" stays one line (cut with "…" if a label is ever too long).
    The parents' row of three buttons became the tab bar (#309): tests/test_tab_bar.py. Since
    #319 it is a full-width violet button whose label is a span beside a line icon."""
    rules = _declarations(".clients-add span")
    assert rules.get("white-space") == "nowrap"
    assert rules.get("text-overflow") == "ellipsis"
    assert rules.get("overflow") == "hidden"
    assert rules.get("min-width") == "0"


def test_family_row_buttons_wrap_below_the_name() -> None:
    """Change date / Remove move to their own line instead of squeezing the name and email."""
    assert _declarations(".member-list li").get("flex-wrap") == "wrap"
    assert _declarations(".member-list .who").get("flex", "").startswith("1 1 ")
    assert _declarations(".badge").get("white-space") == "nowrap"


def test_comment_box_cannot_widen_the_sheet() -> None:
    """The textarea must not push Send / Edit / Close off screen (in Hebrew: off the left edge)."""
    assert _declarations(".sheet-body").get("grid-template-columns") == "minmax(0, 1fr)"
    assert _declarations(".comment-form textarea").get("min-width") == "0"


def test_top_bar_links_never_wrap_and_middle_item_shrinks() -> None:
    """320 px top bar (#73): "Families" and "Notes" keep one line; the baby name gets "…"."""
    links = _declarations(".topbar .link")
    assert links.get("white-space") == "nowrap"
    assert links.get("flex") == "none"
    # The title keeps its own width; the baby's name on the top line takes what is left (#310).
    for selector, flex in ((".topbar-baby", "1 1 auto"), (".topbar-title", "0 1 auto")):
        rules = _declarations(selector)
        assert rules.get("min-width") == "0", selector
        assert rules.get("overflow") == "hidden", selector
        assert rules.get("white-space") == "nowrap", selector
        assert rules.get("text-overflow") == "ellipsis", selector
        assert rules.get("flex") == flex, selector


def test_baby_names_cut_at_the_names_own_end() -> None:
    """In Hebrew a Latin name must lose its end, not its start, when cut with "…" (#73): the
    top lines' name and each name in More's baby list have dir="auto" (#310)."""
    html = (STATIC / "index.html").read_text("utf-8")
    for baby in ("today-baby", "log-baby"):
        assert re.search(rf'<span\b[^>]*id="{baby}"[^>]*\bdir="auto"', html), baby
    app = (STATIC / "app.js").read_text("utf-8")
    assert re.search(r'class="baby-name"[^>]*\bdir="auto"', app)


def test_toast_lets_taps_through_except_its_own_button() -> None:
    """A toast never takes a tap meant for a button under it; its Undo stays tappable (#125).

    The browser check in the PR shows the toast covering the Log button (and Add at 320 px); these
    two rules are what make the buttons under it work whatever the screen size or language.
    """
    assert _declarations(".toast").get("pointer-events") == "none"
    assert _declarations(".toast-action").get("pointer-events") == "auto"


def test_toast_sits_under_the_top_bar() -> None:
    """The toast is placed from the top, under the top bar and clear of the notch (#125).

    At the bottom it landed on the three main-screen buttons, which move up and down with the
    phone's height and the dashboard card; the space under the top bar holds only the status text.
    """
    rules = _declarations(".toast")
    assert "bottom" not in rules
    assert "env(safe-area-inset-top)" in rules.get("top", "")
