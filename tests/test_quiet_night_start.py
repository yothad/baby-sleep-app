"""The "Quiet night" start screens (#317, slice 10 of PRD 0002).

Sign in, sign up, forgot password, check your email, set a password, an invitation, add a
baby, can't reach the server and the loading screen get the new look: a line icon, a large
light title, 52 px fields with their labels, a full-width violet button. Restyle only: every
id, input name and ``autocomplete`` stays, so the sign-in flow and password managers keep
working (APP_LOGIC §1 and §3 don't change).

The first day on Today (no sleeps yet) gets one short line under "No sleep logged yet".

The browser test (sizes, night look, both languages, 320 and 360 px) is
``tests/e2e/test_quiet_night_start.py``.
"""

import json
import re

import pytest

from tests.test_night_mode import STATIC

HTML = (STATIC / "index.html").read_text("utf-8")
EN = json.loads((STATIC / "locales" / "en.json").read_text("utf-8"))
HE = json.loads((STATIC / "locales" / "he.json").read_text("utf-8"))

START_VIEWS = (
    "view-loading",
    "view-offline",
    "view-auth",
    "view-check-email",
    "view-reset",
    "view-invite",
    "view-add-baby",
)

# The ids the tests and app.js use (spec of #317, point 2).
KEPT_IDS = (
    *START_VIEWS,
    "tab-login",
    "tab-signup",
    "login-form",
    "signup-form",
    "signup-type",
    "forgot-form",
    "forgot-btn",
    "forgot-back",
    "reset-form",
    "reset-name",
    "reset-title",
    "invite-banner",
    "invite-title",
    "invite-text",
    "invite-accept",
    "invite-decline",
    "check-email-title",
    "check-email-text",
    "check-email-back",
    "add-baby-form",
    "add-baby-back",
    "have-invite-hint",
    "offline-retry",
    "offline-status",
    "loading-text",
    "loading-retry",
    "lang-toggle",
    "login-error",
    "signup-error",
    "forgot-error",
    "config-error",
    "reset-error",
    "invite-error",
    "add-baby-error",
)

# Each form's fields as (input name, autocomplete), as before this slice.
FIELDS = {
    "login-form": [("email", "username"), ("password", "current-password")],
    "signup-form": [
        ("display_name", "name"),
        ("email", "username"),
        ("password", "new-password"),
    ],
    "forgot-form": [("email", "username")],
    "reset-form": [
        ("display_name", "name"),
        ("password", "new-password"),
        ("password2", "new-password"),
    ],
}

NEW_KEYS = (
    "auth.tagline",
    "auth.confirmNote",
    "role.parentHint",
    "role.consultantHint",
    "addBaby.birthHint",
    "main.firstDay",
)


def _section(view_id: str) -> str:
    found = re.search(rf'<section id="{view_id}".*?</section>', HTML, re.S)
    assert found, view_id
    return found.group(0)


def _form(form_id: str) -> str:
    found = re.search(rf'<form id="{form_id}"[^>]*>.*?</form>', HTML, re.S)
    assert found, form_id
    return found.group(0)


def test_every_id_is_kept() -> None:
    for el_id in KEPT_IDS:
        assert HTML.count(f'id="{el_id}"') == 1, el_id


@pytest.mark.parametrize("form_id", sorted(FIELDS))
def test_password_managers_keep_working(form_id: str) -> None:
    """Each field keeps its name and autocomplete, inside its own form with a real submit."""
    form = _form(form_id)
    inputs = re.findall(r"<input [^>]*>", form)
    found = []
    for tag in inputs:
        name = re.search(r'name="([^"]+)"', tag)
        auto = re.search(r'autocomplete="([^"]+)"', tag)
        if name and name.group(1) != "account_type":
            found.append((name.group(1), auto.group(1) if auto else None))
    assert found == FIELDS[form_id]
    assert re.search(r'<button type="submit"', form), form_id


def test_log_in_and_sign_up_forms_keep_autocomplete_on() -> None:
    for form_id in ("login-form", "signup-form"):
        assert 'autocomplete="on"' in _form(form_id).split(">", 1)[0], form_id


