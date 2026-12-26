"""Whole-file problems of an upload on the phone (#247): a quotation mark in the wrong place
names its line, and a file of a few MB is "too big" through the real server.

The size refusal comes from the request's Content-Length, before the server reads the body.
A refusal sent while the phone is still sending can reach a browser as a broken connection
instead of the answer, so this runs once through the real server (uvicorn) in Chromium.
"""

import pytest
from playwright.sync_api import Page, expect

from baby_sleep import tuning
from tests.e2e.harness import App, assert_fits, en, he

# Line 2's note opens a quote that is never closed: before #247 it swallowed lines 3 and 4.
BAD_QUOTE_CSV = "\n".join(
    [
        "Fell asleep,Woke up,Notes",
        '2026-12-01 20:00,2026-12-02 06:30,"woke twice',
        "2026-12-02 13:00,2026-12-02 14:30,",
        "2026-12-02 17:00,2026-12-02 17:40,",
        "",
    ]
).encode()


def _pick(app: App, lang: str, data: bytes) -> Page:
    """A parent's phone (360 px) after picking a file of ``data`` from the log."""
    family = app.new_family()
    page = app.open(family.parent, lang=lang)
    page.click("#log-btn")
    page.set_input_files(
        "#import-file", {"name": "sleeps.csv", "mimeType": "text/csv", "buffer": data}
    )
    return page


@pytest.mark.parametrize("lang", ["en", "he"])
def test_a_bad_quote_names_its_line(app: App, lang: str) -> None:
    page = _pick(app, lang, BAD_QUOTE_CSV)
    text = {"en": en, "he": he}[lang]("import.err.badQuote", line=2)
    expect(page.locator("#import-error")).to_have_text(text)
    expect(page.locator(".import-row")).to_have_count(0)
    expect(page.locator("#import-save")).to_be_hidden()
    assert_fits(page, "#import-error", f"bad quote message ({lang})")


@pytest.mark.parametrize("lang", ["en", "he"])
def test_a_file_of_a_few_mb_is_too_big(app: App, lang: str) -> None:
    data = b"Fell asleep,Woke up,Notes\n" + b"x" * (3 * tuning.IMPORT_MAX_BYTES)
    page = _pick(app, lang, data)
    text = {"en": en, "he": he}[lang]("import.err.tooBig")
    expect(page.locator("#import-error")).to_have_text(text)
    assert_fits(page, "#import-error", f"too big message ({lang})")
