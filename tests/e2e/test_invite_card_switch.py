"""The invite card on Today only ever speaks for the baby on screen (#257).

A parent with two babies: "Synthetic Ada", with only this parent (her card says "Invite your
partner"), and "Synthetic Ben", with a second parent and an active consultant (no free seat
worth a card, so no card). The card is worked out from the baby's ``GET /members``. Answers
can arrive late and out of order after a switch; like every other answer on the screen
(``startRequest``, #88/#89), one for a baby no longer selected, or from an older call, must
change nothing: not the card, not its "pending" state, not ``state.members``.

The tests hold a baby's members (or status) back with ``HeldRequests`` to make an answer
arrive late. Synthetic family only: made-up names, everything set up through the API.
"""

from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, HeldRequests, en, new_person

# Records, on every frame while Today is shown, whether the invite card could be seen; read
# back with window.__stopCardSeen(). A short flash between two checks can't slip through.
SAMPLE_CARD_JS = """() => {
  const seen = (window.__cardSeen = []);
  let running = true;
  window.__stopCardSeen = () => { running = false; return seen; };
  const frame = () => {
    if (!running) return;
    const card = document.getElementById("invite-card");
    if (!document.getElementById("view-main").hidden) {
      seen.push(!card.hidden && getComputedStyle(card).visibility === "visible");
    }
    requestAnimationFrame(frame);
  };
  frame();
}"""


def _ada_and_ben(app: App) -> tuple[Family, str]:
    """Ada (only this parent, so "Invite your partner") and Ben (a second parent and an
    active consultant joined, so no card), both this parent's. Returns Ada's family and
    Ben's id."""
    family = app.new_family("Synthetic Ada")
    ben: dict[str, Any] = family.api.post(
        "/api/babies", json={"name": "Synthetic Ben", "timezone": "Asia/Jerusalem"}
    )
    bens = Family(family.parent, str(ben["id"]), "Synthetic Ben", family.api)
    app.join(bens, app.auth.add(new_person("parent")), "parent")
    app.add_consultant(bens)
    return family, bens.baby_id


def _select(page: Page, baby_id: str) -> None:
    """Pick the baby on More (#310), which then shows its Today."""
    page.click("#tab-more")
    page.locator(f'#baby-list [data-id="{baby_id}"]').click()
    expect(page.locator("#view-main")).to_be_visible()


def _open_on_ada(app: App, family: Family) -> Page:
    """The app on Ada's Today, her card drawn from her own members."""
    page = app.open(family.parent, baby_id=family.baby_id)
    _select(page, family.baby_id)
    expect(page.locator("#invite-card-text")).to_have_text(en("main.invitePartner"))
    expect(page.locator("#invite-card")).to_be_visible()
    return page


def _let_answer_arrive(page: Page, held: HeldRequests, baby_id: str) -> None:
    """Release the held members of ``baby_id`` and wait until the page has its answer."""
    with page.expect_response(f"**/api/babies/{baby_id}/members"):
        held.release()
    page.wait_for_timeout(300)  # time for the page to act on it (or, rightly, not)


def test_late_members_of_the_previous_baby_never_show_a_card(app: App) -> None:
    """The issue's steps: Ada's members arrive after Ben is selected again. Ben never shows a
    card, before or after his own answer."""
    family, ben = _ada_and_ben(app)
    page = _open_on_ada(app, family)
    _select(page, ben)
    expect(page.locator("#invite-card")).to_be_hidden()

    ada_members = HeldRequests(page, f"**/api/babies/{family.baby_id}/members")
    _select(page, family.baby_id)  # Ada's members are slow
    ben_members = HeldRequests(page, f"**/api/babies/{ben}/members")
    _select(page, ben)  # ...and so are Ben's
    page.evaluate(SAMPLE_CARD_JS)

    _let_answer_arrive(page, ada_members, family.baby_id)
    expect(page.locator("#invite-card")).not_to_be_visible()
    _let_answer_arrive(page, ben_members, ben)
    expect(page.locator("#invite-card")).to_be_hidden()

    seen: list[bool] = page.evaluate("() => window.__stopCardSeen()")
    assert seen, "no frames sampled"
    assert not any(seen), "Ada's invite card showed on Ben's screen"


def test_late_members_of_the_previous_baby_keep_the_card_pending(app: App) -> None:
    """The reverse: Ben's late answer arrives with Ada selected. Ada's card stays pending
    (invisible, keeping its space) until her own answer, then shows her invite."""
    family, ben = _ada_and_ben(app)
    page = _open_on_ada(app, family)
    card = page.locator("#invite-card")

    ben_members = HeldRequests(page, f"**/api/babies/{ben}/members")
    _select(page, ben)
    ada_members = HeldRequests(page, f"**/api/babies/{family.baby_id}/members")
    _select(page, family.baby_id)
    expect(card).to_have_class("nudge pending")

    _let_answer_arrive(page, ben_members, ben)
    expect(card).to_have_class("nudge pending")  # Ben's answer doesn't end Ada's wait
    expect(card).not_to_be_visible()

    _let_answer_arrive(page, ada_members, family.baby_id)
    expect(card).to_have_class("nudge")
    expect(card).to_be_visible()
    expect(page.locator("#invite-card-text")).to_have_text(en("main.invitePartner"))
    expect(card).to_have_attribute("data-role", "parent")


def test_previous_babys_card_cannot_be_seen_or_tapped_while_status_loads(app: App) -> None:
    """``openMain`` awaited the new baby's status before touching the card, so Ada's card
    stayed visible and tappable on Ben's screen for that time."""
    family, ben = _ada_and_ben(app)
    page = _open_on_ada(app, family)
    box = page.locator("#invite-card-btn").bounding_box()
    assert box

    ben_status = HeldRequests(page, f"**/api/babies/{ben}/sleep/status")
    _select(page, ben)
    expect(page.locator("#big-btn")).to_be_disabled()  # Ben's status is still loading
    expect(page.locator("#invite-card")).not_to_be_visible()
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_timeout(300)
    expect(page.locator("#invite-dialog")).not_to_be_visible()
    expect(page.locator("#family-dialog")).not_to_be_visible()

    ben_status.release()
    expect(page.locator("#big-btn")).to_be_enabled()
    page.wait_for_load_state("networkidle")
    expect(page.locator("#invite-card")).to_be_hidden()


@pytest.mark.parametrize("status", [None, 404], ids=["network-error", "404"])
def test_late_failed_members_of_the_previous_baby_change_nothing(
    app: App, status: int | None
) -> None:
    """Ben's members fail after Ada is selected again: Ada's card stays as it is."""
    family, ben = _ada_and_ben(app)
    page = _open_on_ada(app, family)

    ben_members = HeldRequests(page, f"**/api/babies/{ben}/members")
    _select(page, ben)
    _select(page, family.baby_id)  # Ada's members come straight away
    expect(page.locator("#invite-card")).to_be_visible()

    ben_members.fail(status)
    page.wait_for_timeout(300)
    expect(page.locator("#invite-card")).to_be_visible()
    expect(page.locator("#invite-card-text")).to_have_text(en("main.invitePartner"))
    expect(page.locator("#invite-card")).to_have_attribute("data-role", "parent")
