"""The browser-test harness (#42): fake sign-in, test people, and pages of the real app.

Pieces, from the bottom up:

* ``Person``: a synthetic account (email, password, Supabase id).
* ``FakeAuth``: plays Supabase Auth for the page. The page's supabase-js is replaced by
  ``fake_supabase.js``, which asks ``FakeAuth.handle`` to sign in, sign up or refresh; the
  answer carries an access token signed with the test server's secret, so the real API
  checks a real token. Nothing goes to Supabase.
* ``Api``: the same person calling our API directly, to set up data and check results
  faster and more exactly than through the screens.
* ``App``: opens pages of the live server as a phone would (360 x 780, Israel time,
  English, service worker blocked), signed in as a person or signed out.

Everything is synthetic: ``@example.com`` addresses and made-up names.

A failed test leaves a full-page screenshot of each page in ``test-results/e2e/<test>/`` and
the end of the live server's log in its report (``conftest.py``). A Playwright trace (every
step, with the page's DOM) is recorded only on GitHub Actions or with ``E2E_TRACE=1`` (#559,
``trace_on``): locally, run the failed tests again with
``E2E_TRACE=1 uv run pytest -m e2e --lf`` and open the trace with
``uv run playwright show-trace test-results/e2e/<test>/trace0.zip``. CI does the same
(``ci.yml``, job ``e2e``): a first run with ``E2E_TRACE=0``, then, only on a failure, the failed
tests again with ``E2E_TRACE=1 --lf``; their traces and screenshots are the job's
``e2e-failures`` artifact.

Waiting: a test never sleeps for a fixed time to let the app's own timers pass (a retry
after 3 s, a toast's 3.2 s). It opens the page with ``clock=True`` and moves the page's fake
clock on (``page.clock.run_for``, ``run_clock_until``); before a "nothing changed" check it
waits for the event itself (``HeldRequests.wait_handled``), as DEVELOPMENT.md §6 asks.
"""

import itertools
import json
import math
import os
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx
from playwright.sync_api import (
    Browser,
    BrowserContext,
    Locator,
    Page,
    Request,
    Route,
    expect,
)

from tests.conftest import make_token

HERE = Path(__file__).resolve().parent
STATIC = HERE.parents[1] / "src" / "baby_sleep" / "static"
FAKE_SUPABASE_JS = (HERE / "fake_supabase.js").read_text(encoding="utf-8")
# Where the fake library keeps the session (same key as in fake_supabase.js).
SESSION_KEY = "e2e-fake-supabase-session"
# The babies' and the browser's timezone: the same, so "the baby's clock" and "the phone's
# clock" agree (#12 is about them differing; that gets its own test when needed).
TZ = ZoneInfo("Asia/Jerusalem")
PASSWORD = "e2e-Password-1"
# How long a test waits for something to appear before failing (milliseconds). Generous for
# a slow CI machine; a passing test never waits this long.
WAIT_MS = 10_000
_EN: dict[str, str] = json.loads((STATIC / "locales" / "en.json").read_text(encoding="utf-8"))
_HE: dict[str, str] = json.loads((STATIC / "locales" / "he.json").read_text(encoding="utf-8"))
_counter = itertools.count(1)


def trace_on(env: Mapping[str, str]) -> bool:
    """Whether to record a Playwright trace of every page (#559), from the environment ``env``.

    ``E2E_TRACE=1`` records, ``E2E_TRACE=0`` doesn't. Unset (or empty): record on GitHub
    Actions (``GITHUB_ACTIONS=true``, which GitHub sets itself), not anywhere else. Why: a
    trace (every step with a screenshot and the page's DOM) made the whole e2e run about a
    quarter slower, and it is only kept when a test fails. CI keeps it, so a failure there
    can be looked at; a local run (an agent's session, a laptop) is faster without it, and a
    failure can be run again with a trace: ``E2E_TRACE=1 uv run pytest -m e2e --lf``.
    """
    value = env.get("E2E_TRACE", "").strip()
    if value not in ("", "0", "1"):
        raise ValueError(f"E2E_TRACE must be 1 (record a trace) or 0 (don't), not {value!r}")
    if value:
        return value == "1"
    return env.get("GITHUB_ACTIONS") == "true"


