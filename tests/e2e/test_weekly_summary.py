"""The weekly summary page (#23) in a real browser: Log -> 🗓 Weekly summary, at 360 px.

Checked against the API for the same window: every cell of "This week" is the summary of
GET /stats?days=7, "Previous week" is GET /stats/weekly's (sleepstats.summarize over the 7
days before), the complete-day counts, the week's comments, the "Send by email" link (the
current members only), a sparse baby (no averages), Hebrew, print media (only the summary
is printed), and that a consultant whose access ended can't read it.
"""

from datetime import timedelta
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import NBSP, App, days_ago_at, en, fmt_dur, he, isolated

CONSULTANT = "qa.consultant@example.com"

ENDED = "qa.consultant.ended@example.com"


def _fmt_num(x: float) -> str:
    """fmtNum in app.js, in English: up to one decimal, no trailing ".0"."""
    return f"{x:.1f}".rstrip("0").rstrip(".")


def _cells(s: dict[str, Any]) -> dict[str, str]:
    """What the page should show for one week's summary (enough complete days)."""
    naps = en("card.napsValue", n=_fmt_num(s["naps_mean"]), dur=fmt_dur(s["nap_total_mean_min"]))
    return {
        "bedtime": s["bedtime_median"][:5],
        "wake_time": s["wake_median"][:5],
        "night_sleep": fmt_dur(s["night_sleep_mean_min"]),
        "wakings": _fmt_num(s["wakings_mean"]),
        "naps": naps,
        "longest": fmt_dur(s["longest_stretch_median_min"]),
        "complete": en("weekly.completeValue", n=s["complete_days"], days=7),
    }


def _row(page: Page, key: str) -> list[str]:
    return page.locator(f'#weekly-rows tr[data-row="{key}"] td').all_inner_texts()


def _open_weekly_as_consultant(
    app: App,
    baby_id: str,
    lang: str = "en",
    phone: bool = False,
    clock: bool = False,
    init_script: str = "",
) -> Page:
    page = app.open(app.auth.people[CONSULTANT], lang=lang, phone=phone, clock=clock)
    if init_script:
        page.add_init_script(init_script)
        page.reload()
        page.wait_for_selector("#view-loading", state="hidden")
    page.locator(f'.client[data-id="{baby_id}"]').click()
    page.click("#tab-more")  # a consultant lands on Today (#309); the summary is on More (#310)
    expect(page.locator("#view-more")).to_be_visible()
    page.click("#weekly-btn")
    expect(page.locator("#view-summary")).to_be_visible()
    expect(page.locator("#weekly")).to_be_visible()
    return page


def test_summary_matches_the_stats_api(app: App, qa_seed: dict[str, Any]) -> None:
    baby = qa_seed["babies"]["full"]
    api = app.api(app.auth.people[CONSULTANT])
    s7 = api.get(f"/api/babies/{baby}/stats", params={"days": 7})["summary"]
    weekly = api.get(f"/api/babies/{baby}/stats/weekly")
    assert weekly["this_week"] == s7, "the API's week is the 7-day summary"
    assert s7["complete_days"] >= 3 and weekly["previous_week"]["complete_days"] >= 3

    # A comment on one of this week's sleeps, posted by a parent.
    parent = app.auth.people[qa_seed["people"]["parent1"]["email"]]
    sleeps = app.api(parent).sleeps(baby)
    in_week = next(
        x for x in sleeps if s7["start"] <= x["sleep_day"] <= s7["end"] and x["end_at"] is not None
    )
    app.api(parent).post(
        f"/api/babies/{baby}/comments",
        json={"body": "Weekly summary e2e note", "sleep_session_id": in_week["id"]},
    )

    page = _open_weekly_as_consultant(app, baby)
    this_week, previous = _cells(s7), _cells(weekly["previous_week"])
    for key in this_week:
        assert _row(page, key) == [this_week[key], previous[key]], key
    expect(page.locator("#weekly-sparse")).to_be_hidden()
    expect(page.locator("#weekly-heading")).to_contain_text("Full Baby")
    expect(page.locator("#weekly-comments")).to_contain_text("Weekly summary e2e note")
    # The "vs last week" block is the card's own (#34).
    expect(page.locator("#weekly-changes h5")).to_have_text(en("week.vs.previous_week"))

    # Send by email: the phone's mail app, to the current members other than the sender.
    members = api.get(f"/api/babies/{baby}/members")["members"]
    want_to = sorted(m["email"] for m in members if m["has_access"] and not m["is_me"])
    assert ENDED not in want_to and CONSULTANT not in want_to and len(want_to) == 2
    href = page.locator("#weekly-email").get_attribute("href") or ""
    parts = urlsplit(href)
    assert parts.scheme == "mailto"
    assert sorted(unquote(parts.path).split(",")) == want_to
    body = unquote(parts.query.split("body=", 1)[1])
    bed_line = en(
        "weekly.textLine",
        label=en("card.bedtime"),
        current=this_week["bedtime"],
        previous=previous["bedtime"],
    )
    assert bed_line in body.split("\r\n")
    assert "Weekly summary e2e note" in body
    assert len(href) <= 1900

    page.click("#weekly-back")
    expect(page.locator("#view-more")).to_be_visible()  # opened from More (#310)
    assert not app.page_errors, app.page_errors


