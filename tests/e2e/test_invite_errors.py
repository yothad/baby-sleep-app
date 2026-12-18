"""The invite sheet words a bad email in the app's language (#326).

Inviting an address the server's email checker refuses (a reserved or special-use domain such
as ``x@family.test``) showed the API's English 422 text in the sheet, in Hebrew too. Now the
sheet says "Check the email address." in the app's words, and so it does for a malformed
email; an empty one says "Enter their email address.". The two are caught before sending.
At 320 and 360 px, in English and Hebrew, the message fits the sheet and nothing scrolls
sideways. Synthetic data only.
"""

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.e2e.harness import App, Family, assert_fits, en, he
from tests.e2e.test_family import open_invite

WIDTHS = [320, 360]
LANGS = ["en", "he"]
RESERVED = "x@family.test"


def _pending(family: Family) -> list[Any]:
    got: list[Any] = family.api.get(f"/api/babies/{family.baby_id}/members")["invitations"]
    return got


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("width", WIDTHS)
def test_a_refused_email_shows_translated_words(app: App, width: int, lang: str) -> None:
    text = en if lang == "en" else he
    family = app.new_family()
    page = app.open(family.parent, width=width, lang=lang)
    open_invite(page)
    error = page.locator("#invite-send-error")
    email = page.locator("#invite-form input[name=email]")
    send = page.locator("#invite-form button[type=submit]")

    for typed, key in (
        (RESERVED, "family.err.checkEmail"),  # the server refuses it (422)
        ("", "family.err.enterEmail"),  # caught before sending
        ("not-an-email", "family.err.checkEmail"),  # caught before sending
    ):
        email.fill(typed)
        send.click()
        expect(error).to_have_text(text(key))
        assert "value is not" not in (error.text_content() or ""), typed
        assert_fits(page, error, f"invite, {typed!r}")
        assert_fits(page, send, f"invite, {typed!r}")
        expect(page.locator("#invite-result")).to_be_hidden()
    assert _pending(family) == []
