"""The tab bar of the "Quiet night" redesign (#309, slice 2 of PRD 0002).

One tab bar at the bottom of Today, Log, Trends and Ask, in place of each screen's own row of
small buttons and its Back link. These tests pin the page structure, the CSS and the label
lengths it relies on; the browser test is ``tests/e2e/test_tabs.py`` (what a parent and a
consultant see, 320 and 360 px, English and Hebrew).
"""

import json
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
TAB_IDS = ["tab-today", "log-btn", "trends-btn", "chat-btn", "tab-more"]
TAB_KEYS = ["tabs.today", "tabs.log", "tabs.trends", "tabs.ask", "tabs.more"]
TAB_SCREENS = ["view-main", "view-log", "view-trends", "view-chat"]


def _section(view: str) -> str:
    """The HTML of ``<section id="view">``, up to the next screen or sheet."""
    rest = HTML.split(f'<section id="{view}"')[1]
    return re.split(r'<section id="view-|<dialog |<nav id="tabbar"', rest)[0]


def _declarations(selector: str) -> dict[str, str]:
    """The declarations of every top-level ``selector { ... }`` block in styles.css."""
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


def test_one_tab_bar_outside_the_screens_with_the_five_tabs_in_order() -> None:
    assert HTML.count('id="tabbar"') == 1
    bar = HTML.split('<nav id="tabbar"')[1].split("</nav>")[0]
    positions = [bar.index(f'id="{tab}"') for tab in TAB_IDS]
    assert positions == sorted(positions), "Today, Log, Trends, Ask, More"
    for tab, key in zip(TAB_IDS, TAB_KEYS, strict=True):
        assert HTML.count(f'id="{tab}"') == 1, f"{tab} is on the page once, in the tab bar"
        assert re.search(rf'id="{tab}"[^>]*data-i18n="{key}"', bar), tab
    # Outside every screen: after the last one, so show() decides where it appears.
    assert HTML.index('<nav id="tabbar"') > HTML.index('<section id="view-import"')


@pytest.mark.parametrize("view", TAB_SCREENS)
def test_tab_screens_lost_their_own_buttons_and_back_links(view: str) -> None:
    section = _section(view)
    for gone in ("bottom-actions", 'id="log-back"', 'id="trends-back"', 'id="chat-back"'):
        assert gone not in section, f"{gone} is still on {view}"


def test_add_and_the_consultants_way_back_stay_on_the_screens() -> None:
    assert 'id="manual-btn"' in _section("view-main")
    # The where/how card still comes after the big button and Add, before the last-night card.
    main = _section("view-main")
    assert main.index('id="big-btn"') < main.index('id="manual-btn"') < main.index('id="tags-card"')
    for view in ("view-main", "view-log", "view-trends"):
        assert 'class="link families-open"' in _section(view), view
    # The consultant home has no tabs and keeps its own Add family button.
    assert "bottom-actions" in _section("view-clients")


def test_the_tab_bar_stays_at_the_bottom_above_the_home_bar() -> None:
    bar = _declarations(".tabbar")
    assert bar.get("position") == "fixed"
    assert bar.get("bottom") == "0"
    assert "env(safe-area-inset-bottom)" in bar.get("padding-bottom", "")
    # The toast is always above the tabs (it sits at the top too, but never under them).
    assert int(_declarations(".toast").get("z-index", "0")) > int(bar.get("z-index", "0"))
    # The tab screens leave room for the bar, so their last line isn't hidden under it.
    assert "--tabbar-h" in _declarations("body.has-tabs .view").get("padding-bottom", "")
    # The chat's send box sits on top of the bar, not behind it.
    assert "--tabbar-h" in _declarations("body.has-tabs .chat-footer").get("bottom", "")


def test_tab_labels_never_wrap() -> None:
    rules = _declarations(".tabbar button")
    assert rules.get("white-space") == "nowrap"
    assert rules.get("text-overflow") == "ellipsis"
    assert rules.get("overflow") == "hidden"
    assert rules.get("min-width") == "0"


@pytest.mark.parametrize("lang", ["en", "he"])
def test_tab_labels_are_short(lang: str) -> None:
    """Five tabs at 320 px leave about 60 px each: room for about 7 characters."""
    strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for key in TAB_KEYS:
        assert 0 < len(strings[key]) <= 7, f"{lang} {key}={strings[key]!r} is too long for 320 px"
