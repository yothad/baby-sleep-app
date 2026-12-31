"""Log out with taps still waiting on the phone (#261), in a real browser at 360 px.

A parent taps SLEEP and WAKE UP with the server unreachable (every ``/api`` request aborted,
as on a phone with no signal), so both taps wait on the phone. Log out (More → Account) then
asks first: "2 taps haven't synced yet and will be deleted from this phone". Cancel keeps
everything; **Log out anyway** deletes that parent's waiting taps and not-saved list, and
only theirs: the other parent's waiting tap on the same phone stays as it was and syncs when
they sign in. A forced sign-out keeps the taps (tests/js/session_refresh.test.cjs); the
question's logic is tested in node (tests/js/tap_time_retry.test.cjs).

Log out also deletes the rest of that person from the phone (#363): an invitation they opened
and didn't accept, the last baby chosen, and their babies' last sleep tags and hidden invite
card. The next person signing in on the phone isn't offered that invitation; their own items
and the phone's settings stay. Leaving a baby deletes that baby's tags and invite card at once,
since a later Log out no longer sees it.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import (
    PASSWORD,
    SESSION_KEY,
    App,
    Person,
    assert_fits,
    en,
    he,
    keep_tap_offline,
    new_person,
)

API = "**/api/**"
# Waiting taps sync behind the backoff (SYNC_RETRY_MS in tuning.js): a generous wait for that.
SYNC_MS = 15_000


def _stored(page: Page, key: str) -> list[dict[str, Any]]:
    """A list the phone keeps in localStorage (the queue, the not-saved list), or []."""
    raw = page.evaluate(f"localStorage.getItem('{key}') || '[]'")
    items: list[dict[str, Any]] = json.loads(raw)
    return items


def _open_log_out(page: Page) -> None:
    page.click("#tab-more")
    page.click("#more-account")
    page.click("#logout-btn")


def _sign_in(page: Page, person: Person) -> None:
    page.fill("#login-form input[name=email]", person.email)
    page.fill("#login-form input[name=password]", PASSWORD)
    page.click("#login-form button[type=submit]")


@pytest.mark.parametrize("lang", ["en", "he"])
def test_log_out_offline_with_taps_waiting_asks_then_clears_only_that_parents_taps(
    app: App, lang: str
) -> None:
    text = en if lang == "en" else he
    family = app.new_family()
    dad = app.auth.add(new_person("dad"))
    dad_api = app.join(family, dad, "parent")
    # The fake clock, so the tap's retry and last look (about 5 s) needn't pass in real time.
    page = app.open(family.parent, lang=lang, clock=True)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    # Dad's SLEEP from an earlier session on this phone, still waiting, and a tap of his the
    # server refused (the not-saved list): neither may be touched by mom's Log out.
    dad_at = (datetime.now(UTC) - timedelta(hours=2)).isoformat(timespec="milliseconds")
    dad_id = dad_api.get("/api/me")["id"]
    page.evaluate(
        """([id, baby, at]) => {
          localStorage.setItem("tapQueue", JSON.stringify([{ id: "dad-1", userId: id, babyId: baby,
            isSleeping: false, at, atLimit: false, sleepId: null, queuedAt: at }]));
          localStorage.setItem("droppedTaps", JSON.stringify([{ userId: id, babyId: baby,
            isSleeping: true, at, kind: "refused" }]));
        }""",
        [dad_id, family.baby_id, dad_at],
    )
    dads = {k: page.evaluate(f"localStorage.getItem('{k}')") for k in ("tapQueue", "droppedTaps")}

    page.route(API, lambda route: route.abort())  # no signal from here on
    big.click()  # SLEEP: tried, retried, then kept on the phone
    keep_tap_offline(page, text("sync.queued"))
    expect(page.locator("#toast")).to_have_text(text("sync.queued"))
    big.click()  # WAKE UP: straight into the queue
    expect(page.locator("#sync-status")).to_have_text(text("sync.waiting", n=2))
    mom_id = family.api.get("/api/me")["id"]
    assert [i["userId"] for i in _stored(page, "tapQueue")] == [dad_id, mom_id, mom_id]

    # Log out asks first; Cancel keeps everything, still signed in.
    _open_log_out(page)
    sheet = page.locator("#logout-dialog")
    expect(sheet).to_be_visible()
    expect(page.locator("#logout-waiting")).to_have_text(text("logout.waiting", n=2))
    for sel in ("#logout-cancel", "#logout-anyway", "#logout-close"):
        assert_fits(page, sel, "the Log out question")
        box = page.locator(sel).bounding_box()
        assert box and box["height"] >= 44 and box["width"] >= 44, (sel, box)
    page.click("#logout-cancel")
    expect(sheet).to_be_hidden()
    expect(page.locator("#view-more")).to_be_visible()  # still signed in, where it was
    assert len(_stored(page, "tapQueue")) == 3

    # Esc closes it too, changing nothing.
    _open_log_out(page)
    expect(sheet).to_be_visible()
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()
    assert len(_stored(page, "tapQueue")) == 3

    # Log out anyway, still offline: mom's taps go, dad's stay byte for byte; the log-in screen
    # without "Please log in again".
    _open_log_out(page)
    page.click("#logout-anyway")
    expect(page.locator("#view-auth")).to_be_visible()
    expect(page.locator("#login-error")).to_have_text("")
    assert {k: page.evaluate(f"localStorage.getItem('{k}')") for k in dads} == dads

    # Mom signs in again, online: nothing sent, no "waiting" or "not saved" notice.
    page.unroute(API)
    _sign_in(page, family.parent)
    expect(page.locator("#view-main")).to_be_visible()
    expect(big).to_be_enabled()
    expect(page.locator("#sync-status")).to_be_hidden()
    expect(page.locator("#dropped-taps")).to_be_hidden()
    assert family.api.sleeps(family.baby_id) == [], "mom's deleted taps were never sent"

    # Dad signs in on the same phone: his waiting SLEEP syncs with its own time.
    _open_log_out(page)  # nothing of mom's waiting: no question
    expect(page.locator("#view-auth")).to_be_visible()
    expect(sheet).to_be_hidden()
    _sign_in(page, dad)
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#dropped-taps")).to_be_visible()  # his not-saved tap, still listed
    expect(page.locator("#sync-status")).to_be_hidden(timeout=SYNC_MS)
    [sleep] = family.api.sleeps(family.baby_id)
    assert datetime.fromisoformat(sleep["start_at"]) == datetime.fromisoformat(dad_at)
    assert _stored(page, "tapQueue") == []


def test_a_consultant_logs_out_with_no_question(app: App) -> None:
    family = app.new_family()
    consultant = app.add_consultant(family)
    page = app.open(consultant)
    page.click("#view-clients .account-open")
    page.click("#logout-btn")
    expect(page.locator("#view-auth")).to_be_visible()
    expect(page.locator("#logout-dialog")).to_be_hidden()


# What Log out deletes besides the taps (#363). None of these keys names a person: the invite
# opened and the last baby are always removed, the other two for each baby of the person.
PHONE_SETTINGS = {
    "lang": "en",
    "nightMode": "never",
    "trendsDays": "14",
    "dashCenter": "median",
    "installHintDismissed": "1",
}


def _items(page: Page, keys: list[str]) -> dict[str, str | None]:
    """The phone's localStorage values of ``keys`` (None where a key isn't there)."""
    values: dict[str, str | None] = page.evaluate(
        "(keys) => Object.fromEntries(keys.map((k) => [k, localStorage.getItem(k)]))", keys
    )
    return values


def _invitation_for(app: App, person: Person) -> str:
    """The token of a pending invitation for ``person`` to another family's baby: what the
    phone keeps after they open its link (and don't accept)."""
    inviting = app.new_family("Other Baby")
    invite = inviting.api.post(
        f"/api/babies/{inviting.baby_id}/invitations",
        json={"email": person.email, "role": "parent"},
    )
    [token] = parse_qs(urlparse(str(invite["link"])).query)["invite"]
    return token


def test_log_out_forgets_the_opened_invite_and_the_persons_items_for_the_next_person(
    app: App,
) -> None:
    """Mom opened an invitation (in another tab) and didn't accept it; she logs out offline,
    after Cancel, Esc and the ✕ in the "Log out?" question kept everything. Then Bea, a parent
    of another family, signs in on the same phone: she isn't offered mom's invitation, and her
    own items and the phone's settings are as they were."""
    family = app.new_family("Mom Baby")
    bea_family = app.new_family("Bea Baby")
    bea = bea_family.parent
    token = _invitation_for(app, family.parent)

    page = app.open(family.parent)
    expect(page.locator("#big-btn")).to_be_enabled()
    mom_id = family.api.get("/api/me")["id"]
    mom_keys = {
        "pendingInvite": token,
        "babyId": family.baby_id,
        f"sleepTags:{family.baby_id}": '{"where":"crib","how":null}',
        f"inviteCardDismissed:{family.baby_id}": "1",
    }
    beas_keys = {
        f"sleepTags:{bea_family.baby_id}": '{"where":null,"how":"breast"}',
        f"inviteCardDismissed:{bea_family.baby_id}": "1",
    }
    kept = {**beas_keys, **PHONE_SETTINGS}
    at = (datetime.now(UTC) - timedelta(minutes=30)).isoformat(timespec="milliseconds")
    page.route(API, lambda route: route.abort())  # no signal from here on
    # A SLEEP of mom's still waiting, so Log out asks first.
    page.evaluate(
        """([items, id, baby, at]) => {
          for (const [k, v] of Object.entries(items)) localStorage.setItem(k, v);
          localStorage.setItem("tapQueue", JSON.stringify([{ id: "mom-1", userId: id, babyId: baby,
            isSleeping: false, at, atLimit: false, sleepId: null, queuedAt: at }]));
        }""",
        [{**mom_keys, **kept}, mom_id, family.baby_id, at],
    )
    everything = list({**mom_keys, **kept})

    sheet = page.locator("#logout-dialog")
    for close in ("#logout-cancel", "Escape", "#logout-close"):
        _open_log_out(page)
        expect(sheet).to_be_visible()
        if close == "Escape":
            page.keyboard.press("Escape")
        else:
            page.click(close)
        expect(sheet).to_be_hidden()
        assert _items(page, everything) == {**mom_keys, **kept}, close

    _open_log_out(page)
    page.click("#logout-anyway")
    expect(page.locator("#view-auth")).to_be_visible()
    assert _items(page, everything) == {**dict.fromkeys(mom_keys), **kept}

    # Online again: the log-in screen offers no invitation, and Bea opens her own baby.
    page.unroute(API)
    page.reload()
    expect(page.locator("#view-auth")).to_be_visible()
    expect(page.locator("#invite-banner")).to_be_hidden()
    _sign_in(page, bea)
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#view-invite")).to_be_hidden()
    expect(page.locator("#today-baby")).to_have_text("Bea Baby")
    assert _items(page, list(kept)) == kept
    assert [b["id"] for b in app.api(bea).get("/api/me")["babies"]] == [bea_family.baby_id]


def test_a_forced_sign_out_keeps_the_opened_invite_and_the_persons_items(app: App) -> None:
    """The server refuses mom's account (/api/me 401, even with the refreshed token): signed
    out with "Please log in again", and her items stay on the phone (#363)."""
    family = app.new_family("Mom Baby")
    page = app.open(family.parent)
    expect(page.locator("#big-btn")).to_be_enabled()
    items = {
        "pendingInvite": _invitation_for(app, family.parent),
        "babyId": family.baby_id,
        f"sleepTags:{family.baby_id}": '{"where":"crib","how":null}',
        f"inviteCardDismissed:{family.baby_id}": "1",
        **PHONE_SETTINGS,
    }
    page.evaluate(
        "(items) => { for (const [k, v] of Object.entries(items)) localStorage.setItem(k, v); }",
        items,
    )
    # /api/me answers 401 whatever the token (an account the server refuses).
    page.route("**/api/me", lambda route: route.fulfill(status=401, json={"detail": "Nope"}))
    page.reload()
    expect(page.locator("#view-auth")).to_be_visible()
    expect(page.locator("#toast")).to_have_text(en("auth.err.loginAgain"))
    assert page.evaluate(f"localStorage.getItem('{SESSION_KEY}')") is None, "signed out"
    expect(page.locator("#invite-banner")).to_be_visible()  # still offered, as today
    assert _items(page, list(items)) == items


def test_leaving_a_baby_forgets_that_babys_items_on_the_phone(app: App) -> None:
    """Dad, the second parent, leaves the baby (More → Family → Leave, confirmed): its last
    sleep tags and hidden invite card go with the last baby chosen, since a later Log out no
    longer sees that baby in his list (#363, security on #476). Another baby's stay."""
    family = app.new_family("Shared Baby")
    dad = app.auth.add(new_person("dad"))
    app.join(family, dad, "parent")
    page = app.open(dad)
    expect(page.locator("#big-btn")).to_be_enabled()
    gone = {
        "babyId": family.baby_id,
        f"sleepTags:{family.baby_id}": '{"where":"crib","how":null}',
        f"inviteCardDismissed:{family.baby_id}": "1",
        f"detailsLater:{family.baby_id}": "2026-12-10",  # a "Not now" to the pop-up (#455)
    }
    kept = {
        "sleepTags:other-baby": '{"where":null,"how":"breast"}',
        "detailsLater:other-baby": "2026-12-10",
        **PHONE_SETTINGS,
    }
    page.evaluate(
        "(items) => { for (const [k, v] of Object.entries(items)) localStorage.setItem(k, v); }",
        {**gone, **kept},
    )
    page.click("#tab-more")
    page.click("#family-btn")
    leave = page.locator("#member-list button[data-act=leave]")
    leave.click()  # the first tap only asks to confirm
    expect(leave).to_have_attribute("data-confirm", "1")
    leave.click()
    expect(page.locator("#family-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_contain_text("Shared Baby")
    assert _items(page, list({**gone, **kept})) == {**dict.fromkeys(gone), **kept}
