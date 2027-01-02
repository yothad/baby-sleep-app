"""Quiet night: outlines you can see and bars that differ in brightness (#324, option A).

1. Buttons drawn as an outline only (ghost buttons, chips, "Weekly summary" / "Notes", the
   week arrows, the "fell asleep earlier" choices, the Where / How chips in Add / Edit sleep,
   the family's actions, the language button, the median / mean switch) get their own outline
   colour, ``--outline``, at least 3:1 against the page background in day and night mode (WCAG
   1.4.11 asks 3:1 for the outline of a control). Dividers, cards, the toast, chat bubbles,
   form fields and the empty bar track keep the faint ``--line``.
2. The night bars are a darker grey by day, so nights and naps differ in brightness and not
   only in hue (easier for a colour-blind parent): at least 2:1 between the two bar colours in
   both looks, and the night bar still stands out from the empty track and the background.

The ratios are computed here from the values in styles.css, with the WCAG formula.
"""

import re

import pytest

from tests.helpers import static_text
from tests.test_night_mode import _css, _rgb, _variables

DAY = ":root"
NIGHT = ':root[data-theme="night"]'

# The controls drawn as an outline only: their border is --outline.
OUTLINED = (
    ".btn-ghost",
    ".segmented span",
    ".log-link",
    ".week-step",
    ".btn-option",
    ".act",
    ".lang-toggle",
    ".trends-switch",
    ".tag-chip",
)
# Lines that aren't controls: they stay the faint --line.
FAINT = (".bar-track", ".toast", ".dash", ".chat-msg.user", ".bubble", "input, textarea, select")


def _luminance(hex_colour: str) -> float:
    """The WCAG relative luminance of "#rrggbb" (0 = black, 1 = white)."""
    rgb = _rgb(hex_colour)
    assert rgb is not None, hex_colour

    def channel(c: int) -> float:
        s = c / 255
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """The WCAG contrast ratio of two colours, from 1 (the same) to 21 (black on white)."""
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _rules() -> dict[str, str]:
    """{selector: body} of every rule in styles.css (the later one wins for a repeat)."""
    return {sel.strip(): body for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css())}


def test_contrast_formula() -> None:
    """The formula gives the known WCAG values."""
    assert contrast("#000000", "#ffffff") == pytest.approx(21)
    assert contrast("#777777", "#777777") == pytest.approx(1)
    assert contrast("#5a5766", "#0b0a0f") == pytest.approx(2.81, abs=0.01)  # the issue's idea


@pytest.mark.parametrize("theme", [DAY, NIGHT])
def test_outline_is_3_to_1_against_the_background(theme: str) -> None:
    """On the page, on a raised surface and on a sheet (--surface-2: Account's buttons)."""
    colours = _variables(theme)
    for under in ("--bg", "--surface", "--surface-2"):
        assert contrast(colours["--outline"], colours[under]) >= 3, (theme, under)


@pytest.mark.parametrize("selector", OUTLINED)
def test_outlined_controls_use_the_outline_colour(selector: str) -> None:
    body = _rules()[selector]
    assert re.search(r"border(-color)?:[^;]*var\(--outline\)", body), selector
    assert "var(--line)" not in body, selector


@pytest.mark.parametrize("selector", FAINT)
def test_dividers_and_fields_keep_the_faint_line(selector: str) -> None:
    body = _rules()[selector]
    assert "var(--line)" in body and "var(--outline)" not in body, selector


@pytest.mark.parametrize("theme", [DAY, NIGHT])
def test_night_and_nap_bars_differ_in_brightness(theme: str) -> None:
    colours = _variables(theme)
    assert contrast(colours["--chart-night"], colours["--chart-naps"]) >= 2, theme


def test_day_night_bar_stands_out_from_the_track_and_the_page() -> None:
    colours = _variables(DAY)
    assert contrast(colours["--chart-night"], colours["--line"]) >= 2.5  # the empty track
    assert contrast(colours["--chart-night"], colours["--bg"]) >= 3


def test_trends_charts_use_the_new_night_bar() -> None:
    trends = static_text("trends.js")
    found = re.search(r'\bnight: "(#[0-9a-f]{6})"', trends)
    assert found and found.group(1) == _variables(DAY)["--chart-night"]
