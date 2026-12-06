"""Guards for the 320-360 px layout fixes (#49).

The repo has no browser test framework yet (#42), so the real check is a Playwright run that
measures the boxes (see the PR). These tests pin the CSS rules and the label lengths that the
fix relies on, so a later edit that drops one of them fails here first.
"""

import json
import re
from pathlib import Path

import pytest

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


def test_bottom_buttons_never_wrap() -> None:
    """Main-screen buttons stay one line (cut with "…" if a label is ever too long)."""
    rules = _declarations(".bottom-actions .btn-small")
    assert rules.get("white-space") == "nowrap"
    assert rules.get("text-overflow") == "ellipsis"
    assert rules.get("overflow") == "hidden"
    assert rules.get("min-width") == "0"


@pytest.mark.parametrize("lang", ["en", "he"])
def test_bottom_button_labels_are_short(lang: str) -> None:
    """At 320 px each of the three buttons has room for about 8 characters of text."""
    strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for key in ("main.addManually", "main.viewLog", "main.ask"):
        assert len(strings[key]) <= 8, f"{lang} {key}={strings[key]!r} is too long for 320 px"


def test_family_row_buttons_wrap_below_the_name() -> None:
    """Change date / Remove move to their own line instead of squeezing the name and email."""
    assert _declarations(".member-list li").get("flex-wrap") == "wrap"
    assert _declarations(".member-list .who").get("flex", "").startswith("1 1 ")
    assert _declarations(".badge").get("white-space") == "nowrap"


def test_comment_box_cannot_widen_the_sheet() -> None:
    """The textarea must not push Send / Edit / Close off screen (in Hebrew: off the left edge)."""
    assert _declarations(".sheet-body").get("grid-template-columns") == "minmax(0, 1fr)"
    assert _declarations(".comment-form textarea").get("min-width") == "0"