# The printed summary's elements drawn in a colour that isn't black, white or grey (text, and
# the hairlines that are drawn): [what, property, value].
PRINT_COLOURS_JS = """() => {
  const out = [];
  for (const el of document.querySelectorAll("#weekly, #weekly *")) {
    if (!el.checkVisibility()) continue;
    const cs = getComputedStyle(el);
    const props = ["color"];
    if (parseFloat(cs.borderTopWidth) > 0) props.push("borderTopColor");
    if (parseFloat(cs.borderBottomWidth) > 0) props.push("borderBottomColor");
    for (const prop of props) {
      const m = /rgba?\\((\\d+), (\\d+), (\\d+)/.exec(cs[prop]);
      const grey = m && m[1] === m[2] && m[2] === m[3];
      if (m && !grey) out.push([el.tagName + "." + el.className, prop, cs[prop]]);
    }
  }
  return out;
}"""


@pytest.mark.parametrize("hour", [12, 21])
def test_print_shows_only_the_summary(app: App, qa_seed: dict[str, Any], hour: int) -> None:
    """Black on white with no buttons or top bar, by day and at night: night mode (#305)
    never reaches the paper (#316)."""
    page = _open_weekly_as_consultant(app, qa_seed["babies"]["full"], clock=True)
    page.clock.set_system_time(days_ago_at(0, hour))
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    theme = page.locator("html")
    if hour == 21:
        expect(theme).to_have_attribute("data-theme", "night")
    else:
        expect(theme).not_to_have_attribute("data-theme", "night")
    page.emulate_media(media="print")
    expect(page.locator("#weekly")).to_be_visible()
    expect(page.locator("#view-summary .topbar")).to_be_hidden()
    expect(page.locator("#weekly-actions")).to_be_hidden()
    bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert bg == "rgb(255, 255, 255)"
    for cell in page.locator("#weekly-rows td").all():
        assert cell.evaluate("el => getComputedStyle(el).color") == "rgb(0, 0, 0)"
    # Nothing on the paper keeps a screen colour: text and hairlines are black or grey.
    coloured = page.evaluate(PRINT_COLOURS_JS)
    assert coloured == [], coloured[:5]


def _email_body(page: Page) -> tuple[str, list[str]]:
    href = page.locator("#weekly-email").get_attribute("href") or ""
    return href, unquote(urlsplit(href).query.split("body=", 1)[1]).split("\r\n")


def test_summary_in_hebrew_on_a_phone(app: App, qa_seed: dict[str, Any]) -> None:
    page = _open_weekly_as_consultant(app, qa_seed["babies"]["full"], lang="he", phone=True)
    assert page.evaluate("matchMedia('(pointer: coarse)').matches")
    assert page.evaluate("document.documentElement.dir") == "rtl"
    expect(page.locator("#view-summary .topbar-title")).to_have_text("סיכום שבועי")
    expect(page.locator("#weekly-email")).to_have_text(he("weekly.email"))  # a line icon, no ✉
    # Nothing wider than the phone at 360 px.
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    # The Hebrew email has the whole table, "vs last week" and the comments heading: each
    # Hebrew letter takes 6 characters of the encoded link, which once cut it after 4 rows.
    href, body = _email_body(page)
    assert len(href) <= 8000
    rows = page.locator("#weekly-rows tr")
    assert rows.count() == 7
    for i in range(7):
        label = rows.nth(i).locator("th").inner_text()
        cur, prev = rows.nth(i).locator("td").all_inner_texts()
        line = he("weekly.textLine", label=label, current=cur, previous=prev)
        # The page keeps each duration whole with no-break spaces (#78); the email has plain ones.
        assert line.replace(NBSP, " ") in body, label
    assert he("week.vs.previous_week") in body
    assert he("weekly.comments") in body
    assert he("weekly.shortened") not in body
    assert not app.page_errors, app.page_errors


