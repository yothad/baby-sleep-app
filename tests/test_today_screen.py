"""The Today screen of the "Quiet night" redesign (#311, slice 4 of PRD 0002).

Today says the baby's state ("Awake" / "Asleep", a minute timer, "since {time}") over one wide
button, with Today's and Yesterday's sleep days drawn as two bars and yesterday's numbers from
GET /stats under them. The "Last night" card moved to the top of Trends, for parents and
consultants. These tests pin the page structure, the strings and the wiring; the bars' maths is
``tests/js/today_bars.test.cjs`` (run below) and the browser test is ``tests/e2e/test_today.py``.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
APP_JS = (STATIC / "app.js").read_text("utf-8")
SW_JS = (STATIC / "sw.js").read_text("utf-8")
LOCALES = {
    lang: json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for lang in ("en", "he")
}
NODE = shutil.which("node")
NODE_TEST = Path(__file__).resolve().parent / "js" / "today_bars.test.cjs"
# Emoji and pictographs (the redesign uses thin line icons only), and the old button symbols.
EMOJI = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u21bb\uff0b]")

# On Today, top to bottom: the state, the bars, the button and the two links under it.
TODAY_IDS = [
    "status-label",
    "status-timer",
    "status-since",
    "today-bars",
    "bar-today",
    "bar-yesterday",
    "yesterday-line",
    "big-btn",
    "big-icon",
    "big-text",
    "earlier-btn",
    "manual-btn",
    "fix-start-btn",
]
# Kept on Today from before (they still work there).
KEPT_IDS = ["tags-card", "dropped-taps", "invite-card", "sync-status", "unread-main"]
# The strings this slice adds, and the ones whose words changed (same key, new text).
NEW_KEYS = [
    "main.awake",
    "main.asleep",
    "main.since",
    "main.fixStart",
    "today.today",
    "today.yesterday",
    "today.noNaps",
    "today.naps",
    "today.naps.one",
    "today.night",
    "today.wakings",
    "today.wakings.one",
]
CHANGED_KEYS = [
    "main.sleep",
    "main.wakeUp",
    "main.earlierSleep",
    "main.earlierWake",
    "main.addManually",
]


def _section(view: str) -> str:
    """The HTML of ``<section id="view">``, up to the next screen, sheet or the tab bar."""
    rest = HTML.split(f'<section id="{view}"')[1]
    return re.split(r'<section id="view-|<dialog |<nav id="tabbar"', rest)[0]


def _function(name: str) -> str:
    """The source of a top-level function in app.js, up to the next top-level line."""
    match = re.search(rf"^(?:async )?function {name}\(.*?(?=^\S)", APP_JS, re.S | re.M)
    assert match, f"{name} not found in app.js"
    return match.group(0)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_today_bars_in_node() -> None:
    """The bars' segments, hour marks and yesterday's line, with the real todaybars.js."""
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(NODE_TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_today_has_the_state_the_bars_and_the_button_in_order() -> None:
    today = _section("view-main")
    positions = []
    for el in TODAY_IDS:
        assert HTML.count(f'id="{el}"') == 1, f"{el} is on the page once"
        assert f'id="{el}"' in today, f"{el} is on Today"
        positions.append(today.index(f'id="{el}"'))
    assert positions == sorted(positions), TODAY_IDS
    for el in KEPT_IDS:
        assert f'id="{el}"' in today, f"{el} stays on Today"


def test_the_big_icon_is_a_line_drawing() -> None:
    """Inline SVG drawn in currentColor (so night mode recolours it), hidden from screen readers;
    no "☾" / "☀" / "↻" characters any more."""
    icon = HTML.split('id="big-icon"')[1].split(">")[0]
    assert 'aria-hidden="true"' in icon
    for body in (_function("renderStatus"), _function("showStatusFailed")):
        assert "bigIcon(" in body
    for icon_name in ("moon", "sun", "retry"):
        svg = re.search(rf"{icon_name}: '(<svg.*?</svg>)'", APP_JS)
        assert svg, icon_name
        assert 'stroke="currentColor"' in svg.group(1) and 'fill="none"' in svg.group(1)
    assert not re.search("[\u263e\u2600\u21bb]", APP_JS.split("const BIG_ICONS")[1][:2000])


def test_the_timer_counts_whole_minutes_with_fmt_dur() -> None:
    """Hours and minutes rounded down, through the existing fmtDur; no clock with seconds."""
    assert "fmtClock" not in APP_JS
    body = _function("renderStatus")
    assert "Math.floor((Date.now() - Date.parse(since)) / 6e4)" in body
    assert "fmtDur(" in body
    assert '$("status-since")' in body


def test_fix_start_time_opens_the_start_time_sheet() -> None:
    wiring = '$("fix-start-btn").addEventListener("click", () => openWhen(state.status?.current))'
    assert wiring in APP_JS
    assert '$("earlier-btn").addEventListener("click", () => openWhen())' in APP_JS
    # A parent-only link, like the others under the button.
    assert '"fix-start-btn"' in APP_JS.split("const PARENT_ONLY_TODAY")[1].split("\n")[0]


def test_the_bars_come_from_todaybars_js() -> None:
    assert 'from "/todaybars.js"' in APP_JS
    body = _function("loadTodayBars")
    assert "/sleep?since=" in body
    assert "/stats?days=" in body
    # Yesterday's line takes GET /stats as it is (#92): never a sum of the log's durations.
    for name in ("loadTodayBars", "drawTodayBars", "yesterdayText"):
        assert "duration_minutes" not in _function(name), name
    # Drawn for parents and consultants alike: no role check around them.
    assert "isParent" not in _function("drawTodayBars")


def test_the_last_night_card_moved_to_the_top_of_trends() -> None:
    trends = _section("view-trends")
    assert 'id="dash-main"' in trends
    assert 'id="dash-main"' not in _section("view-main")
    # Under the period tabs, the headline and the median / mean switch since #315, above the
    # charts.
    after_header = trends.split("</header>")[1]
    order = ["trends-days", "trends-headline", "trends-center", "dash-main", "trends-charts"]
    places = [after_header.index(f'id="{i}"') for i in order]
    assert places == sorted(places)
    # The consultant's copy on the log is gone.
    for text in (HTML, APP_JS):
        assert "dash-log" not in text
    assert "drawMainCard" not in APP_JS
    # Drawn when Trends opens, refreshed every 60 s while it is shown, for everyone.
    body = _function("openTrends")
    assert 'renderDashboard($("dash-main"))' in body
    assert "60_000" in body
    assert "isParent" not in body
    assert 'if (view !== "trends")' in _function("show")


def test_todaybars_is_saved_for_offline_and_the_cache_bumped() -> None:
    shell = re.search(r"const SHELL = \[(.*?)\];", SW_JS, re.S)
    assert shell and '"/todaybars.js"' in shell.group(1)
    version = re.search(r'const CACHE = "sleep-log-v(\d+)";', SW_JS)
    assert version and int(version.group(1)) >= 76  # v76 is #311; later slices bump it again


@pytest.mark.parametrize("lang", ["en", "he"])
def test_today_strings_in_both_languages_without_emoji(lang: str) -> None:
    strings = LOCALES[lang]
    for key in NEW_KEYS + CHANGED_KEYS:
        assert strings.get(key), f"{lang} lacks {key}"
        assert not EMOJI.search(strings[key]), f"{lang} {key}={strings[key]!r} has an emoji"
    for key in re.findall(r'data-i18n(?:-\w+)?="([^"]+)"', _section("view-main")):
        assert strings.get(key), f"{lang} lacks {key}"
        assert not EMOJI.search(strings[key]), f"{lang} {key}={strings[key]!r} has an emoji"


def test_the_words_of_the_reference_screens() -> None:
    en = LOCALES["en"]
    assert en["main.awake"] == "Awake" and en["main.asleep"] == "Asleep"
    assert en["main.sleep"] == "Start sleep" and en["main.wakeUp"] == "Wake up"
    assert en["main.earlierSleep"] == "Fell asleep earlier"
    assert en["main.earlierWake"] == "Woke up earlier"
    assert en["main.addManually"] == "Add a past sleep"
    assert en["main.fixStart"] == "Fix start time"
    assert en["main.since"] == "since {time}"


def test_the_bars_request_returns_a_night_across_since(client, world) -> None:  # type: ignore[no-untyped-def]
    """What the bars rely on (API level): ``GET /sleep?since=`` sends every sleep that ends
    after ``since``, so a night that started before yesterday's 07:00 still comes, with its
    ``night`` flag; and a consultant may read it (the read-only Today has the bars too)."""
    base = f"/api/babies/{world.baby_id}/sleep"
    night = {"start_at": "2026-10-01T17:00:00+00:00", "end_at": "2026-10-02T05:40:00+00:00"}
    nap = {"start_at": "2026-10-01T09:00:00+00:00", "end_at": "2026-10-01T10:00:00+00:00"}
    for body in (night, nap):
        assert client.post(base, json=body, headers=world.mom).status_code == 201
    since = {"since": "2026-10-02T05:00:00Z"}
    for who in (world.mom, world.consultant):
        rows = client.get(base, params=since, headers=who).json()
        assert [r["start_at"][:16] for r in rows] == ["2026-10-01T17:00"], rows
        assert isinstance(rows[0]["night"], bool)
