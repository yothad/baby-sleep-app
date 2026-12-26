"""The "Quiet night" start screens in the browser (#317, slice 10 of PRD 0002).

Every start screen (log in, forgot password, sign up, check your email, set a password, an
invitation pending / invalid, add your baby first and from More, can't reach the server, the
loading screen with "Try again") fits a 320 px and a 360 px phone in English and Hebrew:
the page is no wider than the phone, every control is at least 44 px tall and lies wholly
inside the screen (a control cut off at the edge, with the page width still fine, happened
twice this cycle). The fields are 52 px tall.

Before a baby is chosen, night mode follows the phone's clock: at 21:00 the sign-in screen is
red and amber only, at 12:00 black and violet. Day-colour checks pin a midday clock, so they
can't fail in the evening. Synthetic people only.
"""

from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import TZ, App, en, he, new_person
from tests.e2e.test_night_mode import COLOURS_JS, DAY_BG, NIGHT_BG

VIOLET = "rgb(169, 153, 238)"  # --accent by day
MIN_TAP = 44
FIELD_H = 52

# Controls on screen that are too short or not wholly inside the screen: [what, problem].
BAD_CONTROLS_JS = """(min) => {
  const out = [];
  const controls = "button, select, input:not([type=radio]), a.btn-primary, .segmented span, .link";
  for (const el of document.querySelectorAll(controls)) {
    if (!el.checkVisibility()) continue;
    const r = el.getBoundingClientRect();
    const who = el.tagName + "#" + el.id + "." + el.className + "[" + (el.name || "") + "]";
    if (r.height < min - 0.01) out.push([who, "height " + r.height]);
    const inside = r.left >= -0.5 && r.right <= innerWidth + 0.5;
    if (!inside) out.push([who, "x " + r.left + ".." + r.right]);
  }
  return out;
}"""

# Text fields on screen that aren't 52 px tall.
FIELD_HEIGHTS_JS = """(h) => [...document.querySelectorAll(".start input:not([type=radio])")]
  .filter((el) => el.checkVisibility())
  .map((el) => [el.name, el.getBoundingClientRect().height])
  .filter(([, got]) => Math.abs(got - h) > 0.5)"""


def _check(page: Page, where: str) -> None:
    """Nothing wider than the phone; every control finger-sized and wholly on screen."""
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth"), where
    assert page.evaluate(BAD_CONTROLS_JS, MIN_TAP) == [], where
    assert page.evaluate(FIELD_HEIGHTS_JS, FIELD_H) == [], where


def _only(page: Page, view: str, *shown: str) -> None:
    """Show one screen as app.js's show() does (for the two with no route a test can take:
    "set a password" comes from an email link, the loading screen's "Try again" after a
    minute), with the parts given in ``shown`` unhidden."""
    page.evaluate(
        """([view, shown]) => {
          for (const v of document.querySelectorAll(".view")) v.hidden = v.id !== view;
          for (const id of shown) document.getElementById(id).hidden = false;
        }""",
        [view, list(shown)],
    )


def _at(page: Page, hour: int) -> None:
    """The phone's clock at ``hour``:00 today, then the app brought to the front."""
    page.clock.set_system_time(datetime.now(TZ).replace(hour=hour, minute=0, second=0))
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_every_start_screen_fits(app: App, lang: str, width: int) -> None:
    page = app.open(lang=lang, width=width)
    expect(page.locator("#view-auth")).to_be_visible()
    _check(page, "log in")
    page.click("#tab-signup")
    expect(page.locator("#signup-type")).to_be_visible()
    _check(page, "sign up")
    page.click("#tab-login")
    page.click("#forgot-btn")
    expect(page.locator("#forgot-form")).to_be_visible()
    _check(page, "forgot password")
    page.fill("#forgot-form input[name=email]", "e2e.start.long.address@example.com")
    page.click("#forgot-form button[type=submit]")
    expect(page.locator("#view-check-email")).to_be_visible()
    _check(page, "check your email")

    _only(page, "view-reset", "reset-name")
    _check(page, "choose a password")
    _only(page, "view-loading", "loading-text", "loading-retry")
    _check(page, "loading, try again")

    # A parent signed in with no baby yet: Add your baby, with no way back.
    newcomer = app.auth.add(new_person("start"))
    page = app.open(newcomer, lang=lang, width=width)
    expect(page.locator("#view-add-baby")).to_be_visible()
    expect(page.locator("#add-baby-back")).to_be_hidden()
    _check(page, "add your baby")

    # A parent opens another family's invitation sent to another address: the longest text,
    # and no Join, since only the invited email may join (#478).
    family = app.new_family("Full Baby")
    inviter = app.new_family("Noa")
    invited = new_person("invited")
    sent = inviter.api.post(
        f"/api/babies/{inviter.baby_id}/invitations",
        json={
            "email": invited.email,
            "role": "consultant",
            "access_until": (datetime.now(TZ) + timedelta(days=30)).isoformat(),
        },
    )
    [token] = parse_qs(urlparse(sent["link"]).query)["invite"]
    page = app.open(family.parent, lang=lang, width=width, path=f"/?invite={token}")
    expect(page.locator("#view-invite")).to_be_visible()
    expect(page.locator("#invite-accept")).to_be_hidden()
    _check(page, "invitation for another email")
    page.click("#invite-decline")
    expect(page.locator("#view-main")).to_be_visible()

    # An invitation to the parent's own email (as a parent in the other family): Join and Not now.
    sent = inviter.api.post(
        f"/api/babies/{inviter.baby_id}/invitations",
        json={"email": family.parent.email, "role": "parent"},
    )
    [own] = parse_qs(urlparse(sent["link"]).query)["invite"]
    page = app.open(family.parent, lang=lang, width=width, path=f"/?invite={own}")
    expect(page.locator("#invite-accept")).to_be_visible()
    _check(page, "invitation")
    page.click("#invite-decline")
    expect(page.locator("#view-main")).to_be_visible()
    page.click("#tab-more")
    page.click("#more-add-baby")
    expect(page.locator("#add-baby-back")).to_be_visible()
    _check(page, "add a baby from More")

    # The same link once the invited person has accepted it: "already used", "Continue" only.
    taker = app.auth.add(invited)
    app.api(taker).post(f"/api/invitations/{token}/accept")
    page = app.open(family.parent, lang=lang, width=width, path=f"/?invite={token}")
    expect(page.locator("#view-invite")).to_be_visible()
    words = en if lang == "en" else he
    expect(page.locator("#invite-title")).to_have_text(words("invite.usedTitle"))
    expect(page.locator("#invite-accept")).to_be_hidden()
    expect(page.locator("#invite-decline")).to_have_text(words("common.continue"))
    _check(page, "used invitation")

    page.route("**/api/**", lambda route: route.abort())
    page.reload()
    expect(page.locator("#view-offline")).to_be_visible()
    _check(page, "can't reach the server")