# A share sheet that keeps what it was given, so the test can read the shared text.
CAPTURE_SHARE = "navigator.share = (d) => { window.__shared = d; return Promise.resolve(); };"
# isolate()'s marks (FSI, PDI): on the page around typed names, never in the email.
ISOLATE_MARKS = str.maketrans("", "", "\u2068\u2069")


def _text_from_the_page(page: Page, word: Any) -> str:
    """The summary as text, built from what the page shows in the order and format the
    email always had (summary.js summaryParts: title, range, a line per row, the sparse
    note, then "vs last week" and the comments after a blank line). The page's durations
    have no-break spaces (#78); the email and share text have plain spaces, as before."""
    plain = lambda s: s.translate(ISOLATE_MARKS)  # noqa: E731 - a one-line helper
    lines = [word("weekly.heading", baby="Full Baby"), page.inner_text("#weekly-range"), ""]
    for row in page.locator("#weekly-rows tr").all():
        cur, prev = row.locator("td").all_inner_texts()
        label = row.locator("th").inner_text()
        lines.append(word("weekly.textLine", label=label, current=cur, previous=prev))
    if page.locator("#weekly-sparse").is_visible():
        lines.append(page.inner_text("#weekly-sparse"))
    changes = page.locator("#weekly-changes li").all_inner_texts()
    if changes:
        lines += ["", word("week.vs.previous_week"), *(f"- {c}" for c in changes)]
    lines += ["", word("weekly.comments")]
    for item in page.locator("#weekly-comments li").all():
        if "dash-note" in (item.get_attribute("class") or ""):
            lines.append(item.inner_text())  # "No comments this week." or "…and n more"
        else:
            meta = plain(item.locator(".weekly-comment-meta").inner_text())
            lines.append(f"{meta}: {item.locator('.weekly-comment-body').inner_text()}")
    return "\n".join(lines).replace(NBSP, " ")


@pytest.mark.parametrize("lang", ["en", "he"])
def test_email_and_share_text_are_unchanged(app: App, qa_seed: dict[str, Any], lang: str) -> None:
    """The restyle (#316) changes only the look: the share text and the email body (on a
    phone, where nothing is shortened) are the page's table, "vs last week" and comments in
    the email's own format, line for line, and the subject is as before."""
    word = en if lang == "en" else he
    page = _open_weekly_as_consultant(
        app, qa_seed["babies"]["full"], lang=lang, phone=True, init_script=CAPTURE_SHARE
    )
    expect(page.locator("#weekly-changes li").first).to_be_visible()
    want = _text_from_the_page(page, word)

    page.click("#weekly-share")
    shared = page.evaluate("window.__shared")
    assert shared["text"] == want
    # The subject: "{baby}: sleep summary {range}", the plain name (no isolate marks).
    assert shared["title"].startswith(word("weekly.subject", baby="Full Baby", range=""))

    href, body = _email_body(page)
    assert word("weekly.shortened") not in body
    assert "\n".join(body) == want
    assert unquote(urlsplit(href).query.split("&body=", 1)[0]) == f"subject={shared['title']}"
    assert not app.page_errors, app.page_errors


def test_typed_text_keeps_its_direction_in_hebrew(app: App, qa_seed: dict[str, Any]) -> None:
    """The right-to-left rule of #254 on this page: the baby's and the author's names inside
    a Hebrew sentence go through isolate() (FSI/PDI), and a comment, a block of typed text,
    has dir="auto", so an English comment reads left to right."""
    baby = qa_seed["babies"]["full"]
    parent = app.auth.people[qa_seed["people"]["parent1"]["email"]]
    week = app.api(parent).get(f"/api/babies/{baby}/stats/weekly")["this_week"]
    in_week = next(
        x
        for x in app.api(parent).sleeps(baby)
        if week["start"] <= x["sleep_day"] <= week["end"] and x["end_at"] is not None
    )
    text = "Try the white noise again tonight."
    app.api(parent).post(
        f"/api/babies/{baby}/comments", json={"body": text, "sleep_session_id": in_week["id"]}
    )
    author = next(
        c["author_name"]
        for c in app.api(parent).get(f"/api/babies/{baby}/stats/weekly")["comments"]
        if c["body"] == text
    )

    page = _open_weekly_as_consultant(app, baby, lang="he", phone=True)
    expect(page.locator("#weekly-heading")).to_have_text(
        he("weekly.heading", baby=isolated("Full Baby"))
    )
    item = page.locator("#weekly-comments li").filter(has_text=text)
    expect(item.locator(".weekly-comment-meta")).to_contain_text(isolated(author))
    body = item.locator(".weekly-comment-body")
    expect(body).to_have_attribute("dir", "auto")
    assert body.evaluate("el => getComputedStyle(el).direction") == "ltr"
    assert not app.page_errors, app.page_errors