def test_the_role_choice_keeps_its_values() -> None:
    form = _form("signup-form")
    values = re.findall(r'<input type="radio" name="account_type" value="([a-z]+)"', form)
    assert values == ["parent", "consultant"]


@pytest.mark.parametrize("form_id", [*sorted(FIELDS), "add-baby-form"])
def test_every_field_has_a_visible_label(form_id: str) -> None:
    """Each text field sits in a <label> whose first child is its words (not a placeholder)."""
    form = _form(form_id)
    labels = re.findall(r"<label[^>]*>(.*?)</label>", form, re.S)
    text_fields = [
        tag
        for tag in re.findall(r"<input [^>]*>", form)
        if 'type="radio"' not in tag and 'type="hidden"' not in tag
    ]
    labelled = [lab for lab in labels if "<input" in lab and 'type="radio"' not in lab]
    assert len(labelled) == len(text_fields), form_id
    for lab in labelled:
        assert re.match(r'\s*<span[^>]*data-i18n="field\.', lab), lab


def test_no_emoji_on_the_start_screens() -> None:
    """The envelope and the letter became line drawings in the text colour."""
    for view_id in START_VIEWS:
        section = _section(view_id)
        assert not re.search(r"[\U0001F300-\U0001FAFF\u2709\u2600-\u27BF]", section), view_id
        assert "big-emoji" not in section, view_id
    for view_id in ("view-check-email", "view-invite", "view-offline", "view-auth"):
        svg = re.search(r"<svg [^>]*>", _section(view_id))
        assert svg and 'stroke="currentColor"' in svg.group(0), view_id


def test_the_language_switch_is_at_the_bottom_of_sign_in() -> None:
    """``#lang-toggle`` stays one button, now after the forms (as in SignIn.png)."""
    auth = _section("view-auth")
    assert auth.index('id="lang-toggle"') > auth.index('id="config-error"')


def test_the_first_day_line_is_under_no_sleep_yet() -> None:
    line = re.search(r'<p [^>]*id="status-first"[^>]*>', HTML)
    assert line and 'data-i18n="main.firstDay"' in line.group(0) and "hidden" in line.group(0)
    app = (STATIC / "app.js").read_text("utf-8")
    assert re.search(r'\$\("status-first"\)\.hidden = Boolean\(since\)', app)


@pytest.mark.parametrize("key", NEW_KEYS)
def test_new_words_in_both_languages(key: str) -> None:
    assert EN.get(key) and HE.get(key), key


def test_the_first_day_line_has_no_he_or_she() -> None:
    """Hebrew has gender too: the line speaks to the parents, never about the baby."""
    assert not re.search(r"\b(she|he|her|his|him)\b", EN["main.firstDay"], re.I)
    assert not re.search(r"(^|\s)(היא|הוא|שלה|שלו|אותה|אותו)(\s|$|[.,])", HE["main.firstDay"])


def test_start_screen_rules_use_only_variables() -> None:
    """The new rules (between the "start screens" markers) name no colour of their own."""
    css = (STATIC / "styles.css").read_text("utf-8")
    start = css.index("/* ---------- start screens (#317)")
    end = css.index("/* ---------- end of start screens")
    block = re.sub(r"/\*.*?\*/", "", css[start:end], flags=re.S)  # "#317" in a comment
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(\s*\d", block)
    # Fields 52 px tall.
    assert re.search(r"\.start input[^{]*\{[^}]*min-height: 52px", block)


@pytest.mark.parametrize("key", NEW_KEYS)
def test_hebrew_says_baby_the_screens_way(key: str) -> None:
    """The start screens say "התינוק/ת" (QA on #346): the new lines use the same form."""
    assert not re.search(r"התינוק(?!/ת)", HE[key]), HE[key]


def test_a_gap_between_the_status_line_and_try_again() -> None:
    """Offline: "Still can't connect" doesn't touch "Try again" (QA on #346)."""
    css = (STATIC / "styles.css").read_text("utf-8")
    assert re.search(r"#offline-status\s*\{[^}]*margin-top:\s*1[2-9]px", css)