# Read once, for the whole run (each test's App asks it).
TRACE = trace_on(os.environ)
# What a failed test's report says when it has no trace (conftest.py adds it).
TRACE_HINT = (
    "No Playwright trace was recorded (tracing is off: E2E_TRACE=0, or E2E_TRACE unset "
    "outside GitHub Actions). To get one, run the failed tests again with tracing on: "
    "E2E_TRACE=1 uv run pytest -m e2e --lf, then "
    "uv run playwright show-trace test-results/e2e/<test>/trace0.zip"
)


def _fill(text: str, values: dict[str, object]) -> str:
    """``text`` with its ``{placeholders}`` filled from ``values`` (like t() in i18n.js)."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]), text)


def en(key: str, **values: object) -> str:
    """The English UI string ``key`` with its ``{placeholders}`` filled, as app.js shows it."""
    return _fill(_EN[key], values)


def he(key: str, **values: object) -> str:
    """The Hebrew UI string ``key`` with its ``{placeholders}`` filled, as app.js shows it."""
    return _fill(_HE[key], values)


NBSP = "\u00a0"  # a no-break space: a line never wraps at it


def fmt_dur(minutes: float, lang: str = "en") -> str:
    """fmtDur in app.js: "14h 05m", or "45m" under an hour (in ``lang``), with no-break
    spaces, as the screen shows a duration (#78: it never breaks inside)."""
    word = he if lang == "he" else en
    # Math.round in JS rounds halves up; Python's round() rounds them to even.
    h, m = divmod(max(0, math.floor(minutes + 0.5)), 60)
    text = word("dur.hm", h=h, m=f"{m:02d}") if h else word("dur.m", m=m)
    return text.replace(" ", NBSP)


def isolated(text: str) -> str:
    """``text`` as app.js puts a typed name or note into a sentence: between the Unicode
    marks FSI and PDI (isolate() in i18n.js, #44), so its direction can't mix with the
    sentence's. Use it for the ``baby=`` / ``name=`` values of ``en()`` and ``he()``."""
    return f"\u2068{text}\u2069"


def local_input(dt: datetime) -> str:
    """``dt`` as a datetime-local field value on the baby's clock ("2026-12-08T13:05")."""
    return dt.astimezone(TZ).strftime("%Y-%m-%dT%H:%M")


def days_ago_at(days: int, hh: int, mm: int = 0) -> datetime:
    """A time ``days`` days ago at hh:mm on the baby's clock. Note: a sleep ``days=1`` ago can
    be less than 24 hours old (from midnight on), and the server, by the real clock, may then
    ask "Did you forget to log a sleep?" (services/prompts.py). Tests whose subject isn't that
    question call ``Family.skip_log_questions()`` after logging their sleeps."""
    day = datetime.now(TZ).date() - timedelta(days=days)
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=TZ)


def _day_before(iso_day: str | None) -> str:
    assert iso_day
    return (datetime.fromisoformat(iso_day) - timedelta(days=1)).date().isoformat()


def show_log_day(page: Page, when: datetime) -> None:
    """On the log, open the week of the sleep day ``when`` (a time after 07:00 on the baby's
    clock: its own date) and tap that day's bar, so its sleeps show below (#312). The log
    opens on this week with its two newest days; an older day needs this first."""
    day = when.astimezone(TZ).date().isoformat()
    bar = page.locator(f'#log-week .log-day[data-day="{day}"]')
    page.locator("#log-week .log-day").first.wait_for()
    for _ in range(60):  # weeks back; the log never goes further in a test
        if bar.count():
            break
        first = page.locator("#log-week .log-day").last.get_attribute("data-day")
        page.click("#log-prev-week")
        # The week before is on screen once its last day is the day before this one's first.
        page.locator(f'#log-week .log-day[data-day="{_day_before(first)}"]').wait_for()
    bar.click()
    page.locator(f'#log-list section.day[data-day="{day}"]').wait_for()