def test_errors_show_under_their_form_in_the_danger_colour(app: App) -> None:
    page = app.open(clock=True)
    _at(page, 12)
    expect(page.locator("html")).not_to_have_attribute("data-theme", "night")
    page.fill("#login-form input[name=email]", "e2e.nobody@example.com")
    page.fill("#login-form input[name=password]", "not-the-password")
    page.click("#login-form button[type=submit]")
    error = page.locator("#login-error")
    expect(error).to_have_text(en("auth.err.wrongCredentials"))
    danger = page.evaluate(
        """() => {
          const probe = document.createElement("span");
          probe.style.color = "var(--danger)";
          document.body.append(probe);
          const colour = getComputedStyle(probe).color;
          probe.remove();
          return colour;
        }"""
    )
    expect(error).to_have_css("color", danger)
    form = page.locator("#login-form").bounding_box()
    box = error.bounding_box()
    assert (
        form
        and box
        and box["y"] >= form["y"]
        and box["y"] + box["height"] <= (form["y"] + form["height"] + 0.5)
    )


def test_sign_in_follows_the_phones_clock_before_a_baby(app: App) -> None:
    """Signed out there is no baby and no baby's timezone: the phone's clock decides."""
    page = app.open(clock=True)
    expect(page.locator("#view-auth")).to_be_visible()
    _at(page, 12)
    expect(page.locator("html")).not_to_have_attribute("data-theme", "night")
    expect(page.locator("body")).to_have_css("background-color", DAY_BG)
    expect(page.locator("#login-form button[type=submit]")).to_have_css("background-color", VIOLET)
    expect(page.locator("#tab-login")).to_have_css("border-bottom-color", VIOLET)

    _at(page, 21)
    expect(page.locator("html")).to_have_attribute("data-theme", "night")
    expect(page.locator("body")).to_have_css("background-color", NIGHT_BG)
    for where in ("log in", "sign up"):
        if where == "sign up":
            page.click("#tab-signup")
            expect(page.locator("#signup-type")).to_be_visible()
        rows = page.evaluate(COLOURS_JS)
        assert len(rows) > 15, where
        bad = [r for r in rows if not r[2] >= r[3] >= r[4]]
        assert bad == [], f"{where}: not red or amber: {bad[:5]}"


def test_the_language_switch_still_works(app: App) -> None:
    page = app.open()
    toggle = page.locator("#lang-toggle")
    box = toggle.bounding_box()
    assert box and box["height"] >= MIN_TAP
    toggle.click()
    expect(page.locator("html")).to_have_attribute("lang", "he")
    expect(page.locator("#tab-login")).to_have_text(he("auth.login"))
    expect(page.locator("#view-auth .start-tagline")).to_have_text(he("auth.tagline"))
    toggle.click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.locator("#tab-login")).to_have_text(en("auth.login"))


@pytest.mark.parametrize("lang", ["en", "he"])
def test_the_first_day_has_a_welcome_line(app: App, lang: str) -> None:
    """Today with no sleeps: "No sleep logged yet" and one short line under it; it goes away
    with the first sleep."""
    words = en if lang == "en" else he
    family = app.new_family()
    page = app.open(family.parent, lang=lang)
    expect(page.locator("#status-label")).to_have_text(words("main.noSleepYet"))
    expect(page.locator("#status-first")).to_have_text(words("main.firstDay"))
    expect(page.locator("#status-first")).to_be_visible()
    page.click("#big-btn")
    expect(page.locator("#big-btn")).to_have_class("big-btn sleeping")
    expect(page.locator("#status-first")).to_be_hidden()


def test_a_consultant_gets_no_first_day_line(app: App) -> None:
    """A consultant can't tap the button, so an empty log shows "No sleep logged yet" alone."""
    family = app.new_family()
    consultant = app.add_consultant(family)
    page = app.open(consultant)
    page.locator(f'.client[data-id="{family.baby_id}"]').click()  # from "My families"
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#status-label")).to_have_text(en("main.noSleepYet"))
    expect(page.locator("#status-first")).to_be_hidden()
