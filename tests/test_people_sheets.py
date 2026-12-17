"""The people sheets of the "Quiet night" redesign (#318, slice 11 of PRD 0002).

Family, Invite someone, Change date and Account take the drawings' shapes
(docs/design/quiet-night/: Family, Invite, Account). Every id the tests and app.js use stays,
once on the page; the sheets' markup and strings have no emoji (line icons only); the new
strings are in both languages, with plural forms for "days left"; the colours are CSS
variables only. "Days left" is one helper (``daysLeft`` / ``daysLeftText`` in app.js), checked
in node by ``tests/js/days_left.test.cjs``. The browser checks are in
``tests/e2e/test_people_layout.py``, ``tests/e2e/test_family.py``,
``tests/e2e/test_quiet_night_day.py`` and ``tests/e2e/test_night_mode.py``.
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
CSS = (STATIC / "styles.css").read_text("utf-8")
SW_JS = (STATIC / "sw.js").read_text("utf-8")
LOCALES = {
    lang: json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for lang in ("en", "he")
}
NODE = shutil.which("node")
DAYS_LEFT_TEST = Path(__file__).resolve().parent / "js" / "days_left.test.cjs"
# Emoji and pictographs, and the old full-width plus and "✕" symbols (as in test_sheets.py).
EMOJI = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u21bb\uff0b\u2715]")

SHEETS = ["family-dialog", "invite-dialog", "until-dialog", "account-dialog"]

# The ids the tests and app.js use (the spec's list, #318): none removed.
KEPT_IDS = [
    *["family-dialog", "family-title", "member-list", "pending-wrap", "pending-list"],
    *["family-error", "family-close", "family-btn"],
    *["invite-form", "invite-role", "invite-until-label", "invite-result"],
    *["invite-card", "invite-card-btn", "invite-card-close"],
    *["until-dialog", "until-form", "until-text", "until-end-now", "until-cancel", "until-error"],
    *["account-dialog", "account-email", "lang-select", "night-mode-select", "name-form"],
    *["password-form", "account-error", "logout-btn", "account-close", "more-account"],
]
# Added by this slice.
NEW_IDS = ["family-intro", "invite-open", "invite-dialog", "invite-close", "invite-cancel"]
NEW_IDS += ["invite-send-error"]
NEW_KEYS = [
    *["family.intro", "family.parents", "family.parentsCan", "family.consultants"],
    *["family.consultantsCan", "family.inviteSomeone", "family.lastDay", "family.daysLeft"],
    *["family.daysLeft.one", "role.partnerHint", "role.consultantInviteHint"],
    "field.theirEmail",
]


def _sheet(dialog_id: str) -> str:
    """The markup of ``<dialog id=...>`` up to its end."""
    rest = HTML.split(f'<dialog id="{dialog_id}"')[1]
    return rest.split("</dialog>")[0]


def _function(name: str) -> str:
    match = re.search(rf"^(?:async )?function {name}\(.*?(?=^\S)", APP_JS, re.S | re.M)
    assert match, f"{name} not found in app.js"
    return match.group(0)


@pytest.mark.parametrize("el", KEPT_IDS + NEW_IDS)
def test_every_id_is_on_the_page_once(el: str) -> None:
    assert HTML.count(f'id="{el}"') == 1, el


def test_the_invite_form_is_in_its_own_sheet() -> None:
    """Role, email, the date, the result and Copy invite link: in the invite sheet, with an ✕,
    Cancel and Send invitation; the role is two cards in the start screens' style (#346)."""
    sheet = _sheet("invite-dialog")
    for el in (
        "invite-form",
        "invite-role",
        "invite-until-label",
        "invite-result",
        "invite-send-error",
    ):
        assert f'id="{el}"' in sheet, el
    assert 'id="invite-close"' in sheet and 'id="invite-cancel"' in sheet
    assert 'class="segmented role-cards" id="invite-role"' in sheet
    assert 'id="invite-form"' not in _sheet("family-dialog")
    assert 'id="invite-open"' in _sheet("family-dialog")


@pytest.mark.parametrize("part", SHEETS)
def test_no_emoji_in_the_sheets_markup_or_strings(part: str) -> None:
    markup = _sheet(part)
    shown = re.sub(r"<!--.*?-->", "", markup, flags=re.S)  # comments aren't on screen
    assert not EMOJI.search(shown), part
    keys = re.findall(r'data-i18n(?:-aria|-placeholder|-title)?="([\w.]+)"', markup)
    assert keys, part
    for lang, strings in LOCALES.items():
        for key in keys:
            assert not EMOJI.search(strings[key]), (lang, key, strings[key])


def test_the_js_drawn_rows_have_no_emoji() -> None:
    for name in ("renderFamily", "personRow", "daysLeftText", "openInvite", "inviteResultHtml"):
        assert not EMOJI.search(_function(name)), name


@pytest.mark.parametrize("lang", ["en", "he"])
def test_new_strings_in_both_languages_without_emoji(lang: str) -> None:
    for key in NEW_KEYS:
        assert LOCALES[lang].get(key), (lang, key)
        assert not EMOJI.search(LOCALES[lang][key]), (lang, key)


@pytest.mark.parametrize("part", SHEETS)
def test_at_most_one_filled_button_per_sheet(part: str) -> None:
    """Invite someone, Send invitation and Save are each their sheet's one violet button;
    Account has none (Log out is outlined)."""
    count = _sheet(part).count("btn-primary")
    assert count == (0 if part == "account-dialog" else 1), part


def test_the_people_rules_use_colour_variables_only() -> None:
    """No colour written straight into the new rules: night mode replaces the variables."""
    start = CSS.index("/* ---------- people sheets (#318) ---------- */")
    end = CSS.index("/* ---------- end of people sheets (#318) ---------- */")
    block = re.sub(r"/\*.*?\*/", "", CSS[start:end], flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(\d", block), block


def test_flex_and_grid_children_may_shrink() -> None:
    """An inline Save and a round Send overflowed at 320 px twice this cycle: the row's parts
    and buttons have min-width: 0 so they shrink and wrap instead."""
    start = CSS.index("/* ---------- people sheets (#318) ---------- */")
    block = CSS[start : CSS.index("/* ---------- end of people sheets (#318) ---------- */")]
    for sel in (".member-list .who", ".member-list .acts", ".member-list .act"):
        rule = re.search(rf"{re.escape(sel)}\s*\{{([^}}]*)\}}", block)
        assert rule and "min-width: 0" in rule.group(1), sel


def test_ended_access_comes_from_the_server() -> None:
    """ "access ended" follows has_access from the server; the browser only counts days left
    for display, never decides access from a date."""
    row = _function("personRow")
    assert re.search(r'!x\.has_access\s*\?\s*`<span class="sub ended">', row), row
    helper = _function("daysLeftText") + _function("daysLeft")
    assert "has_access" not in helper and "ended" not in helper


def test_service_worker_cache_was_bumped() -> None:
    """v82 was the version before this change (the weekly summary and Ask, #347)."""
    version = re.search(r'const CACHE = "sleep-log-v(\d+)";', SW_JS)
    assert version and int(version.group(1)) >= 83


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_days_left_in_node() -> None:
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(DAYS_LEFT_TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout
