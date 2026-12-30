"""The harness's ``ToastRecorder`` (#544): "no toast appeared" must be able to fail.

A toast hides by itself after 3.2 s, so waiting for it to be hidden says nothing about
whether one showed. The recorder remembers every toast shown since it started. These tests
pin the four cases from the spec: a toast that showed and already hid counts; no toast is
reported as none; a toast already showing at the start doesn't count (but a new one replacing
it does); a toast inside an open sheet counts.
"""

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, ToastRecorder, en

# Show a toast the way the app's toast() does (app.js is a module, so its toast() can't be
# called from here): move #toast into the open sheet, write the text, show it.
SHOW_IN_SHEET_JS = """(msg) => {
  const box = document.getElementById("toast");
  document.querySelector("dialog[open]").append(box);
  box.textContent = "";
  const text = document.createElement("span");
  text.textContent = msg;
  box.append(text);
  box.hidden = false;
}"""


def _today(app: App) -> Page:
    """Today for a new family, ready for a tap on the big button."""
    family = app.new_family()
    family.skip_log_questions()
    page = app.open(family.parent)
    expect(page.locator("#big-text")).to_have_text(en("main.sleep"))
    return page


def test_a_toast_that_showed_and_hid_is_reported(app: App) -> None:
    """The case #543 found: by the time of the check the toast is gone, and still counts."""
    page = _today(app)
    toasts = ToastRecorder(page)
    page.click("#big-btn")
    expect(page.locator("#toast")).to_have_text(en("main.sleepStarted"))
    page.locator("#toast").wait_for(state="hidden")  # hides by itself after 3.2 s
    assert en("main.sleepStarted") in toasts.shown()
    with pytest.raises(AssertionError, match="a toast was shown"):
        toasts.assert_none()


def test_no_toast_is_reported_as_none(app: App) -> None:
    page = _today(app)
    toasts = ToastRecorder(page)
    page.click("#earlier-btn")  # opens a sheet: no toast
    expect(page.locator("#when-dialog")).to_be_visible()
    assert toasts.shown() == []
    toasts.assert_none()


def test_a_toast_showing_before_the_start_is_not_counted(app: App) -> None:
    """A toast already on screen when the recording starts, hiding by itself later, isn't
    "shown since". A new toast replacing it while it still shows is (its text changes)."""
    page = _today(app)
    page.click("#big-btn")
    expect(page.locator("#toast")).to_have_text(en("main.sleepStarted"))
    toasts = ToastRecorder(page)
    assert toasts.shown() == []
    # The sleep just started: a tap ends it, and "Woke up — logged" replaces the first toast.
    page.click("#big-btn")
    expect(page.locator("#toast")).to_contain_text(en("main.wokeLogged"))
    [replaced, *_] = toasts.shown()
    assert en("main.wokeLogged") in replaced


def test_a_toast_inside_an_open_sheet_is_counted(app: App) -> None:
    """toast() puts #toast inside the open sheet (a <dialog>, #151); it is still recorded."""
    page = _today(app)
    page.click("#earlier-btn")
    expect(page.locator("#when-dialog")).to_be_visible()
    toasts = ToastRecorder(page)
    page.evaluate(SHOW_IN_SHEET_JS, "In the sheet")
    expect(page.locator("#when-dialog #toast")).to_have_text("In the sheet")
    assert toasts.shown() == ["In the sheet"]