# Where a control lies: wholly inside the screen's width, inside the box of its sheet (or
# screen), and its label not cut (no wider than the button). Checking only the page's
# scrollWidth isn't enough: in Hebrew an overflow goes off the left edge (QA on #341, #347).
# Limit: "cut" compares scrollWidth with clientWidth, which are 0 for an inline element (a
# <span>, an <a> without display: block), so it can't spot a cut-off label there; it works
# for buttons, inputs, selects and block or flex boxes. Measure an inline label's box instead.
FITS_JS = """(el) => {
  const r = el.getBoundingClientRect();
  const home = el.closest("dialog[open], .view") || document.documentElement;
  const box = home.getBoundingClientRect();
  return {
    screen: r.width > 0 && r.left >= -0.5 && r.right <= innerWidth + 0.5,
    sheet: r.left >= box.left - 0.5 && r.right <= box.right + 0.5,
    cut: el.scrollWidth > el.clientWidth + 1,
  };
}"""


# True once the message is the topmost element at its own centre (not under the Save row, not
# scrolled out of the sheet), lies wholly above the Save row, and Save is still topmost at its
# own centre (on screen too). Polled: the sheet scrolls to the message smoothly. Its argument
# names the sheet: [the error line's id, the form's id].
ON_SCREEN_JS = """([errorId, formId]) => {
  const topmost = (el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return !!hit && el.contains(hit);
  };
  const err = document.getElementById(errorId);
  const row = document.querySelector(`#${formId} .sheet-actions`);
  const save = document.querySelector(`#${formId} button[type=submit]`);
  return err.textContent !== "" && topmost(err) && topmost(save)
    && err.getBoundingClientRect().bottom <= row.getBoundingClientRect().top;
}"""


def assert_message_on_screen(
    page: Page, error_id: str = "manual-error", form_id: str = "manual-form"
) -> None:
    """The refusal (or question) is readable without scrolling, and Save is still there.
    Defaults to the Add / Edit sheet; ``error_id`` and ``form_id`` name another sheet
    (``"when-error", "when-form"`` for "Earlier…" and "Was this right?"). Shared by
    ``test_sheet_error_visible.py`` (#411, #463) and ``test_review_prompt.py`` (#527)."""
    expect(page.locator(f"#{error_id}")).not_to_be_empty()
    page.wait_for_function(ON_SCREEN_JS, arg=[error_id, form_id], timeout=3000)


def assert_fits(page: Page, target: str | Locator, where: str) -> None:
    """``target`` (a selector or a locator of one element) is visible, wholly inside the screen
    and its sheet, with its label not cut; and nothing on the page scrolls sideways."""
    el = page.locator(target) if isinstance(target, str) else target
    el.wait_for(state="visible")
    got = el.evaluate(FITS_JS)
    name = target if isinstance(target, str) else el.evaluate("(e) => e.id || e.textContent")
    assert got == {"screen": True, "sheet": True, "cut": False}, (
        f"{where}: {name} {got} {el.bounding_box()}"
    )
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth"), where


def show_log_sleep(page: Page, sleep_id: str) -> None:
    """On the log, show the row of sleep ``sleep_id`` (#312): the log opens on this week with
    its two newest days, so tap the week's days one by one, then go back a week, until the row
    is in the list. For tests that know the sleep's id but not its sleep day."""
    entry = page.locator(f'#log-list .entry[data-id="{sleep_id}"]')
    page.locator("#log-week .log-day").first.wait_for()
    for _ in range(60):  # weeks back; the log never goes further in a test
        if entry.count():
            return
        for bar in page.locator("#log-week .log-day").all():
            bar.click()
            if entry.count():
                return
        first = page.locator("#log-week .log-day").last.get_attribute("data-day")
        page.click("#log-prev-week")
        page.locator(f'#log-week .log-day[data-day="{_day_before(first)}"]').wait_for()
    raise AssertionError(f"sleep {sleep_id} is not in the log")


