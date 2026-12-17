"""Night mode: at night the app is shown in dim red and amber.

A phone checked in a dark room at 3am should not light it up, and blue and green light are
the most disturbing there. During the baby's night (19:00 to 07:00 in the baby's timezone,
the same window as the sleep numbers) the page gets ``data-theme="night"`` and styles.css
swaps its colour variables for a red-and-amber set. Account has a choice: Automatic /
Always on / Off.

Here: the rule itself (``tests/js/night_mode.test.cjs``, the real functions in node), and
guards on the files the rule relies on. The browser test is ``tests/e2e/test_night_mode.py``.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
HERE = Path(__file__).resolve().parent
STATIC = HERE.parent / "src" / "baby_sleep" / "static"
HEX = re.compile(r"#([0-9a-fA-F]{6})\b")
TRIPLET = re.compile(r"^(\d{1,3}) (\d{1,3}) (\d{1,3})$")


def _css() -> str:
    """styles.css without its comments."""
    return re.sub(r"/\*.*?\*/", "", (STATIC / "styles.css").read_text("utf-8"), flags=re.S)


def _variables(selector: str) -> dict[str, str]:
    """The ``--name: value`` pairs of the first ``selector { ... }`` block in styles.css (the
    print rules at the end have a small ``:root`` of their own)."""
    blocks = [
        body for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css()) if sel.strip() == selector
    ]
    assert blocks, f"no {selector} block"
    pairs = (decl.split(":", 1) for decl in blocks[0].split(";") if decl.strip().startswith("--"))
    return {name.strip(): value.strip() for name, value in pairs}


def _rgb(value: str) -> tuple[int, int, int] | None:
    """A colour variable's value as (r, g, b): "#d9654f" or the "217 101 79" form used with
    ``rgb(var(--x) / .5)``. None for a value that isn't a colour (``--radius``)."""
    if m := HEX.fullmatch(value):
        n = int(m.group(1), 16)
        return n >> 16, (n >> 8) & 255, n & 255
    if m := TRIPLET.match(value):
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_night_mode_in_node() -> None:
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(HERE / "js" / "night_mode.test.cjs")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_night_theme_replaces_every_colour() -> None:
    """Each colour variable of the day look has a night value, so no day colour shows at night."""
    day = {k: v for k, v in _variables(":root").items() if _rgb(v)}
    night = _variables(':root[data-theme="night"]')
    assert len(day) >= 20
    assert set(day) <= set(night), f"no night value for {sorted(set(day) - set(night))}"
    assert all(_rgb(v) for v in night.values()), "a night variable that isn't a colour"


def test_night_colours_are_red_and_amber_only() -> None:
    """No blue, green or white at night: every colour has red >= green >= blue, and isn't bright."""
    for name, value in _variables(':root[data-theme="night"]').items():
        rgb = _rgb(value)
        assert rgb is not None
        r, g, b = rgb
        assert r >= g >= b, f"{name}: {value} isn't a red or amber"
        assert b <= 170, f"{name}: {value} is too close to white"


def test_no_colour_is_left_outside_the_variables() -> None:
    """A colour written straight into a rule would stay the same at night. Only the two
    variable blocks hold colours; the print rules (the weekly summary on white paper) and
    black shadows are the exceptions."""
    css = _css()
    css = css[: css.index("@media print")]
    for selector in (":root", ':root[data-theme="night"]'):
        css = re.sub(re.escape(selector) + r"\s*\{[^{}]*\}", "", css, count=1)
    assert HEX.findall(css) == []
    assert (
        re.findall(r"(?<=[:\s,(])#[0-9a-fA-F]{3}(?=[;\s,)])", css) == []
    )  # the short form, "#fff"
    assert re.search(r"\b(white|blue|red)\b\s*[;}]", css) is None
    for inside in re.findall(r"rgba?\(([^()]*)\)", css):
        assert inside.startswith("var(--") or inside.replace(" ", "").startswith("0,0,0"), inside


def test_charts_take_their_colours_from_the_page() -> None:
    """The trends charts' day colours in trends.js and in styles.css are the same ones, and
    the trends screen hands the page's colours to buildTrends (so the charts turn red too)."""
    trends = (STATIC / "trends.js").read_text("utf-8")
    day = _variables(":root")
    for key, var in (
        ("night", "--chart-night"),
        ("naps", "--chart-naps"),
        ("grid", "--line"),
        ("axis", "--muted"),
    ):
        found = re.search(rf'\b{key}: "(#[0-9a-f]{{6}})"', trends)
        assert found and found.group(1) == day[var], (key, var)
    app = (STATIC / "app.js").read_text("utf-8")
    start = app.index("function drawTrends(")
    assert "colors: chartColors()" in app[start : app.index("\n}\n", start)]


@pytest.mark.parametrize("lang", ["en", "he"])
def test_the_choice_has_its_words(lang: str) -> None:
    strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for key in ("field.nightMode", "nightMode.auto", "nightMode.on", "nightMode.off"):
        assert strings.get(key), f"{lang}: {key} is missing"
    assert "{start}" in strings["nightMode.auto"] and "{end}" in strings["nightMode.auto"]


def test_service_worker_saves_the_new_file() -> None:
    """nightmode.js is part of the app shell (it must open offline), and the cache was bumped
    (v71 was the version before the baby's night hours)."""
    sw = (STATIC / "sw.js").read_text("utf-8")
    assert '"/nightmode.js"' in sw
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 72


def test_night_hours_are_the_babys_night_window() -> None:
    """nightmode.js uses the same night as the sleep numbers (sleepstats/rules.py), so the
    app turns red exactly when the log starts counting a sleep as night."""
    from baby_sleep.sleepstats.rules import DayNightRules

    js = (STATIC / "nightmode.js").read_text("utf-8")
    start = re.search(r"NIGHT_START_H = (\d+);", js)
    end = re.search(r"NIGHT_END_H = (\d+);", js)
    assert start and end
    rules = DayNightRules()
    assert (int(start.group(1)), 0) == (rules.night_start.hour, rules.night_start.minute)
    assert (int(end.group(1)), 0) == (rules.night_end.hour, rules.night_end.minute)