def test_hebrew_email_on_a_desktop_opens_with_one_line(app: App, qa_seed: dict[str, Any]) -> None:
    """A desktop (no touch): mailto: links over about 2,000 characters may do nothing on
    Windows, and the Hebrew table alone is longer, so the email opens to the same people
    with one line pointing to Print / save as PDF, and the page itself is whole."""
    page = _open_weekly_as_consultant(app, qa_seed["babies"]["full"], lang="he")
    assert not page.evaluate("matchMedia('(pointer: coarse)').matches")
    href, body = _email_body(page)
    assert len(href) <= 1800
    assert body == [he("weekly.tooLongForLink")]
    assert urlsplit(href).path.count("@") == 2  # the two parents
    expect(page.locator("#weekly-rows tr")).to_have_count(7)
    assert not app.page_errors, app.page_errors


def test_page_still_draws_when_the_email_link_fails(app: App, qa_seed: dict[str, Any]) -> None:
    """Building the email link throws (here: reading the phone check fails): the page still
    shows, and the button opens an email to the same people with the subject only."""
    page = app.open(app.auth.people[CONSULTANT])
    page.add_init_script(
        "Object.defineProperty(navigator, 'userAgentData', "
        "{ get() { throw new Error('test: no userAgentData'); } });"
    )
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]').click()
    page.click("#tab-more")
    page.click("#weekly-btn")
    expect(page.locator("#weekly")).to_be_visible()
    expect(page.locator("#weekly-rows tr")).to_have_count(7)
    href = page.locator("#weekly-email").get_attribute("href") or ""
    parts = urlsplit(href)
    assert parts.scheme == "mailto" and parts.path.count("@") == 2
    assert parts.query.startswith("subject=") and "body=" not in parts.query


def test_sparse_week_shows_no_averages(app: App) -> None:
    """Two nights logged: "1 of 7", dashes instead of averages, and a note why. The nights
    are 5-6 days old, older than the main screen's "No night sleep logged" question looks
    back (services/prompts.py), so no question covers the Log button."""
    family = app.new_family("Sparse Summary Baby")
    for d in (6, 5):
        bed = days_ago_at(d, 19, 30)
        family.api.add_sleep(family.baby_id, bed, bed + timedelta(hours=11))
    page = app.open(family.parent)
    page.click("#tab-more")
    page.click("#weekly-btn")
    expect(page.locator("#weekly")).to_be_visible()
    s7 = family.api.get(f"/api/babies/{family.baby_id}/stats", params={"days": 7})["summary"]
    assert s7["complete_days"] < 3
    assert _row(page, "bedtime") == ["–", "–"]
    assert _row(page, "complete")[0] == en("weekly.completeValue", n=s7["complete_days"], days=7)
    expect(page.locator("#weekly-sparse")).to_have_text(en("weekly.sparse", min=3))
    # As on the main-screen card: this week is too thin to compare (not "Last week: …").
    expect(page.locator("#weekly-changes .dash-note")).to_have_text(en("week.tooFewAlone"))
    expect(page.locator("#weekly-comments")).to_have_text(en("weekly.noComments"))


def test_no_completed_night_yet(app: App) -> None:
    family = app.new_family("Empty Summary Baby")
    page = app.open(family.parent)
    page.click("#tab-more")
    page.click("#weekly-btn")
    expect(page.locator("#weekly-note")).to_have_text(en("weekly.noData"))
    expect(page.locator("#weekly")).to_be_hidden()
    expect(page.locator("#weekly-actions")).to_be_hidden()


def test_ended_consultant_and_outsider_get_404(app: App, qa_seed: dict[str, Any]) -> None:
    baby = qa_seed["babies"]["full"]
    ended = app.api(app.auth.people[ENDED]).client.get(f"/api/babies/{baby}/stats/weekly")
    assert ended.status_code == 404, ended.text
    outsider = app.new_family("Outsider Baby")
    r = outsider.api.client.get(f"/api/babies/{baby}/stats/weekly")
    assert r.status_code == 404, r.text
