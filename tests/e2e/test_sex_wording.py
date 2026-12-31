"""Hebrew texts about the baby take the baby's sex (#549), in a real browser.

"התעורר/ה" on the Wake up button broke after the slash with large text (#549). Yotam (30 Dec):
"התעורר" or "התעוררה" by the baby's sex, and the sex wording right in all of Hebrew. The sex
is a parent's optional answer (#455); a baby whose sex isn't answered keeps the slash form.
Checked on Today (status, button, links), after saving the sex in "About {baby}", and with
large text (the button's one-word label inside the button, not split). Synthetic families.

Set ``SEX_WORDING_SHOTS`` to a folder to also save screenshots of Today (for the PR).
"""

import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, he
from tests.e2e.test_today_large_text import MODES, SPLIT_LABEL_WORDS_JS, _family, _inside, _open

SHOTS = os.environ.get("SEX_WORDING_SHOTS")
# What Today says, per sex: (awake status, "Fell asleep earlier", asleep status, Wake up).
TODAY = {
    "girl": ("ערה", "נרדמה מוקדם יותר", "ישנה", "התעוררה"),
    "boy": ("ער", "נרדם מוקדם יותר", "ישן", "התעורר"),
    None: ("ער/ה", "נרדם/ה מוקדם יותר", "ישן/ה", "התעורר/ה"),
}


def _set_sex(family: Family, sex: str | None) -> None:
    """Save the baby's details with ``sex`` and the rest not answered, as the form does."""
    body = {"sex": sex, "milk": None, "feeding": None, "solids": None, "note": None}
    r = family.api.client.put(f"/api/babies/{family.baby_id}/details", json=body)
    assert r.status_code == 200, r.text


def _shot(page: Page, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def _asleep(page: Page) -> None:
    page.click("#big-btn")
    expect(page.locator("#big-btn")).to_have_class(re.compile(r"\bsleeping\b"))


@pytest.mark.parametrize("sex", ["girl", "boy", None])
def test_today_words_the_baby_by_its_sex(app: App, sex: str | None) -> None:
    family = _family(app)
    _set_sex(family, sex)
    page = app.open(family.parent, lang="he")
    awake, earlier, asleep, wake_up = TODAY[sex]
    expect(page.locator("#status-label")).to_have_text(awake)
    expect(page.locator("#earlier-btn")).to_have_text(earlier)
    _shot(page, f"he-360-{sex or 'unanswered'}-awake")
    _asleep(page)
    expect(page.locator("#status-label")).to_have_text(asleep)
    expect(page.locator("#big-text")).to_have_text(wake_up)
    expect(page.locator("#earlier-btn")).to_have_text(wake_up + " מוקדם יותר")
    _shot(page, f"he-360-{sex or 'unanswered'}-asleep")
    # The "Woke up earlier" sheet asks about the baby by name, in the same wording.
    page.click("#earlier-btn")
    want = he("when.stopTitle" + (f"@{sex}" if sex else ""), baby="\u2068Large Text Baby\u2069")
    expect(page.get_by_text(want)).to_be_visible()
    _shot(page, f"he-360-{sex or 'unanswered'}-woke-earlier")


def test_english_is_the_same_for_a_girl_and_a_boy(app: App) -> None:
    family = _family(app)
    _set_sex(family, "girl")
    page = app.open(family.parent, lang="en")
    expect(page.locator("#status-label")).to_have_text("Awake")
    _asleep(page)
    expect(page.locator("#big-text")).to_have_text("Wake up")


def test_saving_the_sex_rewords_today(app: App) -> None:
    """A baby from before: the slash form; "About {baby}" → girl → Save, and Today says
    "התעוררה" at once, More's row "פרטי התינוקת"."""
    family = _family(app)
    page = app.open(family.parent, lang="he")
    _asleep(page)
    expect(page.locator("#big-text")).to_have_text("התעורר/ה")
    page.click("#tab-more")
    expect(page.locator("#more-details")).to_have_text("פרטי התינוק/ת")
    page.click("#more-details")
    page.select_option("#details-form select[name=sex]", "girl")
    page.click("#details-form button[type=submit]")
    expect(page.locator("#details-dialog")).to_be_hidden()
    expect(page.locator("#more-details")).to_have_text("פרטי התינוקת")
    page.click("#tab-today")
    expect(page.locator("#big-text")).to_have_text("התעוררה")
    expect(page.locator("#status-label")).to_have_text("ישנה")


@pytest.mark.parametrize("sex", ["girl", "boy"])
@pytest.mark.parametrize("mode", list(MODES))
def test_wake_up_label_is_whole_with_large_text(app: App, mode: str, sex: str) -> None:
    """The one-word label "התעוררה" / "התעורר" stays inside the button and is never split
    over two lines, in every large-text mode of #356 / #479 (the slash form could break)."""
    family = _family(app)
    _set_sex(family, sex)
    page = _open(app, family, mode, "he")
    _asleep(page)
    expect(page.locator("#big-text")).to_have_text(TODAY[sex][3])
    button = page.locator("#big-btn").bounding_box()
    assert button and _inside(page.locator("#big-text").bounding_box(), button), mode
    assert page.evaluate(SPLIT_LABEL_WORDS_JS) == [], f"asleep {mode} {sex}"
    if mode == "w240font150":
        _shot(page, f"he-w240font150-{sex}-asleep")


# The Ask tab's empty-chat example (#571), as the browser draws it: the x of a character's
# left edge, so the test sees where the "?" lands, not only which characters are there.
CHAR_X_JS = """(el, ch) => {
  const node = el.firstChild, i = node.textContent.indexOf(ch);
  const r = document.createRange(); r.setStart(node, i); r.setEnd(node, i + 1);
  return r.getBoundingClientRect().left;
}"""
EXAMPLE = "Why is my baby waking so early?"


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("sex", ["girl", "boy", None])
def test_empty_chat_example_fits_any_baby_and_reads_in_order(
    app: App, sex: str | None, lang: str
) -> None:
    """#571: the example said "she" for a boy too, and in Hebrew its "?" was drawn first."""
    family = app.new_family("Chat Example Baby")
    family.skip_log_questions()
    _set_sex(family, sex)
    page = app.open(family.parent, lang=lang)
    page.click("#chat-btn")
    empty = page.locator("#chat-list p.empty")
    expect(empty).to_contain_text(EXAMPLE)
    if lang == "he":
        expect(empty).to_contain_text("של התינוקת," if sex == "girl" else "של התינוק,")
    # "Why" starts at the left of the example and "?" ends it, on the right, in both languages.
    w_x = empty.evaluate(CHAR_X_JS, "W")
    q_x = empty.evaluate(CHAR_X_JS, "?")
    assert q_x > w_x, f"the '?' is drawn before 'Why' ({q_x} <= {w_x})"
    _shot(page, f"chat-empty-{lang}-360-{sex or 'unanswered'}")
