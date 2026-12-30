"""The invite form and "Add a family" word the server's refusals in the app's language (#360).

Four refusals of a new invitation (your own email, already a member, no parent or consultant
seat left, too many invitations in an hour) used to show the server's English text, in Hebrew
too. The server now answers each with a fixed ``code`` (and the rate limit with its minutes as
a number), and the app shows its own words for it: under the invite form, as a parent and as
a consultant, and after the email in "Add a family"'s "added, but…" toast. A refusal with no
code, or a code this app doesn't know, still shows the server's text. At 360 px in English and
Hebrew the longest one fits the invite sheet. Synthetic data only.

Some refusals can't be reached through the form on purpose (it hides a full role's card, and
the hourly limit is 10), so those answers are played by the test (``page.route``); the two the
form can reach (own email, already a member) go to the real server.
"""

from collections.abc import Callable
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import App, Family, assert_fits, en, he, new_person
from tests.e2e.test_family import open_invite

LANGS = ["en", "he"]
SOMEONE = "e2e.someone@example.com"

# (status, the server's English detail, code, minutes or None, the app's key)
PLAYED = [
    (422, "That's your own email", "invite_own_email", None, "family.err.ownEmail"),
    (
        409,
        "This person is already part of this family",
        "invite_already_member",
        None,
        "family.err.alreadyMember",
    ),
    (
        409,
        "This family already has two parents (or a pending invite for one)",
        "invite_parents_full",
        None,
        "family.err.parentsFull",
    ),
    (
        409,
        "This family already has an active consultant (or a pending invite for one)",
        "invite_consultant_full",
        None,
        "family.err.consultantFull",
    ),
]


def _text(lang: str) -> Callable[..., str]:
    return en if lang == "en" else he


def _rate_text(lang: str, minutes: int) -> str:
    """The rate-limit words for ``minutes``: the ".one" form for 1 (both languages have one),
    else the plain key with the number (Hebrew's "two" form falls back to it too)."""
    word = _text(lang)
    return (
        word("family.err.rateLimited.one")
        if minutes == 1
        else word("family.err.rateLimited", n=minutes)
    )


def _play(page: Page, answer: dict[str, Any]) -> None:
    """Answer every POST of a new invitation with ``answer`` ({"status": …, "json": …});
    change ``answer`` in place to play the next refusal. Other requests go to the server."""

    def handle(route: Route) -> None:
        if route.request.method != "POST":
            route.continue_()
            return
        route.fulfill(status=answer["status"], json=answer["json"])

    page.route("**/api/babies/*/invitations", handle)


def _send(page: Page, email: str) -> None:
    page.fill("#invite-form input[name=email]", email)
    page.click("#invite-form button[type=submit]")


def _open_as(app: App, family: Family, role: str, lang: str, card: str = "parent") -> Page:
    """The family's invite sheet, on ``card``'s role, as the parent or as its consultant."""
    if role == "parent":
        page = app.open(family.parent, width=360, lang=lang)
    else:
        consultant = app.add_consultant(family)
        page = app.open(consultant, width=360, lang=lang)
        page.locator("#client-list .client").first.click()
    open_invite(page, card)
    return page


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("role", ["parent", "consultant"])
def test_each_coded_refusal_shows_the_apps_words(app: App, role: str, lang: str) -> None:
    family = app.new_family()
    page = _open_as(app, family, role, lang)
    error = page.locator("#invite-send-error")
    answer: dict[str, Any] = {}
    _play(page, answer)

    for status, detail, code, _, key in PLAYED:
        answer.update(status=status, json={"detail": detail, "code": code})
        _send(page, SOMEONE)
        expect(error).to_have_text(_text(lang)(key))
        assert_fits(page, error, f"{role}, {lang}, {code}")
        assert_fits(page, "#invite-form button[type=submit]", f"{role}, {lang}, {code}")

    for minutes in (1, 2, 7):
        detail = f"Too many invitations. Try again in {minutes} min."
        answer.update(
            status=429,
            json={"detail": detail, "code": "invite_rate_limited", "retry_after_minutes": minutes},
        )
        _send(page, SOMEONE)
        expect(error).to_have_text(_rate_text(lang, minutes))
        assert_fits(page, error, f"{role}, {lang}, rate limit {minutes} min")
    expect(page.locator("#invite-result")).to_be_hidden()