# Resolves a few tasks later: a fetch answer the page has received is read (its body, a task)
# and handled (the code after the app's ``await``) by then.
_SETTLE_JS = """() => new Promise((done) => setTimeout(() => setTimeout(() => setTimeout(done))))"""


class HeldRequests:
    """The page's requests to ``url`` (a glob), held back until the test lets them go: to make
    an answer arrive late, or out of order with another one (#108, #257).

    ``release()`` lets them reach the server; ``fail(status)`` answers them with that error
    status instead, or as a network error with ``status=None``. Either one stops holding
    the URL, so later requests to it go through at once. ``release_first()`` lets only the
    oldest one still held go on, for two requests whose answers must arrive in a set order
    (#525)."""

    def __init__(self, page: Page, url: str) -> None:
        self.page = page
        self.url = url
        self.routes: list[Route] = []
        # How many of ``routes`` (the oldest ones) were already let go by ``release_first``.
        self.let_go = 0
        # The held requests whose answer (or network error) has reached the page.
        self.answered: list[Request] = []
        page.route(url, self._hold)
        page.on("requestfinished", self._note_answer)
        page.on("requestfailed", self._note_answer)

    def _hold(self, route: Route) -> None:
        """Keep the request waiting (Playwright needs a plain function as the handler)."""
        self.routes.append(route)

    def wait_held(self, count: int = 1) -> None:
        """Wait until the page has sent ``count`` requests to the URL, now held (instead of a
        fixed wait before closing the sheet that sent them)."""
        for _ in range(WAIT_MS // 20):
            if len(self.routes) >= count:
                return
            self.page.wait_for_timeout(20)
        assert len(self.routes) >= count, f"{len(self.routes)} of {count} requests to {self.url}"

    def _note_answer(self, request: Request) -> None:
        if any(request is route.request for route in self.routes):
            self.answered.append(request)

    def wait_handled(self, count: int | None = None) -> None:
        """After ``release()`` or ``fail()``: wait until every held request's answer has reached
        the page and the page has handled it, before checking that it changed nothing (#559,
        instead of a fixed ``wait_for_timeout``). "Handled": a few tasks after the last answer,
        as ``_READ_TOASTS_JS`` does, so the app's code after its ``await`` has run. ``count``:
        wait for that many answers only (after ``release_first()``)."""
        want = len(self.routes) if count is None else count
        for _ in range(WAIT_MS // 20):
            if len(self.answered) >= want:
                break
            self.page.wait_for_timeout(20)
        assert len(self.answered) >= want, "a held request was never answered"
        self.page.evaluate(_SETTLE_JS)

    def release_first(self) -> None:
        """Send only the oldest request still held on to the server; the others stay held."""
        self.routes[self.let_go].continue_()
        self.let_go += 1

    def release(self) -> None:
        """Send the held requests on to the server."""
        for route in self.routes[self.let_go :]:
            route.continue_()
        # Only after they are handled: unrouting first lets Playwright handle them itself.
        self.page.unroute(self.url)

    def fail(self, status: int | None) -> None:
        """Answer the held requests with an error: ``status`` (e.g. 404), or a network
        error (no answer at all) when ``status`` is None."""
        for route in self.routes[self.let_go :]:
            if status is None:
                route.abort()
            else:
                route.fulfill(status=status, json={"detail": "Not found"})
        self.page.unroute(self.url)


def run_clock_until(
    page: Page, done: Callable[[], bool], *, step_ms: int = 250, max_ms: int = 30_000
) -> None:
    """Move the page's fake clock (``App.open(..., clock=True)``) on in steps of ``step_ms``,
    firing the page's timers, until ``done()``; then set the page's clock back to the real time.

    For the app's own waits, without waiting for them in real time (#559): a big-button tap
    that fails offline is kept on the phone only after its retry (TAP_RETRY_MS, 3 s) and last
    look (TAP_CHECK_WAIT_MS, 2 s) in tuning.js. Small steps, with a short real pause between
    them: a timer the page sets only when an answer arrives (the retry after the first try
    failed) is then set before the clock passes its time, as on a real phone.

    Why back to the real time: the server refuses any time later than its own clock (no
    leeway, services/sleep.py), so a phone clock left a few seconds ahead would make the next
    tap "in the future". Timers the page set meanwhile keep their order and spacing.
    Fails if ``done()`` is still false after ``max_ms`` of the page's time."""
    for _ in range(max_ms // step_ms):
        if done():
            break
        page.clock.run_for(step_ms)
        page.wait_for_timeout(20)  # real time: an answer the page waits for can arrive
    else:
        assert done(), f"not done after {max_ms} ms on the page's clock"
    page.clock.set_system_time(datetime.now(UTC))


def keep_tap_offline(page: Page, queued: str) -> None:
    """After a big-button tap with the server unreachable: run the page's fake clock through
    the tap's retry and last look until the tap is kept on the phone, which the app says with
    the toast ``queued`` (``en("sync.queued")``, or ``he(...)`` on a Hebrew page). See
    ``run_clock_until``."""
    toast = page.locator("#toast")
    run_clock_until(page, lambda: toast.is_visible() and toast.text_content() == queued)


# Starts recording every toast the page shows from now on, into ``window[key]``. It observes
# the #toast element itself, which is always the same element: toast() moves it into the open
# sheet (a <dialog>) and back, and an observer on the element follows it there. A toast counts
# when it becomes visible (``hidden`` removed) or when a new one replaces a visible one (the
# text changes while ``hidden`` stays false). A toast already showing at the start, hiding by
# itself later, is not counted.
_RECORD_TOASTS_JS = """(key) => {
  const box = document.getElementById("toast");
  const shown = (window[key] = []);
  new MutationObserver(() => { if (!box.hidden) shown.push(box.textContent); }).observe(box, {
    attributes: true, attributeFilter: ["hidden"], childList: true, subtree: true,
    characterData: true,
  });
}"""
# The toasts recorded under ``key``, read one task later: what the page is doing right now (an
# answer it is handling, the promises after it) finishes first, so a toast it makes is in.
_READ_TOASTS_JS = """(key) => new Promise((done) => setTimeout(() => done(window[key] ?? null)))"""


class ToastRecorder:
    """Whether the page showed a toast since this recorder was made, and which (#544).

    Waiting for ``#toast`` to be hidden (``to_be_hidden()``) can't say "no toast appeared": it
    waits up to 5 s, and a toast hides by itself after 3.2 s, so it passes on a toast that
    showed and went. Make a recorder before the step that must not show one (e.g. before the
    click), wait for that step's own end (the answer it waits for, or the screen it draws),
    then call ``assert_none()``. Within one page load: a full page reload ends the recording."""

    def __init__(self, page: Page) -> None:
        self.page = page
        # Its own key, so two recorders on one page don't share a list.
        self.key = f"__e2eToasts{next(_counter)}"
        page.evaluate(_RECORD_TOASTS_JS, self.key)

    def shown(self) -> list[str]:
        """The text of each toast shown since the start, oldest first (a toast's text can
        appear more than once: one toast can be recorded by more than one change)."""
        texts: list[str] | None = self.page.evaluate(_READ_TOASTS_JS, self.key)
        assert texts is not None, "the page was reloaded: the toast recording is gone"
        return texts

    def assert_none(self) -> None:
        """Fail, naming the toasts, if any toast was shown since the start."""
        texts = self.shown()
        assert texts == [], f"a toast was shown: {list(dict.fromkeys(texts))}"


@dataclass
class Person:
    """A synthetic account. ``auth_id`` is the Supabase id in their tokens."""

    email: str
    name: str
    account_type: str = "parent"
    password: str = PASSWORD
    auth_id: uuid.UUID = field(default_factory=uuid.uuid4)

    def token(self) -> str:
        return make_token(self.auth_id, self.email, name=self.name, account_type=self.account_type)


def new_person(tag: str, account_type: str = "parent") -> Person:
    """A brand-new person with a unique address, so tests never share an account."""
    n = next(_counter)
    return Person(
        f"e2e.{tag}.{n}.{uuid.uuid4().hex[:6]}@example.com", f"E2E {tag} {n}", account_type
    )


class FakeAuth:
    """Supabase Auth, as far as the app needs it, for the people it knows."""

    def __init__(self) -> None:
        self.people: dict[str, Person] = {}

    def add(self, person: Person) -> Person:
        self.people[person.email] = person
        return person

    def session(self, person: Person) -> dict[str, Any]:
        """A supabase-js session for ``person`` (what it keeps in localStorage)."""
        token = person.token()
        expires_in = 3600
        return {
            "access_token": token,
            "token_type": "bearer",
            "expires_in": expires_in,
            "expires_at": int(datetime.now().timestamp()) + expires_in,
            "refresh_token": f"fake-refresh-{uuid.uuid4().hex}",
            "user": self._user(person),
        }

    @staticmethod
    def _user(person: Person) -> dict[str, Any]:
        return {
            "id": str(person.auth_id),
            "email": person.email,
            "aud": "authenticated",
            "role": "authenticated",
            "user_metadata": {"display_name": person.name, "account_type": person.account_type},
            "identities": [{"id": str(person.auth_id), "provider": "email"}],
        }

    def handle(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Answer one question from fake_supabase.js: ``{session | user | error}``."""
        email = str(payload.get("email", "")).strip().lower()
        person = self.people.get(email)
        if action == "signIn":
            if person is None or payload.get("password") != person.password:
                return {"error": "Invalid login credentials"}
            return {"session": self.session(person)}
        if action == "signUp":
            if person is not None:
                # Supabase's answer for an address that already has an account.
                return {"user": {**self._user(person), "identities": []}}
            data = payload.get("data") or {}
            person = self.add(
                Person(
                    email,
                    str(data.get("display_name") or email.split("@")[0]),
                    str(data.get("account_type") or "parent"),
                    str(payload.get("password")),
                )
            )
            return {"session": self.session(person)}
        if person is None:
            return {"error": "User not found"}
        if action == "refresh":
            return {"session": self.session(person)}
        if action == "updateUser":
            if payload.get("password"):
                person.password = str(payload["password"])
            name = (payload.get("data") or {}).get("display_name")
            if name:
                person.name = str(name)
            return {"user": self._user(person)}
        return {"error": f"fake_supabase: unknown action {action}"}


# The five baby details (#455), all "not answered": what "Add a baby" sends when every
# question is left blank.
NO_DETAILS: dict[str, None] = dict.fromkeys(("sex", "milk", "feeding", "solids", "note"))


class Api:
    """Our API as one person: ``Api(url, person).post(f"/api/babies/{id}/sleep", json=...)``.
    Raises on any non-2xx answer, so a broken setup step fails loudly."""

    def __init__(self, base_url: str, person: Person) -> None:
        self.person = person
        self.client = httpx.Client(
            base_url=base_url, headers={"Authorization": f"Bearer {person.token()}"}, timeout=10
        )

    def close(self) -> None:
        self.client.close()

    def get(self, path: str, **kw: Any) -> Any:
        r = self.client.get(path, **kw)
        r.raise_for_status()
        return r.json()

    def post(self, path: str, **kw: Any) -> Any:
        """POST ``path``. A baby a parent adds here is sent with the five baby details
        blank, as the app's "Add a baby" form does (#455), so it counts as asked and the
        "Tell us about {baby}" pop-up stays out of tests about other screens. Pass
        ``"details": None`` in the body for a baby with nothing saved (an existing baby)."""
        if path == "/api/babies" and self.person.account_type == "parent":
            kw["json"] = {"details": NO_DETAILS, **kw.get("json", {})}
        r = self.client.post(path, **kw)
        r.raise_for_status()
        return r.json() if r.content else None

    def sleeps(self, baby_id: str) -> list[dict[str, Any]]:
        """The baby's sleeps of the last 30 days, newest first (the log's own call)."""
        rows: list[dict[str, Any]] = self.get(f"/api/babies/{baby_id}/sleep")
        return rows

    def add_sleep(self, baby_id: str, start: datetime, end: datetime | None = None) -> Any:
        """Log a finished sleep, or (``end`` None) start one at ``start``."""
        if end is None:
            return self.post(f"/api/babies/{baby_id}/sleep/start", json={"at": start.isoformat()})
        body = {"start_at": start.isoformat(), "end_at": end.isoformat()}
        return self.post(f"/api/babies/{baby_id}/sleep", json=body)


@dataclass
class Family:
    """A fresh family made for one test: a parent (known to FakeAuth) and their baby."""

    parent: Person
    baby_id: str
    baby_name: str
    api: Api

    def skip_log_questions(self) -> None:
        """Answer "No" now, through the API, to the main screen's two questions about gaps in
        the log (#30), so neither opens over the page later in the test. Call it after logging
        the test's sleeps and before opening the app, in a test whose subject isn't them.

        Why: the server asks them by its own clock, the real time, whatever the browser's
        clock is pinned to. A sleep logged yesterday (``days_ago_at(1, …)``) is less than 24
        hours old from midnight on, so "Did you forget to log a sleep?" opens; and from 07:00
        to 12:00 "No night sleep logged for last night" opens when nights were logged the days
        before. Both are answered here whatever the time is (their answers don't check the
        clock), so the test runs the same at any hour. The answers are kept on the server:
        "No" about the time awake since the newest sleep, and about last night's sleep day.
        409 means that question doesn't apply to this log (or is answered): nothing to skip.
        """
        base = f"/api/babies/{self.baby_id}/sleep/prompt"
        yesterday = (datetime.now(TZ).date() - timedelta(days=1)).isoformat()
        ended = [s for s in self.api.sleeps(self.baby_id) if s["end_at"]]
        newest = (
            max(ended, key=lambda s: datetime.fromisoformat(s["end_at"]))["id"] if ended else None
        )
        for path, gap_key in (("missing-night", yesterday), ("forgot-sleep", newest)):
            if gap_key is None:
                continue
            r = self.api.client.post(f"{base}/{path}", json={"gap_key": gap_key, "answer": "no"})
            assert r.status_code in (204, 409), (path, r.status_code, r.text)


class App:
    """Opens the live app in Chromium. One per test; ``close()`` closes its pages."""

    def __init__(self, browser: Browser, base_url: str, auth: FakeAuth) -> None:
        self.browser = browser
        self.base_url = base_url
        self.auth = auth
        self.contexts: list[BrowserContext] = []
        self.apis: list[Api] = []
        self.page_errors: list[str] = []

    def api(self, person: Person) -> Api:
        """An ``Api`` for ``person``, closed with the app at the end of the test."""
        api = Api(self.base_url, person)
        self.apis.append(api)
        return api

    def new_family(self, baby_name: str = "Test Baby", *, details_saved: bool = True) -> Family:
        """A new parent and baby, made through the API (fast; the screens are tested
        elsewhere). ``details_saved=False``: a baby with no baby details saved, as one added
        before #455, so its parents get the "Tell us about {baby}" pop-up."""
        parent = self.auth.add(new_person("parent"))
        api = self.api(parent)
        api.get("/api/me")  # the first call creates the account
        body: dict[str, Any] = {"name": baby_name, "timezone": str(TZ)}
        if not details_saved:
            body["details"] = None
        baby = api.post("/api/babies", json=body)
        return Family(parent, baby["id"], baby_name, api)

    def join(self, family: Family, person: Person, role: str, until: str | None = None) -> Api:
        """Invite ``person`` to the family's baby as ``role`` (a consultant until ``until``,
        an ISO time) and accept it through the API; returns their ``Api``. A second parent is
        a new account invited by the first, as in the app (``new_family()`` would make a
        family of their own)."""
        body: dict[str, Any] = {"email": person.email, "role": role}
        if until is not None:
            body["access_until"] = until
        invite = family.api.post(f"/api/babies/{family.baby_id}/invitations", json=body)
        [token] = parse_qs(urlparse(invite["link"]).query)["invite"]
        api = self.api(person)
        api.get("/api/me")  # the first call creates the account
        api.post(f"/api/invitations/{token}/accept")
        return api

    def add_consultant(self, family: Family, days: int = 30) -> Person:
        """A consultant invited by the family's parent and joined, with access for the next
        ``days`` days (through the API, like ``new_family``)."""
        consultant = self.auth.add(new_person("consultant", "consultant"))
        self.join(
            family, consultant, "consultant", (datetime.now(UTC) + timedelta(days=days)).isoformat()
        )
        return consultant

    def open(
        self,
        person: Person | None = None,
        *,
        width: int = 360,
        height: int = 780,
        path: str = "/",
        lang: str = "en",
        clock: bool = False,
        phone: bool = False,
        baby_id: str | None = None,
        locale: str = "en-GB",
    ) -> Page:
        """A phone-sized page of the app, signed in as ``person`` (or signed out), loaded
        and past the loading screen. ``clock=True`` installs Playwright's fake clock (it
        runs on time until the test pauses it with ``page.clock.pause_at``). ``phone=True``
        emulates a touch phone (a finger as the main pointer), for what differs on a phone.
        ``baby_id``: the baby this phone remembers as the last one chosen, so a person with
        two or more babies opens it at once instead of the "Which baby?" screen (#363).
        ``locale``: the phone's own language and region (English uses its clock format)."""
        ctx = self.browser.new_context(
            viewport={"width": width, "height": height},
            has_touch=phone,
            is_mobile=phone,
            timezone_id=str(TZ),
            locale=locale,
            # The service worker caches the app shell; a test must always get the current files.
            service_workers="block",
        )
        ctx.set_default_timeout(WAIT_MS)
        # A trace (each step with a screenshot and the page's DOM) is recorded only when TRACE
        # is on (trace_on: on GitHub Actions, or E2E_TRACE=1), and kept only if the test fails
        # (close(failed_dir=...)); open it with `uv run playwright show-trace`.
        if TRACE:
            ctx.tracing.start(screenshots=True, snapshots=True)
        self.contexts.append(ctx)
        ctx.expose_function("__e2eAuth", self.auth.handle)
        ctx.route("**/vendor/supabase-*.js", self._serve_fake_supabase)
        # Nothing may reach a real Supabase project.
        ctx.route(re.compile(r"https://[^/]*supabase\.co/.*"), lambda route: route.abort())
        session = self.auth.session(person) if person else None
        # Only on the first load of this browser tab: a reload after "Log out" must stay
        # signed out (sessionStorage lives as long as the tab).
        ctx.add_init_script(
            script=f"""
            if (!sessionStorage.getItem("e2e-started")) {{
              sessionStorage.setItem("e2e-started", "1");
              const s = {json.dumps(session)};
              if (s) localStorage.setItem("{SESSION_KEY}", JSON.stringify(s));
              localStorage.setItem("lang", "{lang}");
              localStorage.setItem("installHintDismissed", "1");
              const babyId = {json.dumps(baby_id)};
              if (babyId) localStorage.setItem("babyId", babyId);
            }}"""
        )
        page = ctx.new_page()
        page.on("pageerror", lambda e: self.page_errors.append(str(e)))
        if clock:
            page.clock.install()
        page.goto(self.base_url + path)
        page.wait_for_selector("#view-loading", state="hidden")
        return page

    @staticmethod
    def _serve_fake_supabase(route: Any) -> None:
        route.fulfill(status=200, content_type="text/javascript", body=FAKE_SUPABASE_JS)

    def close(self, failed_dir: Path | None = None) -> None:
        """Close the pages and API clients. ``failed_dir``: the test failed, so save a
        screenshot of each page there, and each page's trace when one was recorded (TRACE;
        CI uploads them)."""
        for i, ctx in enumerate(self.contexts):
            if failed_dir is not None:
                failed_dir.mkdir(parents=True, exist_ok=True)
                for j, page in enumerate(ctx.pages):
                    page.screenshot(path=failed_dir / f"page{i}-{j}.png", full_page=True)
            if TRACE:
                trace = None if failed_dir is None else failed_dir / f"trace{i}.zip"
                ctx.tracing.stop(path=trace)
            ctx.close()
        for api in self.apis:
            api.close()
