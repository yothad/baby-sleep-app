"""A duration never breaks inside at 360 px (#78), in English and in Hebrew.

"3h 26m" split as "3h" over "26m" is easy to misread. QA saw it on the main-screen card's
typical naps line ("7-day median 3 · 3h 26m"), on the consultant's view of the same card, and
on Trends' "Sleep per day" range line ("... 12h" over "00m-16h 00m"). fmtDur() in app.js keeps
every duration in one piece (no-break spaces), so each of these lines may wrap only before
or after a whole duration.

How it's checked: every duration in the text of the line (found by the shape of ``dur.hm``
in the page's language, with either kind of space) is measured with a DOM Range; its boxes
must all sit on one line. The card is on a new family with ten fake days (the QA families
are shared by other tests), the Trends line on the QA Full Baby (it has an age, so a range).
Synthetic data only.
"""

import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, Person, assert_fits, en, he, new_person
from tests.live_server import LiveServer

CONSULTANT = "qa.consultant@example.com"
LANGS = ["en", "he"]
WIDTH = 360
# Whole-hour zones about 3 hours apart around the world (see _afternoon_zone).
AFTERNOON_CANDIDATES = [
    "Pacific/Honolulu",
    "America/Los_Angeles",
    "America/New_York",
    "America/Sao_Paulo",
    "Europe/London",
    "Asia/Jerusalem",
    "Asia/Dubai",
    "Asia/Bangkok",
    "Asia/Tokyo",
    "Australia/Brisbane",
    "Pacific/Auckland",
]

# Every duration inside the elements matching `sel` that takes more than one line:
# [the duration's text, how many lines]. `pattern` is a regular expression's source.
BROKEN_DURATIONS_JS = """([sel, pattern]) => {
  const out = [];
  for (const el of document.querySelectorAll(sel)) {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      for (const m of node.data.matchAll(new RegExp(pattern, "g"))) {
        const r = document.createRange();
        r.setStart(node, m.index);
        r.setEnd(node, m.index + m[0].length);
        const lines = new Set([...r.getClientRects()].map((b) => Math.round(b.top))).size;
        if (lines > 1) out.push([m[0], lines]);
      }
    }
  }
  return out;
}"""
# How many durations the elements matching `sel` show (so the check can't pass on nothing).
COUNT_DURATIONS_JS = """([sel, pattern]) => [...document.querySelectorAll(sel)]
  .reduce((n, el) => n + [...el.textContent.matchAll(new RegExp(pattern, "g"))].length, 0)"""


def _duration_pattern(lang: str) -> str:
    """A regular expression for an "hours and minutes" duration in ``lang``, built from its
    ``dur.hm`` ("{h}h {m}m" in English): any space in it may be a normal or a no-break
    space, so the same pattern finds the duration before and after the fix."""
    template = (he if lang == "he" else en)("dur.hm", h="{h}", m="{m}")

    def word(text: str) -> str:
        return re.escape(text).replace(r"\{h\}", r"\d+").replace(r"\{m\}", r"\d+")

    return "[ \u00a0]".join(word(w) for w in template.split(" "))


def _assert_whole(page: Page, sel: str, lang: str) -> None:
    """Every duration in ``sel`` sits on one line, and there is at least one."""
    pattern = _duration_pattern(lang)
    assert page.evaluate(COUNT_DURATIONS_JS, [sel, pattern]) > 0, f"no duration in {sel}"
    broken = page.evaluate(BROKEN_DURATIONS_JS, [sel, pattern])
    assert broken == [], f"{sel}: {broken}"


def _afternoon_zone() -> ZoneInfo:
    """A timezone where it is now between 14:00 and 20:00. The card's "Today so far" part
    (with the typical naps line) needs a nap in the current sleep day that is already over;
    a baby in this zone can have one at 12:00, so the test runs the same at any hour. The
    zones are at most 3 hours apart, so one of them is always in the 6-hour window."""
    for name in AFTERNOON_CANDIDATES:
        zone = ZoneInfo(name)
        if 14 <= datetime.now(zone).hour < 20:
            return zone
    raise AssertionError("no candidate zone is in the afternoon")


def _card_family(app: App, server: LiveServer) -> tuple[Family, Person]:
    """A new family with ten fake days up to last night (enough complete days for the
    card's "7-day median" lines), one nap today from 12:00 to 13:00 on the baby's clock,
    and a consultant on it."""
    zone = _afternoon_zone()
    parent = app.auth.add(new_person("parent"))
    api = app.api(parent)
    api.get("/api/me")  # the first call creates the account
    baby = api.post("/api/babies", json={"name": "Wrap Baby", "timezone": str(zone)})
    family = Family(parent, baby["id"], "Wrap Baby", api)
    server.run_cli("add-fake-days", "--days", "10", "--email", parent.email, "--seed", "7")
    noon = datetime.now(zone).replace(hour=12, minute=0, second=0, microsecond=0)
    api.add_sleep(family.baby_id, noon, noon + timedelta(hours=1))
    family.skip_log_questions()
    return family, app.add_consultant(family)


def _check_card(page: Page, lang: str) -> None:
    """The card's numbers (on Trends since #311): every duration whole, the card inside the
    screen."""
    page.click("#trends-btn")
    expect(page.locator("#dash-main .dash-today .typical").first).to_be_visible()
    _assert_whole(page, "#dash-main", lang)
    assert_fits(page, "#dash-main", "the sleep card")


@pytest.mark.parametrize("lang", LANGS)
def test_card_durations_stay_whole(app: App, server: LiveServer, lang: str) -> None:
    family, consultant = _card_family(app, server)

    page = app.open(family.parent, width=WIDTH, lang=lang)
    _check_card(page, lang)

    # The consultant's view of the same card.
    page = app.open(consultant, width=WIDTH, lang=lang)
    page.locator(f'.client[data-id="{family.baby_id}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    _check_card(page, lang)


@pytest.mark.parametrize("lang", LANGS)
def test_trends_range_line_stays_whole(app: App, qa_seed: dict[str, Any], lang: str) -> None:
    page = app.open(app.auth.people[CONSULTANT], width=WIDTH, lang=lang)
    page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    page.click("#trends-btn")
    expect(page.locator('.trend-card[data-chart="sleep"] .trend-band')).to_be_visible()

    _assert_whole(page, '.trend-card[data-chart="sleep"] .trend-band', lang)
    _assert_whole(page, "#view-trends", lang)
    assert_fits(page, "#view-trends", "the trends screen")