@pytest.mark.parametrize("lang", LANGS)
def test_refusals_from_the_real_server(app: App, lang: str) -> None:
    """Own email and already a member, through the real API: the code reaches the screen."""
    family = app.new_family()
    partner = app.auth.add(new_person("partner"))
    app.join(family, partner, "parent")
    # The partner's seat is taken, so the form offers the consultant card only; the email
    # is checked before the seat, so the refusals are the same.
    page = _open_as(app, family, "parent", lang, card="consultant")
    error = page.locator("#invite-send-error")

    _send(page, family.parent.email)
    expect(error).to_have_text(_text(lang)("family.err.ownEmail"))
    _send(page, partner.email)
    expect(error).to_have_text(_text(lang)("family.err.alreadyMember"))
    assert_fits(page, error, f"{lang}, already a member")


def test_no_code_or_an_unknown_code_keeps_the_servers_text(app: App) -> None:
    """An older server (no code) or a newer one (a code this app doesn't know): the server's
    text, never a blank error."""
    family = app.new_family()
    page = _open_as(app, family, "parent", "he")
    error = page.locator("#invite-send-error")
    answer: dict[str, Any] = {}
    _play(page, answer)

    answer.update(status=409, json={"detail": "Server says no"})
    _send(page, SOMEONE)
    expect(error).to_have_text("Server says no")
    answer.update(status=409, json={"detail": "Something new", "code": "invite_brand_new"})
    _send(page, SOMEONE)
    expect(error).to_have_text("Something new")
    # A rate limit without its minutes: the server's text, not "in undefined minutes".
    answer.update(status=429, json={"detail": "Too many", "code": "invite_rate_limited"})
    _send(page, SOMEONE)
    expect(error).to_have_text("Too many")


@pytest.mark.parametrize("lang", LANGS)
def test_add_a_family_toast_translates_the_refusal(app: App, lang: str) -> None:
    """A consultant adds a family with their own email as a parent's: the family is added,
    and the toast names the email and the refusal in the page's language."""
    consultant = app.auth.add(new_person("adder", "consultant"))
    page = app.open(consultant, width=360, lang=lang)
    page.click("#add-family-btn")
    expect(page.locator("#view-add-family")).to_be_visible()
    page.fill("#add-family-form input[name=name]", "Toast Baby")
    page.fill("#add-family-form input[name=parent1]", consultant.email)
    page.click("#add-family-form button[type=submit]")

    word = _text(lang)
    # The address is isolated left-to-right (LRI ... PDI), so it reads in order in Hebrew.
    refusal = f"\u2066{consultant.email}\u2069: {word('family.err.ownEmail')}"
    expect(page.locator("#toast")).to_have_text(word("addFamily.addedBut", errors=refusal))
    if lang == "he":  # no English sentence left in Hebrew
        assert "That's your own email" not in (page.locator("#toast").text_content() or "")


@pytest.mark.parametrize("lang", LANGS)
def test_add_a_family_toast_with_two_refusals_reads_cleanly(app: App, lang: str) -> None:
    """Two refusals at once (#548): parent 1 is the consultant's own email (the real server
    refuses it), parent 2 is rate-limited (played). The toast joins them with one space, never
    ".;", each address isolated left-to-right, and the whole toast lies inside a 360 px screen."""
    consultant = app.auth.add(new_person("adder2", "consultant"))
    page = app.open(consultant, width=360, lang=lang)

    def limited(route: Route) -> None:
        body = route.request.post_data_json or {}
        if route.request.method == "POST" and body.get("email") == SOMEONE:
            route.fulfill(
                status=429,
                json={
                    "detail": "Too many invitations. Try again in 7 min.",
                    "code": "invite_rate_limited",
                    "retry_after_minutes": 7,
                },
            )
        else:
            route.continue_()

    page.route("**/api/babies/*/invitations", limited)
    page.click("#add-family-btn")
    expect(page.locator("#view-add-family")).to_be_visible()
    page.fill("#add-family-form input[name=name]", "Two Refusals Baby")
    page.fill("#add-family-form input[name=parent1]", consultant.email)
    page.fill("#add-family-form input[name=parent2]", SOMEONE)
    page.click("#add-family-form button[type=submit]")

    word = _text(lang)
    refusals = (
        f"\u2066{consultant.email}\u2069: {word('family.err.ownEmail')}"
        f" \u2066{SOMEONE}\u2069: {_rate_text(lang, 7)}"
    )
    toast = page.locator("#toast")
    expect(toast).to_have_text(word("addFamily.addedBut", errors=refusals))
    assert ";" not in (toast.text_content() or "")
    assert_fits(page, toast, f"{lang}, two refusals")
