"""The "Quiet night" day colours (#308, slice 1 of PRD 0002).

By day the app is black, with one violet for actions and nap bars, and grey night bars. The
values are the table in ``docs/design/quiet-night/README.md``; this slice changes only the
day values of the colour variables in styles.css (the night-mode block stays as it is) and
the three places that repeat a day colour: the trends charts, the page's ``theme-color``
and the web manifest.

The browser test (real sizes of the buttons, both languages) is
``tests/e2e/test_quiet_night_day.py``.
"""

import json
import re
from pathlib import Path

from tests.helpers import static_text
from tests.test_night_mode import _css, _rgb, _variables

README = Path(__file__).resolve().parents[1] / "docs" / "design" / "quiet-night" / "README.md"

# The night-mode values of PR #305 (plus #324's outline colour). This slice must not change them.
NIGHT = {
    "--bg": "#0c0a09",
    "--surface": "#17100e",
    "--surface-2": "#211613",
    "--text": "#e3bba6",
    "--muted": "#93705f",
    "--muted-rgb": "147 112 95",
    "--line": "#2a1a16",
    "--outline": "#8e5a48",
    "--accent": "#d9654f",
    "--accent-rgb": "217 101 79",
    "--on-accent": "#1c0705",
    "--red": "#c9553f",
    "--red-hi": "#dd7a5c",
    "--red-deep": "#96382a",
    "--red-rgb": "201 85 63",
    "--sleep": "#7c3b3b",
    "--sleep-hi": "#9a5048",
    "--sleep-deep": "#552525",
    "--sleep-rgb": "124 59 59",
    "--on-big": "#ecc9a8",
    "--danger": "#f2cf7a",
    "--danger-line": "#5a4a22",
    "--warn": "#d6a15c",
    "--warn-deep": "#d6a15c",
    "--ok": "#d6a15c",
    "--chart-night": "#7c3b3b",
    "--chart-naps": "#d9654f",
}


def _design_table() -> dict[str, str]:
    """The day colours of the design README: {"--bg": "#0b0a0f", ...}, from the rows of its
    "Colours (day)" table that name a CSS variable (the first colour in the row is the value)."""
    text = README.read_text("utf-8")
    table = text[text.index("## Colours (day)") : text.index("## Type")]
    colours: dict[str, str] = {}
    for row in table.splitlines():
        cells = [c.strip() for c in row.strip("|").split("|")]
        if len(cells) != 3:
            continue
        value = re.search(r"`(#[0-9a-f]{6})`", cells[1])
        for var in re.findall(r"`(--[a-z0-9-]+)`", cells[2]):
            assert value, row
            colours[var] = value.group(1)
    return colours


def test_design_table_lists_every_colour_of_this_slice() -> None:
    assert set(_design_table()) == {
        "--bg",
        "--surface",
        "--surface-2",
        "--text",
        "--muted",
        "--line",
        "--outline",
        "--accent",
        "--on-accent",
        "--chart-night",
        "--chart-naps",
        "--danger",
    }


def test_day_colours_are_the_design_table() -> None:
    """Black background, violet actions, grey nights (darker than the naps, #324), violet naps."""
    day = _variables(":root")
    for var, value in _design_table().items():
        assert day[var] == value, var
    assert day["--bg"] == "#0b0a0f"
    assert day["--accent"] == day["--chart-naps"] == "#a999ee"
    assert day["--chart-night"] == "#6b6875"


def test_rgb_twins_are_the_same_colour() -> None:
    """``--accent-rgb`` is ``--accent`` as three numbers (used for see-through fills)."""
    day = _variables(":root")
    for twin in ("--accent-rgb", "--muted-rgb"):
        assert _rgb(day[twin]) == _rgb(day[twin.removesuffix("-rgb")]), twin


def test_night_block_is_unchanged() -> None:
    assert _variables(':root[data-theme="night"]') == NIGHT


def test_trends_charts_have_the_same_day_colours() -> None:
    """Every colour in COLORS of trends.js is the day value of its variable in styles.css."""
    trends = static_text("trends.js")
    block = trends[trends.index("export const COLORS = {") :]
    block = block[: block.index("};")]
    day = _variables(":root")
    for key, var in (
        ("night", "--chart-night"),
        ("naps", "--chart-naps"),
        ("center", "--text"),
        ("grid", "--line"),
        ("axis", "--muted"),
        ("surface", "--surface"),
        ("surface2", "--surface-2"),
    ):
        found = re.search(rf'\b{key}: "(#[0-9a-f]{{6}})"', block)
        assert found and found.group(1) == day[var], (key, var)
    band = re.search(r'\bband: "rgba\((\d+), (\d+), (\d+), [\d.]+\)"', block)
    assert band and tuple(int(n) for n in band.groups()) == _rgb(day["--muted"])


def test_the_phones_own_bar_is_the_new_background() -> None:
    """``theme-color`` (the bar above the page) and the manifest (the splash screen)."""
    bg = _variables(":root")["--bg"]
    html = static_text("index.html")
    assert f'<meta name="theme-color" content="{bg}">' in html
    manifest = json.loads(static_text("manifest.webmanifest"))
    assert manifest["theme_color"] == bg
    assert manifest["background_color"] == bg


def test_buttons_and_selects_are_finger_sized() -> None:
    """One rule gives every button and select the 44 px minimum; the only button left out
    is the "Try again" link inside the "not sent" sentence of a chat message."""
    rules = dict(re.findall(r"([^{}]+)\{([^{}]*)\}", _css()))
    by_selector = {sel.strip(): body for sel, body in rules.items()}
    assert "min-height: 44px" in by_selector["button, select, a.btn-primary, .segmented span"]
    assert "min-height: 0" in by_selector[".chat-retry"]


def test_service_worker_cache_was_bumped() -> None:
    """v72 (night mode, #305) was the version before this change.

    styles.css, trends.js and index.html changed.
    """
    sw = static_text("sw.js")
    found = re.search(r'"sleep-log-v(\d+)"', sw)
    assert found and int(found.group(1)) >= 73
