"""Browser tests for the task table, ``tools/tasks.html`` (PRD 0003, #374).

The page is opened from its file, as Yotam opens it, and **every request to api.github.com
is answered here** by ``FakeGitHub`` from made-up issues, milestones and tags. Nothing
reaches the real GitHub and no real token is used; a request to any other address fails the
test. These tests need Chromium only: no app server, no database.

Each test names the PRD's acceptance criteria it covers.
"""

import base64
import json
import re
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, expect

from tests.e2e.harness import WAIT_MS

PAGE_FILE = Path(__file__).resolve().parents[2] / "tools" / "tasks.html"
REPO_PATH = "/repos/yothad/baby-sleep-app"
# Made up: it only has to look like a fine-grained token and be recognisable in the requests.
TOKEN = "github_pat_made_up_for_the_tests"
# What GitHub sends so a page on another address may read its answers.
CORS = {
    "access-control-allow-origin": "*",
    "access-control-allow-headers": "authorization, content-type, accept",
    "access-control-allow-methods": "GET, POST, PATCH, PUT, DELETE",
    "access-control-expose-headers": "x-ratelimit-remaining, x-ratelimit-limit",
}
RELEASE_SHA = "b" * 40
RELEASE_DATE = "2026-12-10T10:00:00Z"  # the commit of the newest version tag, v0.10.0
CLOSED_NOW = "2026-12-20T09:00:00Z"  # the closing time the fake GitHub gives, after the release
PRIORITIES = {"P1", "P2", "P3"}
# The columns of a row, in order.
NUM, NAME, TYPE, MILESTONE, PRIORITY, CYCLE, RELEASE, STATUS, CREATED, CLOSED = range(10)

M1 = {"number": 1, "title": "Milestone 1: our family and a few friends", "state": "open"}
M2 = {"number": 2, "title": "Milestone 2: the chatbot answers well", "state": "open"}
M7 = {"number": 7, "title": "Later ideas", "state": "open"}  # a title in another form


def issue(
    number: int,
    title: str,
    labels: tuple[str, ...] = (),
    milestone: dict[str, Any] | None = None,
    *,
    created_at: str = "2026-12-01T08:00:00Z",
    closed_at: str | None = None,
    state_reason: str | None = None,
    updated_at: str | None = None,
    pull_request: bool = False,
    user: str = "yothad",
) -> dict[str, Any]:
    """One issue as GitHub's API returns it (the fields the page reads)."""
    data: dict[str, Any] = {
        "number": number,
        "title": title,
        "html_url": f"https://github.com/yothad/baby-sleep-app/issues/{number}",
        "user": {"login": user},
        "labels": [{"name": name} for name in labels],
        "milestone": milestone,
        "state": "closed" if closed_at else "open",
        "state_reason": state_reason or ("completed" if closed_at else None),
        "created_at": created_at,
        "closed_at": closed_at,
        "updated_at": updated_at or closed_at or "2026-12-15T08:00:00Z",
    }
    if pull_request:
        data["pull_request"] = {"url": "https://api.github.com/made-up"}
    return data


XSS_TITLE = '<img src="x" onerror="window.hacked=1"> a title with HTML'


def standard_issues() -> list[dict[str, Any]]:
    """21 tasks: 18 open, 1 finished since the release, 1 before it, 1 not done; and 2 PRs."""
    return [
        # Planned for this dev cycle: current milestone, a priority, nothing parking them.
        issue(10, "Night sleep is cut at midnight", ("bug", "P1"), M1),
        issue(11, "Export the log as a file", ("feature", "P2"), M1),
        issue(12, "docs: explain the backup steps", ("P3",), M1),
        # Not planned, one reason each.
        issue(13, "refactor(log): one helper for durations", ("P2",)),
        issue(14, "test: cover the invite flow", ("P1",), M2),
        issue(15, "ci: cache the browser", (), M1),
        issue(16, "chore: update the packages", ("P2", "needs-triage"), M1),
        issue(17, "Analysis of night wakings", ("P2", "needs-decision"), M1),
        issue(18, "[S3] docs: fix a typo", ("P3", "needs-spec"), M1),
        issue(19, "Custom sleep goals", ("feature", "P3", "backlog")),
        issue(20, "Chatbot answers about naps", ("P1", "track:chatbot"), M1),
        # An untriaged S1 bug is built immediately.
        issue(21, "[S1] The app does not open", ("bug", "S1", "needs-triage")),
        issue(22, XSS_TITLE, ("P2", "<b>bold-label</b>"), M1),
        # UI tasks: by the title's prefix, or by the label `ui` (it wins over bug / feature).
        issue(23, "ui: bigger buttons", ("P3",), M7),
        issue(24, "The save button is hard to hit", ("bug", "ui", "needs-triage"), M2),
        issue(26, "ui(log): rounder corners", ("P3",), M1),
        # Waiting for triage, with nothing chosen yet / with only a priority.
        issue(25, "fix: the week view jumps", ("needs-triage",)),
        issue(27, "chore: tidy the test data", ("P2", "needs-triage")),
        # Finished since the release.
        issue(
            30,
            "Week view of the sleep log",
            ("feature", "P1"),
            M1,
            closed_at="2026-12-12T09:00:00Z",
        ),
        # Closed before the release (but edited after it), and closed as "not planned".
        issue(
            31,
            "Old finished task",
            ("bug",),
            M1,
            closed_at="2026-12-01T09:00:00Z",
            updated_at="2026-12-14T09:00:00Z",
        ),
        issue(
            32,
            "Idea that was dropped",
            ("feature",),
            M1,
            closed_at="2026-12-13T09:00:00Z",
            state_reason="not_planned",
        ),
        # Pull requests come from the same endpoint and are not tasks.
        issue(40, "fix(log): cut the night at 07:00", (), M1, pull_request=True),
        issue(
            41, "feat(log): week view", (), M1, closed_at="2026-12-12T08:00:00Z", pull_request=True
        ),
    ]


DEFAULT_ORDER = [10, 22, 11, 26, 12, 21, 20, 17, 16, 18, 15, 14, 24, 23, 27, 13, 19, 25, 32, 30, 31]


# docs/prd/README.md as `dev` has it: text, then the index (made-up PRDs).
PRD_README = """# PRDs — specs

- Not a PRD: see [the template](_TEMPLATE.md)

## Index
- [0001: Export “everything”](0001-11-export.md) · #11 · Milestone 1 · approved
- [0002: Bigger buttons](0002-23-buttons.md) · #23 · Milestone 1 · draft (questions open)
- [0003: Naps in the chatbot](0003-20-naps.md) · #20 · Milestone 2 · approved
- [0004: No milestone yet](0004-19-goals.md) · #19
- [0005: A number GitHub does not have](0005-99-other.md) · #99 · Milestone 9 · approved
"""


class FakeGitHub:
    """Plays api.github.com for the page: answers from its own lists, changes them when the
    page changes an issue, and keeps every request so a test can check what was sent."""

    def __init__(self) -> None:
        self.issues: dict[int, dict[str, Any]] = {i["number"]: i for i in standard_issues()}
        self.milestones: list[dict[str, Any]] = [M2, M7, M1]  # not in order, like any list
        self.tags: list[dict[str, Any]] = [
            {"name": "v0.2.0", "commit": {"sha": "a" * 40}},
            {"name": "v0.10.0", "commit": {"sha": RELEASE_SHA}},  # newest: 10 > 2
            {"name": "before-redesign", "commit": {"sha": "c" * 40}},
        ]
        self.prd_readme: str | None = PRD_README  # None: the file isn't there (404)
        self.requests: list[dict[str, Any]] = []  # every request to api.github.com
        self.elsewhere: list[str] = []  # requests to any other address (there must be none)
        # Switches a test sets to make GitHub refuse:
        self.refuse_writes: tuple[int, str] | None = None  # (status, message) for every change
        self.closed_now = CLOSED_NOW
        self.offline = False  # nothing gets an answer
        self.lose_answers = False  # a change is made, but the connection drops before the answer
        self.writes_before_failing: int | None = None  # after this many changes, answer 500
        self.rate_limited = False  # the hourly limit is used up
        self.reject_token = False  # a request with a token gets 401
        self.secondary_limited = False  # "slow down": too many requests in a short time
        self.ignore_writes = False  # a change is answered 200 but not made (GitHub does this)
        # (method, path) -> (status, body as text): a made-up answer, e.g. one that isn't JSON.
        self.raw_answers: dict[tuple[str, str], tuple[int, str]] = {}
        self.in_both_lists: set[int] = set()  # open in one list, already closed in the other
        self.hold: set[int] = set()  # changes of these issues get no answer until release()
        self._held: list[tuple[Route, dict[str, Any]]] = []
        self.outside: list[str] = []  # paths asked for outside the repository (must be none)

    # ---- what a test reads ----
    def labels(self, number: int) -> set[str]:
        return {label["name"] for label in self.issues[number]["labels"]}

    @property
    def writes(self) -> list[dict[str, Any]]:
        """The requests that change something, in order."""
        return [r for r in self.requests if r["method"] not in ("GET", "OPTIONS")]

    # ---- answering ----
    def handle(self, route: Route) -> None:
        request = route.request
        url = urlparse(request.url)
        if url.hostname != "api.github.com":
            self.elsewhere.append(request.url)
            route.abort()
            return
        asked: dict[str, Any] = {
            "method": request.method,
            "path": url.path,
            "query": parse_qs(url.query),
            "authorization": request.headers.get("authorization"),
            "body": json.loads(request.post_data) if request.post_data else None,
        }
        self.requests.append(asked)
        held = re.fullmatch(rf"{REPO_PATH}/issues/(\d+)", url.path)
        if asked["method"] == "PATCH" and held and int(held.group(1)) in self.hold:
            self._held.append((route, asked))
            return
        self._fulfill(route, asked)

    def release(self) -> None:
        """Answer the changes that were held back."""
        self.hold.clear()
        held, self._held = self._held, []
        for route, asked in held:
            self._fulfill(route, asked)

    def _fulfill(self, route: Route, asked: dict[str, Any]) -> None:
        method = asked["method"]
        if method == "OPTIONS":  # the browser's permission check before a change
            route.fulfill(status=204, headers=CORS)
            return
        if self.offline or (method != "GET" and self.lose_answers):
            if not self.offline:
                self._answer(asked)
            route.abort("internetdisconnected")
            return
        if (method, asked["path"]) in self.raw_answers:
            status, text = self.raw_answers[(method, asked["path"])]
            route.fulfill(status=status, headers={**CORS, "content-type": "text/html"}, body=text)
            return
        status, data, headers = self._answer(asked)
        route.fulfill(
            status=status,
            headers={**CORS, **headers, "content-type": "application/json"},
            body=json.dumps(data),
        )

    def _answer(self, asked: dict[str, Any]) -> tuple[int, Any, dict[str, str]]:
        method, path, query, body = asked["method"], asked["path"], asked["query"], asked["body"]
        if self.reject_token and asked["authorization"]:
            return 401, {"message": "Bad credentials"}, {}
        if self.rate_limited:
            message = "API rate limit exceeded for 203.0.113.5."
            return 403, {"message": message}, {"x-ratelimit-remaining": "0"}
        if self.secondary_limited:
            message = "You have exceeded a secondary rate limit. Please wait a few minutes."
            return 403, {"message": message}, {"x-ratelimit-remaining": "4990"}
        if method != "GET":
            if self.refuse_writes:
                return self.refuse_writes[0], {"message": self.refuse_writes[1]}, {}
            if self.writes_before_failing is not None:
                if self.writes_before_failing == 0:
                    return 500, {"message": "Server Error"}, {}
                self.writes_before_failing -= 1
        if not path.startswith(REPO_PATH + "/"):
            self.outside.append(path)
            return 404, {"message": "Not Found"}, {}
        rest = path[len(REPO_PATH) :]

        if method == "GET" and rest == "/milestones":
            return 200, self._page(self.milestones, query), {}
        if method == "GET" and rest == "/contents/docs/prd/README.md" and self.prd_readme:
            assert query["ref"] == ["dev"]
            content = base64.encodebytes(self.prd_readme.encode()).decode()  # in lines, as GitHub
            return 200, {"encoding": "base64", "content": content}, {}
        if method == "GET" and rest == "/tags":
            return 200, self._page(self.tags, query), {}
        if method == "GET" and rest == f"/commits/{RELEASE_SHA}":
            return 200, {"sha": RELEASE_SHA, "commit": {"committer": {"date": RELEASE_DATE}}}, {}
        if method == "GET" and rest == "/issues":
            state = query["state"][0]
            found = [i for i in self.issues.values() if i["state"] == state]
            if state == "closed":
                done = {"state": "closed", "state_reason": "completed", "closed_at": RELEASE_DATE}
                found += [{**self.issues[n], **done} for n in sorted(self.in_both_lists)]
            if "since" in query:  # GitHub's "since" is about the last update
                found = [i for i in found if i["updated_at"] >= query["since"][0]]
            return 200, self._page(found, query), {}

        match = re.fullmatch(r"/issues/(\d+)", rest)
        if not match or int(match.group(1)) not in self.issues or method not in ("GET", "PATCH"):
            return 404, {"message": "Not Found"}, {}
        found_issue = self.issues[int(match.group(1))]
        if method == "PATCH" and not self.ignore_writes:
            assert body and set(body) <= {"milestone", "labels", "state", "state_reason"}, (
                f"not the page's: {body}"
            )
            if "milestone" in body:
                by_number = {m["number"]: m for m in self.milestones}
                found_issue["milestone"] = by_number.get(body["milestone"])
            if "labels" in body:
                found_issue["labels"] = [{"name": name} for name in body["labels"]]
            if "state" in body:
                self._set_state(found_issue, body)
        return 200, found_issue, {}

    def _set_state(self, found: dict[str, Any], body: dict[str, Any]) -> None:
        """Close or reopen an issue as GitHub does: it sets the closing time itself."""
        if body["state"] == "open":
            found.update(state="open", state_reason="reopened", closed_at=None)
        elif found["state"] == "open":
            reason = body.get("state_reason", "completed")
            found.update(state="closed", state_reason=reason, closed_at=self.closed_now)
        else:  # still closed: a new reason, the same closing time (tried on the real GitHub)
            found["state_reason"] = body["state_reason"]

    @staticmethod
    def _page(items: list[dict[str, Any]], query: dict[str, list[str]]) -> list[dict[str, Any]]:
        """One page of a list, 30 at a time unless asked otherwise (at most 100), as GitHub."""
        per_page = min(int(query.get("per_page", ["30"])[0]), 100)
        start = (int(query.get("page", ["1"])[0]) - 1) * per_page
        return items[start : start + per_page]


class Board:
    """The task table open in a browser tab, talking to a ``FakeGitHub``."""

    def __init__(self, browser: Browser, timezone: str | None = None) -> None:
        self.github = FakeGitHub()
        self.context = browser.new_context(
            viewport={"width": 1400, "height": 900}, locale="en-US", timezone_id=timezone
        )
        self.context.set_default_timeout(WAIT_MS)
        self.context.route(re.compile(r"^https?://"), self.github.handle)
        self.page: Page = self.context.new_page()
        self.page_errors: list[str] = []
        self.loaded_urls: list[str] = []  # everything the page asked for, the file included
        self.page.on("pageerror", lambda error: self.page_errors.append(str(error)))
        self.page.on("request", lambda request: self.loaded_urls.append(request.url))

    def open(self, token: str | None = None) -> "Board":
        """Open the file and wait for the table (or for the message that it failed)."""
        self.page.goto(PAGE_FILE.as_uri())
        self.wait_loaded()
        if token:
            self.save_token(token)
        return self

    def wait_loaded(self) -> None:
        expect(self.page.locator("#summary")).not_to_have_text("Loading…")

    def save_token(self, token: str) -> None:
        self.page.get_by_role("button", name="GitHub token…").click()
        self.page.get_by_label("GitHub token").fill(token)
        self.page.get_by_role("button", name="Save", exact=True).click()
        expect(self.page.locator("#tokenState")).to_have_text("Editing on")
        self.wait_loaded()

    # ---- reading the table ----
    def row(self, number: int) -> Locator:
        return self.page.locator(f'#rows tr[data-number="{number}"]')

    def cell(self, number: int, column: int) -> Locator:
        return self.row(number).locator("td").nth(column)

    def numbers(self) -> list[int]:
        """The issue numbers of the rows shown, top to bottom."""
        shown = self.page.locator("#rows tr").evaluate_all(
            "rows => rows.map(r => r.dataset.number)"
        )
        return [int(n) for n in shown]

    def milestone_select(self, number: int) -> Locator:
        return self.page.get_by_label(f"Milestone of #{number}", exact=True)

    def priority_select(self, number: int) -> Locator:
        return self.page.get_by_label(f"Priority of #{number}", exact=True)

    def status_select(self, number: int) -> Locator:
        return self.page.get_by_label(f"Status of #{number}", exact=True)

    def status(self, number: int) -> str:
        """The status a row shows: "Open", "Done" or "Not done"."""
        return self.chosen(self.status_select(number))

    def undo(self) -> Locator:
        return self.notice().get_by_role("button")

    def chosen(self, select: Locator) -> str:
        """The text of the option a dropdown shows."""
        return str(select.evaluate("s => s.options[s.selectedIndex].textContent"))

    def settled(self) -> None:
        """Wait until a change has finished: the row is grey ("saving") from the click until
        GitHub answered and the table was drawn again."""
        expect(self.page.locator("#rows tr.saving")).to_have_count(0)

    def cycle(self, number: int) -> str:
        """What the "This dev cycle" cell says: "Yes" or "No", then each line of text under it
        (the reason, "Starts the next cycle"). Its controls are read with their own helpers."""
        lines = self.cell(number, CYCLE).locator(".pill, .why").all_inner_texts()
        return "\n".join(line.strip() for line in lines)

    def first_switch(self, number: int) -> Locator:
        """The "Start with this" switch of a row."""
        return self.row(number).get_by_label("Start with this")

    def summary(self) -> str:
        return self.page.locator("#summary").inner_text()

    def notice(self) -> Locator:
        return self.page.locator("#notice")

    def set_filter(self, column: str, value: str) -> None:
        self.page.locator(f"#f-{column}").select_option(value)

    def stored_token(self) -> str | None:
        token: str | None = self.page.evaluate(
            "localStorage.getItem('baby-sleep-tasks.github-token')"
        )
        return token


@pytest.fixture
def board(browser: Browser, request: pytest.FixtureRequest) -> Iterator[Board]:
    """A fresh tab and a fresh fake GitHub per test. Fails the test if the page threw a
    JavaScript error or asked any address other than api.github.com for something. A test may
    set the computer's time zone (``indirect`` parameter)."""
    b = Board(browser, timezone=getattr(request, "param", None))
    yield b
    b.context.close()
    assert not b.page_errors, f"JavaScript errors on the page: {b.page_errors}"
    assert not b.github.elsewhere, f"requests to other addresses: {b.github.elsewhere}"
    assert not b.github.outside, f"requests outside the repository: {b.github.outside}"


# ---------------------------------------------------------------- the table


def test_one_row_per_issue_view_only_without_a_token(board: Board) -> None:
    """The table, line 1: a row per issue and none per pull request, the nine columns, the
    name links to the issue, the dropdowns are disabled, and no request carries a token."""
    board.open()
    page = board.page

    assert sorted(board.numbers()) == sorted(DEFAULT_ORDER)  # no 40/41 (pull requests)
    titles = page.locator("thead tr.titles th").all_inner_texts()
    assert [t.strip() for t in titles] == [
        "#",
        "Task",
        "Type",
        "Milestone",
        "Priority",
        "This dev cycle",
        "This release",
        "Status",
        "Created",
        "Closed",
    ]
    assert board.cell(10, NUM).inner_text() == "#10"
    link = board.cell(10, NAME).get_by_role("link")
    assert link.inner_text() == "Night sleep is cut at midnight"
    assert link.get_attribute("href") == "https://github.com/yothad/baby-sleep-app/issues/10"
    assert board.status(10) == "Open"

    assert page.locator("#tokenState").inner_text() == "View only"
    assert page.locator("#rows select:enabled").count() == 0
    assert page.locator("#rows select:disabled").count() == 3 * len(DEFAULT_ORDER)
    assert page.locator("#rows button").count() == 0  # a row has no other control

    assert board.github.requests, "the page asked GitHub for nothing"
    assert all(r["authorization"] is None for r in board.github.requests)
    assert not board.github.writes


def test_more_than_100_open_issues_are_all_shown(board: Board) -> None:
    """The table, line 2: GitHub gives 100 per page; the page reads every page."""
    board.github.issues = {
        n: issue(n, f"chore: made-up task {n}", ("P2",), M1) for n in range(1, 231)
    }
    board.open()
    assert len(board.numbers()) == 230
    assert "Showing 230 of 230 tasks" in board.summary()
    # The Type filter lists only the types that some task has.
    assert board.page.locator("#f-type option").all_inner_texts() == ["All", "chore"]


def test_milestone_shown_as_number_and_name(board: Board) -> None:
    """The table, line 3: "Milestone 1: our family…" → "1: our family…", in the row and in
    the filter; a title in another form gets GitHub's milestone number in front."""
    board.open()
    assert board.chosen(board.milestone_select(10)) == "1: our family and a few friends"
    assert board.chosen(board.milestone_select(14)) == "2: the chatbot answers well"
    assert board.chosen(board.milestone_select(23)) == "7: Later ideas"
    assert board.chosen(board.milestone_select(13)) == "— none —"
    # The dropdown of a row offers every open milestone, by number.
    assert board.milestone_select(13).locator("option").all_inner_texts() == [
        "— none —",
        "1: our family and a few friends",
        "2: the chatbot answers well",
        "7: Later ideas",
    ]
    assert board.page.locator("#f-milestone option").all_inner_texts() == [
        "All",
        "1: our family and a few friends",
        "2: the chatbot answers well",
        "7: Later ideas",
        "No milestone",
    ]


def test_type_from_the_label_or_the_title(board: Board) -> None:
    """The table, line 4: ui / bug / feature from the label (`ui` wins); otherwise from the
    title's prefix; "[S3] " in front is ignored; anything else is a chore. With Yotam's answer
    to open question 6 (20 Dec): there is a "ui" type, by the label or a "ui:" title; and
    "fix:" / "feat:" titles are a bug / a feature when the label is missing."""
    board.github.issues[28] = issue(28, "feat(export): a file per month", ("P3",), M2)
    board.github.issues[29] = issue(29, "constructor: not a type", ("P3",), M2)
    board.open()
    expected = {
        10: "bug",
        11: "feature",
        12: "docs",  # "docs: …"
        13: "refactor",  # "refactor(log): …"
        14: "test",
        15: "ci",
        16: "chore",
        17: "analysis",  # a title that starts with "Analysis"
        18: "docs",  # "[S3] docs: …"
        20: "chore",  # no label, no prefix
        21: "bug",
        23: "ui",  # "ui: …"
        24: "ui",  # the label `ui`, next to `bug`
        25: "bug",  # "fix: …" with no label (Yotam, 20 Dec)
        28: "feature",  # "feat(export): …" with no label
        29: "chore",  # a prefix that names no type
        26: "ui",  # "ui(log): …"
    }
    shown = {number: board.cell(number, TYPE).inner_text() for number in expected}
    assert shown == expected
    assert board.page.locator("#f-type option").all_inner_texts() == [
        "All",
        "analysis",
        "bug",
        "chore",
        "ci",
        "docs",
        "feature",
        "refactor",
        "test",
        "ui",
    ]
    board.set_filter("type", "ui")
    assert sorted(board.numbers()) == [23, 24, 26]


def test_html_in_a_title_or_label_is_shown_as_text(board: Board) -> None:
    """The table, line 5: HTML in a title, a label or a milestone name is text; nothing runs."""
    board.github.milestones = [
        M1,
        M2,
        {"number": 7, "title": "<i>Later</i> ideas", "state": "open"},
    ]
    board.open()
    assert board.cell(22, NAME).get_by_role("link").inner_text() == XSS_TITLE
    # ...in each row's dropdown too.
    assert "7: <i>Later</i> ideas" in board.milestone_select(23).inner_text()
    assert "<b>bold-label</b>" in board.cell(22, NAME).inner_text()
    assert "7: <i>Later</i> ideas" in board.page.locator("#f-milestone").inner_text()
    assert board.page.locator("#rows img, #rows b, table i").count() == 0
    assert board.page.evaluate("window.hacked") is None


# ---------------------------------------------------------------- this dev cycle


def test_this_dev_cycle_yes_no_and_the_reason(board: Board) -> None:
    """This dev cycle, all four lines: Yes in the current milestone with a priority and
    nothing parking it; No with the reason under it; an untriaged S1 is Yes; closed is No.
    With Yotam's answer to open question 3 (20 Dec): "waiting for triage" says what to choose."""
    board.open()
    expected = {
        10: "Yes",
        11: "Yes",
        12: "Yes",
        13: "No\nno milestone",
        14: "No\nnot the current milestone",
        15: "No\nno priority",
        16: "No\nwaiting for triage",  # it has both: with a token, "Mark as triaged"
        17: "No\nwaiting for your decision",
        18: "No\nneeds a spec (PRD)",
        19: "No\nbacklog",
        20: "No\nchatbot: yours, not the agents'",
        21: "Yes\nS1: fixed immediately",
        23: "No\nnot the current milestone",
        24: "No\nwaiting for triage: choose a priority",
        25: "No\nwaiting for triage: choose a milestone and a priority",
        26: "Yes",
        27: "No\nwaiting for triage: choose a milestone",
        22: "Yes",
        30: "No",  # closed
    }
    assert {number: board.cycle(number) for number in expected} == expected
    # The current milestone is the open one with the lowest number, whatever the list's order.
    assert "current milestone 1: our family and a few friends" in board.summary()
    assert "6 planned for this dev cycle" in board.summary()


# ---------------------------------------------------------------- this release


def test_this_release_is_what_was_finished_since_the_newest_version_tag(board: Board) -> None:
    """This release, lines 1 and 2: closed as completed after the newest vX.Y.Z tag → in the
    table, Done, Yes; open → No; closed before the tag → Done, No; "not planned" → Not done, No."""
    board.open()
    assert board.status(30) == "Done"
    assert board.cell(30, RELEASE).inner_text() == "Yes"
    for number in (10, 13, 21):
        assert board.cell(number, RELEASE).inner_text() == "No"
    for number, status in [(31, "Done"), (32, "Not done")]:  # before the release / "not planned"
        assert board.status(number) == status
        assert board.cell(number, RELEASE).inner_text() == "No"
    # The newest version is v0.10.0 (10 > 2), not the last in the alphabet.
    assert "1 finished since v0.10.0 (2026-12-10)" in board.summary()
    asked_commits = [r["path"] for r in board.github.requests if "/commits/" in r["path"]]
    assert asked_commits == [f"{REPO_PATH}/commits/{RELEASE_SHA}"]


def test_no_version_tag_means_nothing_is_in_this_release(board: Board) -> None:
    """This release, line 3: no vX.Y.Z tag → every row says No."""
    board.github.tags = [{"name": "before-redesign", "commit": {"sha": "c" * 40}}]
    board.open()
    assert board.numbers() == DEFAULT_ORDER
    release_cells = board.page.locator(f"#rows tr td:nth-child({RELEASE + 1})").all_inner_texts()
    assert set(release_cells) == {"No"}
    assert "finished since" not in board.summary()


# ---------------------------------------------------------------- filters and order


def test_a_filter_under_every_column(board: Board) -> None:
    """Filters, line 1: a search box under Task (it also finds "#17" and a label's name) and
    a list starting with "All" under each of the other columns."""
    board.open()
    page = board.page
    # The filter row covers all ten columns: the search box sits under "#" and "Task".
    spans = page.locator("thead tr.filters th").evaluate_all("cells => cells.map(c => c.colSpan)")
    assert sum(spans) == 10
    assert page.locator("thead tr.filters th").first.locator("input#f-title").count() == 1
    for column in (
        "type",
        "milestone",
        "priority",
        "cycle",
        "release",
        "status",
        "created",
        "closed",
    ):
        assert page.locator(f"#f-{column} option").first.inner_text() == "All"

    page.locator("#f-title").fill("#17")
    assert board.numbers() == [17]
    page.locator("#f-title").fill("needs-spec")  # a label's name
    assert board.numbers() == [18]
    page.locator("#f-title").fill("BACKUP")  # part of a name, any case
    assert board.numbers() == [12]

    page.locator("#f-title").fill("")
    for column, value, expected in [
        ("type", "docs", [12, 18]),
        ("milestone", "2", [14, 24]),
        ("milestone", "none", [13, 19, 21, 25, 27]),
        ("priority", "P1", [10, 14, 20, 30]),
        ("priority", "none", [15, 21, 24, 25, 31, 32]),
        ("cycle", "yes", [10, 11, 12, 21, 22, 26]),
        ("release", "yes", [30]),
        ("status", "done", [30, 31]),
        ("status", "dropped", [32]),
        ("status", "closed", [30, 31, 32]),
    ]:
        board.set_filter(column, value)
        assert sorted(board.numbers()) == expected, (column, value)
        board.set_filter(column, "")


def test_filters_combine_and_clear(board: Board) -> None:
    """Filters, line 2: only rows that match every filter; "Showing 2 of 21 tasks"; the
    message when nothing matches; "Clear filters" shows everything again."""
    board.open()
    page = board.page
    board.set_filter("milestone", "1")
    board.set_filter("cycle", "no")
    assert sorted(board.numbers()) == [15, 16, 17, 18, 20, 30, 31, 32]
    board.set_filter("status", "open")
    board.set_filter("priority", "P2")
    assert sorted(board.numbers()) == [16, 17]
    assert board.summary().startswith("Showing 2 of 21 tasks")
    expect(page.locator("#empty")).to_be_hidden()

    page.locator("#f-title").fill("no task has this text")
    assert board.numbers() == []
    assert board.summary().startswith("Showing 0 of 21 tasks")
    expect(page.locator("#empty")).to_be_visible()
    assert page.locator("#empty").inner_text() == "No tasks match these filters."

    page.get_by_role("button", name="Clear filters").click()
    assert board.numbers() == DEFAULT_ORDER
    assert board.summary().startswith("Showing 21 of 21 tasks")
    expect(page.locator("#empty")).to_be_hidden()


def test_order_default_and_by_a_clicked_column(board: Board) -> None:
    """Filters, line 3: with no click, open first, "this dev cycle: yes" on top, then
    milestone, priority, newest; a click on a header sorts by it, a second click reverses."""
    board.open()
    page = board.page
    assert board.numbers() == DEFAULT_ORDER

    page.locator("thead tr.titles th").nth(NUM).click()
    assert board.numbers() == sorted(DEFAULT_ORDER)
    page.locator("thead tr.titles th").nth(NUM).click()
    assert board.numbers() == sorted(DEFAULT_ORDER, reverse=True)

    page.locator("thead tr.titles th").nth(PRIORITY).click()
    priorities = [board.priority_select(n).input_value() or "none" for n in board.numbers()]
    assert priorities == sorted(priorities, key=["P1", "P2", "P3", "none"].index)
    page.locator("thead tr.titles th").nth(PRIORITY).click()
    reversed_priorities = [
        board.priority_select(n).input_value() or "none" for n in board.numbers()
    ]
    assert reversed_priorities == sorted(priorities, key=["none", "P3", "P2", "P1"].index)


@pytest.mark.parametrize("board", ["Asia/Jerusalem"], indirect=True)
def test_created_shows_sorts_and_filters_by_the_day_the_issue_was_opened(board: Board) -> None:
    """Created: the day the issue was opened, on this computer's clock; the column sorts by the
    exact time, and its filter has "Last 7 days", "Last 30 days" and "Over 30 days"."""
    board.page.clock.set_fixed_time("2026-12-22T10:00:00Z")
    board.github.issues = {
        n: issue(n, f"chore: made-up task {n}", ("P2",), M1, created_at=created)
        for n, created in [
            (1, "2026-12-21T09:00:00Z"),
            (2, "2026-12-20T23:30:00Z"),  # already 21 Dec, 01:30, in Israel
            (3, "2026-12-15T09:59:59Z"),  # a second more than 7 days ago
            (4, "2026-12-15T10:00:00Z"),  # exactly 7 days ago
            (5, "2026-11-22T10:00:00Z"),  # exactly 30 days ago
            (6, "2026-11-22T09:59:59Z"),
            (7, "2025-12-31T12:00:00Z"),
        ]
    }
    board.open()
    page = board.page
    assert board.cell(1, CREATED).inner_text() == "21 Dec 2026"
    assert board.cell(2, CREATED).inner_text() == "21 Dec 2026"
    assert board.cell(7, CREATED).inner_text() == "31 Dec 2025"

    page.get_by_role("button", name="Created", exact=True).click()
    assert board.numbers() == [7, 6, 5, 3, 4, 2, 1]
    page.get_by_role("button", name="Created ▲", exact=True).click()
    assert board.numbers() == [1, 2, 4, 3, 5, 6, 7]

    for value, expected in [("7", [1, 2, 4]), ("30", [1, 2, 3, 4, 5]), ("older", [6, 7])]:
        board.set_filter("created", value)
        assert sorted(board.numbers()) == expected, value
    page.get_by_role("button", name="Reload").click()
    board.wait_loaded()
    assert board.page.locator("#f-created").input_value() == "older"  # stays after Reload
    page.get_by_role("button", name="Clear filters").click()
    assert len(board.numbers()) == 7


def test_filters_stay_after_reload_and_after_a_change(board: Board) -> None:
    """Filters, line 4: the filters (and the search text) stay as they were when I press
    Reload, save a token, or change a task."""
    board.open()
    page = board.page
    board.set_filter("type", "ci")
    board.set_filter("milestone", "1")
    board.set_filter("cycle", "no")
    board.set_filter("status", "open")
    page.locator("#f-title").fill("cache")
    assert board.numbers() == [15]

    def filters() -> list[str]:
        ids = ("title", "type", "milestone", "priority", "cycle", "release", "status")
        return [page.locator(f"#f-{name}").input_value() for name in ids]

    before = filters()
    assert before == ["cache", "ci", "1", "", "no", "", "open"]

    page.get_by_role("button", name="Reload").click()
    board.wait_loaded()
    assert filters() == before
    assert board.numbers() == [15]

    board.save_token(TOKEN)  # loads the table again
    assert filters() == before
    assert board.numbers() == [15]

    # #15 gets a priority: it is now planned, so it no longer matches "this dev cycle: no".
    board.priority_select(15).select_option("P3")
    board.settled()
    expect(board.row(15)).to_have_count(0)
    assert filters() == before
    assert board.summary().startswith("Showing 0 of 21 tasks")
    board.set_filter("cycle", "yes")
    assert board.numbers() == [15]


# ---------------------------------------------------------------- changing a task


def test_choosing_a_milestone_changes_it_on_github(board: Board) -> None:
    """Changing, line 1: one change for that issue with that milestone; the row shows it and
    This dev cycle is recalculated with no reload; "— none —" removes the milestone."""
    board.open(TOKEN)
    requests_before = len(board.github.requests)
    assert board.cycle(14) == "No\nnot the current milestone"

    board.milestone_select(14).select_option("1")
    board.settled()
    assert board.cycle(14) == "Yes"
    assert board.chosen(board.milestone_select(14)) == "1: our family and a few friends"
    assert board.github.writes == [
        {
            "method": "PATCH",
            "path": f"{REPO_PATH}/issues/14",
            "query": {},
            "authorization": f"Bearer {TOKEN}",
            "body": {"milestone": 1},
        }
    ]
    assert board.github.issues[14]["milestone"] == M1
    assert board.github.labels(14) == {"P1"}
    assert "7 planned for this dev cycle" in board.summary()

    board.milestone_select(14).select_option("")
    board.settled()
    assert board.cycle(14) == "No\nno milestone"
    assert board.chosen(board.milestone_select(14)) == "— none —"
    assert board.github.writes[-1]["body"] == {"milestone": None}
    assert board.github.issues[14]["milestone"] is None
    assert board.github.labels(14) == {"P1"}
    assert len(board.github.writes) == 2
    # No reload: the lists were not read again.
    lists = (f"{REPO_PATH}/issues", f"{REPO_PATH}/milestones", f"{REPO_PATH}/tags")
    assert not [r for r in board.github.requests[requests_before:] if r["path"] in lists]
    assert board.notice().inner_text() == ""


def test_choosing_a_priority_swaps_the_priority_label_only(board: Board) -> None:
    """Changing, line 2: P1 → P2 leaves P2 and not P1; "— none —" removes every priority
    label; a first priority is added; no other label changes."""
    board.open(TOKEN)

    board.priority_select(10).select_option("P2")
    board.settled()
    assert board.priority_select(10).input_value() == "P2"
    assert board.github.labels(10) == {"bug", "P2"}
    assert board.cycle(10) == "Yes"

    board.priority_select(10).select_option("")
    board.settled()
    assert board.priority_select(10).input_value() == ""
    assert board.github.labels(10) == {"bug"}
    assert board.cycle(10) == "No\nno priority"

    board.priority_select(15).select_option("P1")  # it had none
    board.settled()
    assert board.priority_select(15).input_value() == "P1"
    assert board.github.labels(15) == {"P1"}

    board.priority_select(22).select_option("P3")  # its other label stays, HTML and all
    board.settled()
    assert board.github.labels(22) == {"<b>bold-label</b>", "P3"}

    # One change per choice, for that issue, with the token, and only its labels.
    assert [(w["method"], w["path"]) for w in board.github.writes] == [
        ("PATCH", f"{REPO_PATH}/issues/{number}") for number in (10, 10, 15, 22)
    ]
    assert all(set(w["body"]) == {"labels"} for w in board.github.writes)
    assert all(w["authorization"] == f"Bearer {TOKEN}" for w in board.github.writes)
    assert board.github.issues[10]["milestone"] == M1
    assert board.notice().inner_text() == ""


def test_a_change_starts_from_what_the_issue_has_on_github_now(board: Board) -> None:
    """Changing, line 2, "no other label changes": a label someone added on GitHub after the
    table was loaded is still there after a priority is chosen here, and the row shows it."""
    board.open(TOKEN)
    board.github.issues[11]["labels"].append({"name": "needs-decision"})
    board.priority_select(11).select_option("P1")
    board.settled()
    assert board.github.labels(11) == {"feature", "P1", "needs-decision"}
    assert board.priority_select(11).input_value() == "P1"
    assert board.cycle(11) == "No\nwaiting for your decision"

    # The priority chosen here is the one the issue got on GitHub meanwhile: nothing to send.
    board.github.issues[12]["labels"] = [{"name": "P1"}]
    writes_before = len(board.github.writes)
    board.priority_select(12).select_option("P1")
    board.settled()
    assert len(board.github.writes) == writes_before
    assert board.priority_select(12).input_value() == "P1"
    assert board.github.labels(12) == {"P1"}


def test_a_milestone_and_a_priority_make_a_task_triaged(board: Board) -> None:
    """Changing, line 3, with Yotam's answer to open question 3 (20 Dec: giving a priority is
    the triage): a task that gets a priority while it has a milestone, or a milestone while it
    has a priority, also loses `needs-triage`, in the same single change."""
    board.open(TOKEN)

    # A priority for a task that has a milestone (not the current one).
    board.priority_select(24).select_option("P2")
    board.settled()
    assert board.github.labels(24) == {"bug", "ui", "P2"}
    assert board.cycle(24) == "No\nnot the current milestone"
    assert board.github.writes[-1]["body"] == {"labels": ["bug", "ui", "P2"]}

    # A milestone for a task that has a priority: one change carries both.
    board.milestone_select(27).select_option("1")
    board.settled()
    assert board.github.labels(27) == {"P2"}
    assert board.github.issues[27]["milestone"] == M1
    assert board.cycle(27) == "Yes"
    assert board.github.writes[-1]["body"] == {"milestone": 1, "labels": ["P2"]}

    assert len(board.github.writes) == 2  # one change per choice
    assert board.notice().inner_text() == ""


def test_mark_as_triaged_only_where_a_task_already_has_both(board: Board) -> None:
    """Changing, line 3 (Yotam, 20 Dec): a task that already has a milestone and a priority
    and still waits for triage gets a one-click "Mark as triaged"; no other row has it. It
    removes `needs-triage` and nothing else."""
    board.open(TOKEN)
    links = board.page.get_by_role("button", name="Mark as triaged")
    assert links.count() == 1  # 16 only: 24, 25, 27 and 21 lack a milestone or a priority
    assert board.cycle(16) == "No\nwaiting for triage"

    board.row(16).get_by_role("button", name="Mark as triaged").click()
    board.settled()
    assert board.cycle(16) == "Yes"
    assert board.github.labels(16) == {"P2"}
    assert board.github.issues[16]["milestone"] == M1
    assert [w["body"] for w in board.github.writes] == [{"labels": ["P2"]}]
    assert links.count() == 0

    # A task that gets there by a change made elsewhere: the link appears with the next draw,
    # and if GitHub no longer has both when it is pressed, nothing is removed.
    board.github.issues[25]["labels"] = [{"name": "needs-triage"}, {"name": "P3"}]
    board.github.issues[25]["milestone"] = M1
    board.page.get_by_role("button", name="Reload").click()
    board.wait_loaded()
    assert links.count() == 1
    board.github.issues[25]["milestone"] = None
    board.row(25).get_by_role("button", name="Mark as triaged").click()
    board.settled()
    assert "#25 was not changed" in board.notice().inner_text()
    assert "no longer has both a milestone and a priority" in board.notice().inner_text()
    assert board.github.labels(25) == {"needs-triage", "P3"}
    assert board.cycle(25) == "No\nwaiting for triage: choose a milestone"
    assert len(board.github.writes) == 1


def test_half_a_triage_keeps_needs_triage_and_none_never_adds_it(board: Board) -> None:
    """Changing, line 3: only a priority, or only a milestone, leaves `needs-triage` (the row
    says what is still missing); choosing "— none —" never puts the label back."""
    board.open(TOKEN)

    board.priority_select(25).select_option("P1")  # no milestone yet
    board.settled()
    assert board.github.labels(25) == {"needs-triage", "P1"}
    assert board.cycle(25) == "No\nwaiting for triage: choose a milestone"
    board.priority_select(25).select_option("")
    board.settled()
    assert board.github.labels(25) == {"needs-triage"}

    board.milestone_select(25).select_option("1")  # no priority (any more)
    board.settled()
    assert board.github.labels(25) == {"needs-triage"}
    assert board.github.issues[25]["milestone"] == M1
    assert board.cycle(25) == "No\nwaiting for triage: choose a priority"
    assert board.github.writes[-1]["body"] == {"milestone": 1}

    # An untriaged S1 with no milestone: a priority alone doesn't triage it.
    board.priority_select(21).select_option("P1")
    board.settled()
    assert board.github.labels(21) == {"bug", "S1", "needs-triage", "P1"}

    # "— none —" on a triaged task: the label doesn't come back.
    board.priority_select(10).select_option("")
    board.milestone_select(11).select_option("")
    board.settled()
    assert board.github.labels(10) == {"bug"}
    assert board.github.labels(11) == {"feature", "P2"}
    # ...nor on one that is waiting: removing the milestone changes the milestone only.
    board.milestone_select(16).select_option("")
    board.settled()
    assert board.github.labels(16) == {"P2", "needs-triage"}
    assert board.github.writes[-1]["body"] == {"milestone": None}
    assert board.notice().inner_text() == ""


@pytest.mark.parametrize(
    ("refusal", "reason"),
    [
        ((401, "Bad credentials"), "token was not accepted"),
        ((403, "Resource not accessible by personal access token"), "Resource not accessible"),
        (None, "could not reach GitHub"),  # no connection
    ],
    ids=["wrong-or-expired-token", "no-permission", "no-connection"],
)
def test_a_refused_change_says_so_and_the_row_keeps_what_github_has(
    board: Board, refusal: tuple[int, str] | None, reason: str
) -> None:
    """Changing, line 4: GitHub refuses (wrong or expired token, no permission, no
    connection) → "#N was not changed" and why; the row shows what the issue has on GitHub."""
    board.open(TOKEN)
    if refusal:
        board.github.refuse_writes = refusal
    else:
        board.github.offline = True

    board.priority_select(10).select_option("P3")
    board.settled()
    assert "#10 was not changed" in board.notice().inner_text()
    assert reason in board.notice().inner_text()
    assert board.priority_select(10).input_value() == "P1"
    assert board.github.labels(10) == {"bug", "P1"}

    board.milestone_select(11).select_option("2")
    board.settled()
    assert "#11 was not changed" in board.notice().inner_text()
    assert board.chosen(board.milestone_select(11)) == "1: our family and a few friends"
    assert board.cycle(11) == "Yes"
    assert board.github.issues[11]["milestone"] == M1

    # A choice that would also triage the task: neither half happened.
    board.priority_select(24).select_option("P2")
    board.settled()
    assert "#24 was not changed" in board.notice().inner_text()
    assert board.priority_select(24).input_value() == ""
    assert board.cycle(24) == "No\nwaiting for triage: choose a priority"
    assert board.github.labels(24) == {"bug", "ui", "needs-triage"}

    # Once GitHub accepts changes again, the next change works and the message goes away.
    board.github.refuse_writes = None
    board.github.offline = False
    board.priority_select(10).select_option("P3")
    board.settled()
    assert board.priority_select(10).input_value() == "P3"
    assert board.notice().inner_text() == ""
    assert board.github.labels(10) == {"bug", "P3"}


@pytest.mark.parametrize(
    "number", [10, 24, 27], ids=["swap-priority", "priority-triages", "milestone-triages"]
)
def test_a_change_never_stops_half_way(board: Board, number: int) -> None:
    """Changing, line 4, "the row shows what the issue has on GitHub", and Yotam's condition
    for open question 3: GitHub accepts one change and fails from then on. The issue is not
    left half-changed (two priority labels, or a milestone and a priority with `needs-triage`
    still on), and the row shows exactly what the issue has on GitHub."""
    board.open(TOKEN)
    board.github.writes_before_failing = 1

    if number == 27:
        board.milestone_select(27).select_option("1")
    else:
        board.priority_select(number).select_option("P2")
    board.settled()

    labels = board.github.labels(number)
    milestone = board.github.issues[number]["milestone"]
    priorities = labels & PRIORITIES
    assert len(priorities) <= 1, f"the issue was left with {sorted(priorities)}"
    assert not (milestone and priorities and "needs-triage" in labels), "left half-triaged"
    # The row and GitHub agree.
    assert {board.priority_select(number).input_value()} - {""} == priorities
    assert board.milestone_select(number).input_value() == (
        str(milestone["number"]) if milestone else ""
    )
    assert ("waiting for triage" in board.cycle(number)) == ("needs-triage" in labels)
    # And the change did happen, since GitHub accepted the first request.
    assert priorities == {"P2"}
    assert board.notice().inner_text() == ""


def test_closed_task_cannot_be_changed(board: Board) -> None:
    """Changing, line 5: with a token, an open task's dropdowns work and a closed task's are
    disabled (with no token all are: see the first test)."""
    board.open(TOKEN)
    expect(board.milestone_select(10)).to_be_enabled()
    expect(board.priority_select(10)).to_be_enabled()
    expect(board.milestone_select(30)).to_be_disabled()
    expect(board.priority_select(30)).to_be_disabled()
    assert board.chosen(board.priority_select(30)) == "P1"


# ---------------------------------------------------------------- token and limits


def test_token_is_kept_in_this_browser_and_sent_only_to_github(board: Board) -> None:
    """Token, line 1: a saved token is stored in this browser (Yotam, 20 Dec: saved until
    "Forget token"), survives opening the page again and goes to api.github.com only;
    "Forget token" removes it; the page loads nothing (scripts, fonts, images) from any other
    address. The token window says who else can read a saved token and what it can do."""
    board.open()
    page = board.page
    assert board.stored_token() is None

    board.save_token(TOKEN)
    assert board.stored_token() == TOKEN
    assert page.evaluate("sessionStorage.length") == 0
    after_saving = [r for r in board.github.requests if r["authorization"]]
    assert after_saving and all(r["authorization"] == f"Bearer {TOKEN}" for r in after_saving)

    # Opened again later: still editing, and the reads now carry the token.
    board.github.requests.clear()
    page.reload()
    board.wait_loaded()
    assert page.locator("#tokenState").inner_text() == "Editing on"
    assert board.github.requests
    assert all(r["authorization"] == f"Bearer {TOKEN}" for r in board.github.requests)
    expect(board.priority_select(10)).to_be_enabled()

    # The token window never puts the saved token back on the screen.
    page.get_by_role("button", name="GitHub token…").click()
    assert page.get_by_label("GitHub token").input_value() == ""
    expect(page.locator("#tokenInUse")).to_contain_text("A token is saved")
    board.github.requests.clear()
    page.get_by_role("button", name="Forget token").click()
    expect(page.locator("#tokenState")).to_have_text("View only")
    board.wait_loaded()
    assert board.stored_token() is None
    assert board.github.requests
    assert all(r["authorization"] is None for r in board.github.requests)
    expect(board.priority_select(10)).to_be_disabled()

    # Everything the page asked for: its own file and api.github.com, nothing else.
    hosts = {urlparse(url).hostname or "file" for url in board.loaded_urls}
    assert hosts == {"file", "api.github.com"}
    assert [u for u in board.loaded_urls if u.startswith("file:")] == [PAGE_FILE.as_uri()] * 2
    assert TOKEN not in " ".join(board.loaded_urls)  # never in an address
    # The browser enforces it too (a content security policy in the page).
    policy = page.locator('meta[http-equiv="Content-Security-Policy"]').get_attribute("content")
    assert policy and "default-src 'none'" in policy
    assert "connect-src https://api.github.com;" in policy
    # The token window tells which token to make, links to GitHub's page for it, and is
    # honest about the risk.
    page.get_by_role("button", name="GitHub token…").click()
    dialog = page.locator("#tokenDialog")
    expect(dialog).to_contain_text("fine-grained token")
    expect(dialog).to_contain_text("Issues: Read and write")
    expect(dialog).to_contain_text("30 days")
    expect(dialog).to_contain_text(
        "Any other HTML file opened from this computer in this browser can read it"
    )
    expect(dialog).to_contain_text("write, edit and delete comments in your name")
    expect(dialog).to_contain_text("delete it on GitHub first")
    assert dialog.get_by_role("link").get_attribute("href") == (
        "https://github.com/settings/personal-access-tokens/new"
    )


def test_token_window_keyboard_and_only_fine_grained_tokens(board: Board) -> None:
    """Token window: the typing place has the focus when it opens; Enter saves; a token that
    isn't fine-grained ("github_pat_…"), such as a classic "ghp_…" one that reaches every
    repository of the account, is refused in plain words and never stored or sent."""
    board.open()
    page = board.page
    page.get_by_role("button", name="GitHub token…").click()
    expect(page.get_by_label("GitHub token")).to_be_focused()

    page.keyboard.type("ghp_a_classic_token_made_up")
    page.keyboard.press("Enter")
    expect(page.locator("#tokenError")).to_contain_text("not a fine-grained token")
    expect(page.locator("#tokenDialog")).to_be_visible()
    assert board.stored_token() is None
    assert page.locator("#tokenState").inner_text() == "View only"

    page.get_by_label("GitHub token").fill("")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#tokenError")).to_contain_text("Paste a token first")
    assert board.stored_token() is None

    page.get_by_label("GitHub token").focus()
    page.keyboard.type(TOKEN)
    page.keyboard.press("Enter")
    expect(page.locator("#tokenDialog")).to_be_hidden()
    expect(page.locator("#tokenState")).to_have_text("Editing on")
    board.wait_loaded()
    assert board.stored_token() == TOKEN
    assert {r["authorization"] for r in board.github.requests} == {None, f"Bearer {TOKEN}"}


def test_hourly_limit_without_a_token_is_said_in_plain_words(board: Board) -> None:
    """Token, line 2: GitHub's hourly limit for reading without a token is used up → the
    page says so and suggests adding a token or waiting."""
    board.github.rate_limited = True
    board.open()
    assert board.summary() == "Could not load the tasks."
    message = board.notice().inner_text()
    assert "hourly limit" in message
    assert "60 requests" in message
    assert "add a token" in message
    assert "try again" in message
    assert board.numbers() == []
    expect(board.page.locator("#empty")).to_be_hidden()

    # After the hour: Reload works and the message is gone.
    board.github.rate_limited = False
    board.page.get_by_role("button", name="Reload").click()
    expect(board.page.locator("#summary")).to_contain_text("Showing 21 of 21 tasks")
    assert board.notice().inner_text() == ""


def test_the_slow_down_limit_is_not_called_the_hourly_one(board: Board) -> None:
    """Token, line 2, its neighbour: GitHub's "secondary" limit (too many requests in a short
    time) asks for a few minutes, not an hour."""
    board.github.secondary_limited = True
    board.open()
    message = board.notice().inner_text()
    assert "slow down" in message
    assert "few minutes" in message
    assert "hour" not in message


def test_a_saved_token_github_rejects_says_what_to_do(board: Board) -> None:
    """Changing, line 4, at loading time: a wrong or expired token makes GitHub refuse the
    reads too. The page says the token was not accepted and how to go on without it."""
    board.open()
    board.github.reject_token = True
    board.page.get_by_role("button", name="GitHub token…").click()
    board.page.get_by_label("GitHub token").fill(TOKEN)
    board.page.get_by_role("button", name="Save", exact=True).click()
    expect(board.notice()).to_contain_text("token was not accepted")
    expect(board.notice()).to_contain_text("Forget token")

    board.page.get_by_role("button", name="GitHub token…").click()
    board.page.get_by_role("button", name="Forget token").click()
    expect(board.page.locator("#summary")).to_contain_text("Showing 21 of 21 tasks")
    assert board.notice().inner_text() == ""


# ---------------------------------------------------------------- review round 1
# What QA, the reviewer and the security & privacy review of PR #378 found (20 Dec).


def test_an_untriaged_s1_that_is_parked_is_not_planned(board: Board) -> None:
    """This dev cycle, line 3 with DEVELOPMENT.md §4 ("never … `needs-decision` or
    `needs-spec`"): the S1 rule skips triage, milestone and priority only."""
    s1 = ("bug", "S1", "needs-triage")
    board.github.issues[50] = issue(50, "[S1] made-up, needs a decision", (*s1, "needs-decision"))
    board.github.issues[51] = issue(51, "[S1] made-up, needs a spec", (*s1, "needs-spec"))
    board.github.issues[52] = issue(52, "[S1] made-up, the chatbot's", (*s1, "track:chatbot"))
    board.github.issues[53] = issue(53, "[S1] made-up, in the backlog", (*s1, "backlog"))
    board.open()
    assert board.cycle(50) == "No\nwaiting for your decision"
    assert board.cycle(51) == "No\nneeds a spec (PRD)"
    assert board.cycle(52) == "No\nchatbot: yours, not the agents'"
    assert board.cycle(53) == "No\nbacklog"
    assert board.cycle(21) == "Yes\nS1: fixed immediately"  # the plain untriaged S1 still is
    assert "6 planned for this dev cycle" in board.summary()


def test_no_open_milestone_means_nothing_is_planned(board: Board) -> None:
    """This dev cycle, line 1: with no open milestone there is no current one, so no task with
    a milestone and a priority says Yes."""
    closed = [{**m, "state": "closed"} for m in (M1, M2, M7)]
    board.github.milestones = closed
    for found in board.github.issues.values():
        if found["milestone"]:
            number = found["milestone"]["number"]
            found["milestone"] = next(m for m in closed if m["number"] == number)
    board.open()
    assert board.cycle(10) == "No\nno current milestone"
    assert board.cycle(14) == "No\nno current milestone"
    assert board.cycle(21) == "Yes\nS1: fixed immediately"
    assert "1 planned for this dev cycle" in board.summary()
    assert "current milestone" not in board.summary()


def test_a_row_being_saved_stays_off_until_github_answers(board: Board) -> None:
    """Changing: while a change is on its way the row is grey, its dropdowns are off and it
    shows the chosen value, also when the table is drawn again for another reason (another
    row's change, a search, a sort). Reload waits for the change, so it can't bring the old
    value back."""
    board.open(TOKEN)
    page = board.page
    board.github.hold = {10}

    def waiting_row_is_off() -> None:
        expect(board.row(10)).to_have_class(re.compile("saving"))
        expect(board.priority_select(10)).to_be_disabled()
        expect(board.milestone_select(10)).to_be_disabled()
        assert board.priority_select(10).input_value() == "P2"

    board.priority_select(10).select_option("P2")
    waiting_row_is_off()

    board.priority_select(11).select_option("P3")  # another row's change comes and goes
    expect(board.priority_select(11)).to_be_enabled()
    assert board.github.labels(11) == {"feature", "P3"}
    waiting_row_is_off()

    page.locator("#f-title").fill("sleep")  # a search draws the table again
    waiting_row_is_off()
    page.locator("#f-title").fill("")
    page.locator("thead tr.titles th").nth(NUM).click()  # and so does a sort
    waiting_row_is_off()
    assert [w["path"] for w in board.github.writes].count(f"{REPO_PATH}/issues/10") == 1

    # Reload now: it waits. Nothing is read, and no row can be changed meanwhile.
    requests_before = len(board.github.requests)
    page.get_by_role("button", name="Reload").click()
    expect(page.locator("#summary")).to_have_text("Loading…")
    page.wait_for_timeout(300)
    assert len(board.github.requests) == requests_before
    expect(board.priority_select(11)).to_be_disabled()
    waiting_row_is_off()

    board.github.release()
    board.wait_loaded()
    board.settled()
    assert board.github.labels(10) == {"bug", "P2"}
    assert board.priority_select(10).input_value() == "P2"
    expect(board.priority_select(10)).to_be_enabled()
    assert len(board.github.requests) > requests_before  # the reload did read, afterwards
    assert board.notice().inner_text() == ""


def test_a_change_ending_elsewhere_leaves_the_row_in_use_alone(board: Board) -> None:
    """Changing: when a change ends while the keyboard is on another row, only the changed
    row is drawn again, so the row in use keeps the keyboard."""
    board.open(TOKEN)
    board.github.hold = {10}
    board.priority_select(10).select_option("P2")
    expect(board.row(10)).to_have_class(re.compile("saving"))

    board.priority_select(11).focus()
    in_use = board.priority_select(11).element_handle()
    board.github.release()

    expect(board.priority_select(10)).to_be_enabled()
    assert board.priority_select(10).input_value() == "P2"
    expect(board.priority_select(11)).to_be_focused()
    # The very same dropdown, not a new one drawn in its place.
    assert in_use.evaluate("element => element.isConnected")


def test_header_and_filters_stay_in_view_in_a_long_list(board: Board) -> None:
    """Screens: with a long list the column names and the filters stay visible; the table
    scrolls inside its frame and the page itself doesn't scroll."""
    board.github.issues = {
        n: issue(n, f"chore: made-up task {n}", ("P2",), M1) for n in range(1, 231)
    }
    board.open()
    page = board.page
    page.locator("#rows tr").last.scroll_into_view_if_needed()
    assert page.locator(".wrap").evaluate("frame => frame.scrollTop") > 3000
    expect(page.get_by_role("button", name="Priority", exact=True)).to_be_in_viewport()
    expect(page.locator("#f-title")).to_be_in_viewport()
    expect(page.get_by_role("button", name="Reload")).to_be_in_viewport()
    frame_top = page.locator(".wrap").bounding_box()
    head_top = page.locator("thead").bounding_box()
    assert frame_top and head_top and abs(head_top["y"] - frame_top["y"]) < 3
    assert page.evaluate("document.documentElement.scrollHeight <= window.innerHeight")
    # The filters still work from down there.
    page.locator("#f-title").fill("task 229")
    assert board.numbers() == [229]


def test_a_very_long_word_in_a_title_wraps(board: Board) -> None:
    """Screens: one very long word (an address, a path) in a title breaks inside its cell
    instead of making the whole table wider than the window."""
    board.github.issues[60] = issue(60, "fix: " + "averylongwordwithnospaces" * 20, ("P2",), M1)
    board.open()
    wider = board.page.locator(".wrap").evaluate("frame => frame.scrollWidth - frame.clientWidth")
    assert wider <= 0, f"the table is {wider}px wider than its frame"
    box = board.cell(60, NAME).bounding_box()
    assert box and box["width"] < 600


def test_keyboard_sorts_and_keeps_its_place_after_a_change(board: Board) -> None:
    """Filters, line 3, and Changing, by keyboard: a column name is a button (Tab, Enter
    sorts); after a change made with the arrow keys the focus is back on that dropdown."""
    board.open(TOKEN)
    page = board.page
    page.get_by_role("button", name="#", exact=True).focus()
    page.keyboard.press("Enter")
    assert board.numbers() == sorted(DEFAULT_ORDER)
    expect(page.get_by_role("button", name="# ▲", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    assert board.numbers() == sorted(DEFAULT_ORDER, reverse=True)
    assert page.locator("thead tr.titles th").first.get_attribute("aria-sort") == "descending"

    board.priority_select(11).focus()
    page.keyboard.press("ArrowDown")  # P2 → P3
    board.settled()
    assert board.github.labels(11) == {"feature", "P3"}
    expect(board.priority_select(11)).to_be_focused()
    page.keyboard.press("ArrowUp")  # and back, without touching the mouse
    board.settled()
    assert board.github.labels(11) == {"feature", "P2"}
    expect(board.priority_select(11)).to_be_focused()


def test_an_unreadable_answer_gets_a_plain_message(board: Board) -> None:
    """Changing, line 4, its neighbours: an answer that isn't what GitHub normally sends (a
    web page from a proxy, another shape) gives a plain message, never the browser's own
    error text, and never a false "was not changed" after a change was sent."""
    lists = board.github.raw_answers
    # A list that is a web page instead of JSON.
    lists[("GET", f"{REPO_PATH}/milestones")] = (200, "<html>a proxy's page</html>")
    board.open()
    assert board.summary() == "Could not load the tasks."
    assert "GitHub's answer could not be read" in board.notice().inner_text()
    assert "JSON" not in board.notice().inner_text()

    # A list that is JSON of another shape.
    lists.clear()
    lists[("GET", f"{REPO_PATH}/issues")] = (200, '{"unexpected": true}')
    board.page.get_by_role("button", name="Reload").click()
    expect(board.notice()).to_contain_text("GitHub's answer could not be read")
    assert "iterable" not in board.notice().inner_text()

    # An issue without its labels.
    lists[("GET", f"{REPO_PATH}/issues")] = (200, '[{"number": 5, "title": "x"}]')
    board.page.get_by_role("button", name="Reload").click()
    board.wait_loaded()
    expect(board.notice()).to_contain_text("GitHub's answer could not be read")
    assert "undefined" not in board.notice().inner_text()

    # The answer to a change: the change was sent, so the page can't say it was not made.
    lists.clear()
    board.page.get_by_role("button", name="Reload").click()
    board.wait_loaded()
    board.save_token(TOKEN)
    lists[("PATCH", f"{REPO_PATH}/issues/10")] = (200, "<html>oops</html>")
    board.priority_select(10).select_option("P2")
    board.settled()
    message = board.notice().inner_text()
    assert message.startswith("#10: GitHub's answer could not be read")
    assert "can't tell whether the change was made" in message
    assert "was not changed" not in message


def test_a_change_github_accepts_but_does_not_make_is_reported(board: Board) -> None:
    """Changing, line 4: GitHub answers "OK" to a change and silently leaves out what the
    token may not set. The page compares the answer with what it asked for and says so."""
    board.open(TOKEN)
    board.github.ignore_writes = True
    board.priority_select(10).select_option("P3")
    board.settled()
    assert "#10 was not changed" in board.notice().inner_text()
    assert "did not make the change" in board.notice().inner_text()
    assert board.priority_select(10).input_value() == "P1"

    board.milestone_select(11).select_option("2")
    board.settled()
    assert "#11 was not changed" in board.notice().inner_text()
    assert board.chosen(board.milestone_select(11)) == "1: our family and a few friends"


def test_a_task_closed_on_github_since_the_load_is_not_changed(board: Board) -> None:
    """Changing, line 5: a task that was closed on GitHub after the table was loaded is not
    changed; the row turns to Done and a message says why."""
    board.open(TOKEN)
    board.github.issues[10].update(
        state="closed", state_reason="completed", closed_at="2026-12-16T09:00:00Z"
    )
    board.priority_select(10).select_option("P3")
    board.settled()
    assert board.github.writes == []
    assert "#10 was not changed" in board.notice().inner_text()
    assert "closed on GitHub" in board.notice().inner_text()
    assert board.status(10) == "Done"
    assert board.cell(10, RELEASE).inner_text() == "Yes"
    expect(board.priority_select(10)).to_be_disabled()
    assert board.priority_select(10).input_value() == "P1"


def test_after_a_refusal_the_row_shows_what_github_has_now(board: Board) -> None:
    """Changing, line 4, "the row shows what the issue has on GitHub": not what was loaded a
    while ago, but what the page read just before the refused change."""
    board.open(TOKEN)
    board.github.issues[11]["labels"] = [{"name": n} for n in ("feature", "P1", "needs-spec")]
    board.github.refuse_writes = (403, "Resource not accessible by personal access token")
    board.milestone_select(11).select_option("2")
    board.settled()
    assert "#11 was not changed" in board.notice().inner_text()
    assert board.priority_select(11).input_value() == "P1"
    assert board.cycle(11) == "No\nneeds a spec (PRD)"
    assert board.chosen(board.milestone_select(11)) == "1: our family and a few friends"


def test_closed_as_duplicate_is_not_a_finished_task(board: Board) -> None:
    """This release, line 2: only an issue closed as completed is Done; one closed as a
    duplicate is "Not done", like one closed as "not planned"."""
    board.github.issues[33] = issue(
        33,
        "The same as another task",
        ("bug",),
        M1,
        closed_at="2026-12-13T10:00:00Z",
        state_reason="duplicate",
    )
    board.open()
    assert board.status(33) == "Not done"
    assert board.cell(33, RELEASE).inner_text() == "No"
    assert "1 finished since v0.10.0" in board.summary()


def test_the_release_tag_is_found_among_more_than_100_tags(board: Board) -> None:
    """This release, line 1: every page of the tags is read, so the newest version is found
    when it isn't among the first 100."""
    other = [{"name": f"nightly-{n}", "commit": {"sha": f"{n:040x}"}} for n in range(150)]
    board.github.tags = other + board.github.tags
    board.open()
    assert "1 finished since v0.10.0 (2026-12-10)" in board.summary()
    assert board.cell(30, RELEASE).inner_text() == "Yes"


def test_who_opened_a_task_is_shown_when_it_is_not_the_owner(board: Board) -> None:
    """Data and privacy (Yotam, 20 Dec): anyone can open an issue in a public repository and
    one click triages it, so a task not opened by the owner says "by <login>", as text."""
    html_login = '<img src=x onerror="window.hacked=1">'
    board.github.issues[70] = issue(
        70, "A task from outside", ("needs-triage",), user="a-made-up-stranger"
    )
    board.github.issues[71] = issue(71, "Another one", ("P2",), M1, user=html_login)
    board.open()
    notes = board.cell(70, NAME).locator(".tags").inner_text()
    assert notes == "by a-made-up-stranger · needs-triage"
    assert board.cell(71, NAME).locator(".tags").inner_text() == f"by {html_login}"
    assert board.page.locator("#rows img").count() == 0
    assert board.page.evaluate("window.hacked") is None
    assert board.cell(10, NAME).locator(".tags").count() == 0  # the owner's own task
    board.page.locator("#f-title").fill("by a-made-up")
    assert board.numbers() == [70]


def test_an_answer_cannot_make_a_link_or_a_request_go_elsewhere(board: Board) -> None:
    """Data and privacy: only an address on github.com becomes a link (never "javascript:…"),
    and a tag whose commit id isn't one causes no request (it could otherwise point the
    request, with the token, at another address on api.github.com)."""
    board.github.issues[10]["html_url"] = "javascript:window.hacked=1"
    board.github.issues[11]["html_url"] = "https://example.com/elsewhere"
    board.github.tags = [{"name": "v9.9.9", "commit": {"sha": "../../../../user"}}]
    board.open(TOKEN)
    assert board.cell(10, NAME).get_by_role("link").count() == 0
    assert board.cell(11, NAME).get_by_role("link").count() == 0
    assert board.cell(10, NAME).inner_text() == "Night sleep is cut at midnight"
    assert board.cell(12, NAME).get_by_role("link").count() == 1
    assert board.page.locator("#rows a:not([href^='https://github.com/'])").count() == 0
    assert board.page.evaluate("window.hacked") is None
    # No request left the repository's part of the API (the fixture checks it too), and with no
    # usable version tag there is no release: open issues only.
    assert all(r["path"].startswith(REPO_PATH + "/") for r in board.github.requests)
    assert not [r for r in board.github.requests if "/commits/" in r["path"]]
    assert "finished since" not in board.summary()


# ---------------------------------------------------------------- start with this (#385)
# A "Yes" row can be marked to be built first: the label `do-first` on the issue.

YES_ROWS = [10, 11, 12, 21, 22, 26]
# 21 is an untriaged S1: a "Yes" without the switch (it is fixed immediately anyway).
SWITCH_ROWS = [10, 11, 12, 22, 26]
S1_MARKED = "Marked to start the next cycle; an S1 is fixed immediately anyway"
SKIPPED = "Marked to start the next cycle, but the agents skip it while this is No"


def test_start_with_this_is_offered_on_yes_rows_only(board: Board) -> None:
    """#385 Done when, line 1: a row that says "This dev cycle: Yes" has the "Start with this"
    switch, a "No" row and a closed task don't; without a token it is off. An untriaged S1
    has none either (Yotam, 20 Dec): it is built immediately, the mark would change nothing."""
    board.github.issues[30]["labels"].append({"name": "do-first"})  # closed: nothing is said
    board.open()
    page = board.page
    switches = page.locator('#rows input[type="checkbox"]')
    with_switch = switches.evaluate_all("boxes => boxes.map(b => b.closest('tr').dataset.number)")
    assert sorted(int(n) for n in with_switch) == SWITCH_ROWS
    assert page.locator('#rows input[type="checkbox"]:enabled').count() == 0
    assert page.locator('#rows input[type="checkbox"]:checked').count() == 0
    assert board.cycle(30) == "No"
    assert "to start with" not in board.summary()

    board.save_token(TOKEN)
    assert page.locator('#rows input[type="checkbox"]:enabled').count() == len(SWITCH_ROWS)
    expect(board.first_switch(11)).not_to_be_checked()
    assert board.cycle(21) == "Yes\nS1: fixed immediately"
    assert board.first_switch(21).count() == 0
    assert board.first_switch(14).count() == 0  # "No: not the current milestone"
    assert board.first_switch(30).count() == 0


def test_start_with_this_sets_and_removes_the_label_and_nothing_else(board: Board) -> None:
    """#385 Done when, line 1: switching it on adds `do-first` to that issue in one change and
    nothing else; the row says "Starts the next cycle"; switching it off removes it."""
    board.open(TOKEN)

    board.first_switch(11).click()
    board.settled()
    assert board.github.labels(11) == {"feature", "P2", "do-first"}
    assert board.github.issues[11]["milestone"] == M1
    assert board.github.writes == [
        {
            "method": "PATCH",
            "path": f"{REPO_PATH}/issues/11",
            "query": {},
            "authorization": f"Bearer {TOKEN}",
            "body": {"labels": ["feature", "P2", "do-first"]},
        }
    ]
    assert board.cycle(11) == "Yes\nStarts the next cycle"
    expect(board.first_switch(11)).to_be_checked()
    assert "6 planned for this dev cycle (1 to start with)" in board.summary()

    board.first_switch(11).click()
    board.settled()
    assert board.github.labels(11) == {"feature", "P2"}
    assert board.github.writes[-1]["body"] == {"labels": ["feature", "P2"]}
    assert board.cycle(11) == "Yes"
    expect(board.first_switch(11)).not_to_be_checked()
    assert len(board.github.writes) == 2
    assert board.notice().inner_text() == ""


def test_marked_tasks_come_first_and_can_be_filtered(board: Board) -> None:
    """#385 Done when, line 2: several tasks may be marked; with no click on a header they are
    on top of the "Yes" rows, by priority; the This dev cycle filter can show only them."""
    for number in (12, 11):  # P3 and P2
        board.github.issues[number]["labels"].append({"name": "do-first"})
    board.open()
    unmarked = [n for n in DEFAULT_ORDER if n not in (11, 12)]
    assert board.numbers() == [11, 12, *unmarked]
    assert "(2 to start with)" in board.summary()

    assert board.page.locator("#f-cycle option").all_inner_texts() == [
        "All",
        "Yes",
        "Yes, start with this",
        "No",
    ]
    board.set_filter("cycle", "first")
    assert board.numbers() == [11, 12]
    board.set_filter("cycle", "yes")  # "Yes" still shows every Yes row, marked or not
    assert sorted(board.numbers()) == YES_ROWS
    board.set_filter("cycle", "")
    board.page.locator("#f-title").fill("do-first")  # the label can be searched too
    assert board.numbers() == [11, 12]
    board.page.locator("#f-title").fill("")

    board.page.locator("thead tr.titles th").nth(CYCLE).click()  # sorted by the column
    assert board.numbers()[:2] == [12, 11]  # marked first (then newest first)
    assert set(board.numbers()[2:6]) == set(YES_ROWS) - {11, 12}


def test_the_mark_never_triages(board: Board) -> None:
    """#385 "nothing else on the issue changes": a task with a milestone, a priority,
    `needs-triage` and the mark keeps `needs-triage` when the mark is removed (only a milestone
    or priority choice, or "Mark as triaged", triages). The same for an untriaged S1 that got
    the label by hand on GitHub: the page says the mark changes nothing and only removes it."""
    for number in (16, 21):
        board.github.issues[number]["labels"].append({"name": "do-first"})
    board.open(TOKEN)
    assert board.cycle(16) == f"No\nwaiting for triage\n{SKIPPED}"
    assert board.row(16).get_by_role("button").all_inner_texts() == [
        "Mark as triaged",
        "Remove the mark",
    ]
    board.row(16).get_by_role("button", name="Remove the mark").click()
    board.settled()
    assert board.github.labels(16) == {"P2", "needs-triage"}
    assert board.github.writes[-1]["body"] == {"labels": ["P2", "needs-triage"]}
    assert board.cycle(16) == "No\nwaiting for triage"
    assert board.github.issues[16]["milestone"] == M1

    assert board.cycle(21) == f"Yes\nS1: fixed immediately\n{S1_MARKED}"
    assert board.first_switch(21).count() == 0
    assert "to start with" not in board.summary()  # the S1 is built anyway: not counted
    board.row(21).get_by_role("button", name="Remove the mark").click()
    board.settled()
    assert board.github.labels(21) == {"bug", "S1", "needs-triage"}
    assert board.cycle(21) == "Yes\nS1: fixed immediately"
    assert len(board.github.writes) == 2
    assert board.notice().inner_text() == ""


def test_a_marked_task_that_is_no_says_the_agents_skip_it(board: Board) -> None:
    """#385 Done when, line 1: a row that carries the label but is "No" has no switch; it
    says the agents will skip it and offers to remove the mark."""
    board.github.issues[14]["labels"].append({"name": "do-first"})  # in a later milestone
    board.open()
    assert board.cycle(14) == f"No\nnot the current milestone\n{SKIPPED}"
    assert board.first_switch(14).count() == 0
    assert board.row(14).get_by_role("button").count() == 0  # view only
    assert "to start with" not in board.summary()  # it doesn't count
    board.set_filter("cycle", "first")
    assert board.numbers() == []
    board.set_filter("cycle", "")

    board.save_token(TOKEN)
    board.row(14).get_by_role("button", name="Remove the mark").click()
    board.settled()
    assert board.github.labels(14) == {"P1"}
    assert board.github.writes[-1]["body"] == {"labels": ["P1"]}
    assert board.cycle(14) == "No\nnot the current milestone"
    assert board.row(14).get_by_role("button").count() == 0

    # A marked task that stops being a Yes here (its priority is removed) says so at once.
    board.first_switch(12).click()
    board.settled()
    board.priority_select(12).select_option("")
    board.settled()
    assert board.cycle(12) == f"No\nno priority\n{SKIPPED}"
    assert board.github.labels(12) == {"do-first"}  # the mark is not taken off behind his back


@pytest.mark.parametrize(
    ("refusal", "reason"),
    [
        ((403, "Resource not accessible by personal access token"), "Resource not accessible"),
        ((422, "Validation Failed"), 'Validation Failed. If the label "do-first" doesn\'t exist'),
        (None, "could not reach GitHub"),
    ],
    ids=["no-permission", "label-refused", "no-connection"],
)
def test_a_refused_start_with_this_says_so(
    board: Board, refusal: tuple[int, str] | None, reason: str
) -> None:
    """#385 Done when, line 4 ("a refusal"): GitHub refuses → "#N was not changed" and why;
    the switch is back where it was and the issue is untouched."""
    board.open(TOKEN)
    if refusal:
        board.github.refuse_writes = refusal
    else:
        board.github.offline = True
    board.first_switch(11).click()
    board.settled()
    assert "#11 was not changed" in board.notice().inner_text()
    assert reason in board.notice().inner_text()
    expect(board.first_switch(11)).not_to_be_checked()
    assert board.cycle(11) == "Yes"
    assert board.github.labels(11) == {"feature", "P2"}


def test_start_with_this_that_github_drops_or_that_no_longer_applies(board: Board) -> None:
    """#385: GitHub answers "OK" without adding the label (it does that for a label the token
    may not set) → the page says so and how to create the label once. And a task that stopped
    being a "Yes" on GitHub since the table was loaded is not marked."""
    board.open(TOKEN)
    board.github.ignore_writes = True
    board.first_switch(11).click()
    board.settled()
    message = board.notice().inner_text()
    assert "#11 was not changed" in message
    assert "did not make the change" in message
    assert 'If the label "do-first" doesn\'t exist in the repository yet, create it once' in message
    expect(board.first_switch(11)).not_to_be_checked()

    board.github.ignore_writes = False
    board.github.issues[10]["labels"].append({"name": "needs-decision"})
    writes_before = len(board.github.writes)
    board.first_switch(10).click()
    board.settled()
    message = board.notice().inner_text()
    assert "#10 was not changed" in message
    assert "no longer planned for this dev cycle (waiting for your decision)" in message
    assert len(board.github.writes) == writes_before
    assert board.cycle(10) == "No\nwaiting for your decision"
    assert board.first_switch(10).count() == 0
    assert board.github.labels(10) == {"bug", "P1", "needs-decision"}

    # A task that became an untriaged S1 on GitHub since the load: still "Yes" (fixed
    # immediately), but the mark would change nothing for it, so it isn't sent either.
    board.github.issues[26]["labels"] = [{"name": "S1"}, {"name": "needs-triage"}]
    writes_before = len(board.github.writes)
    board.first_switch(26).click()
    board.settled()
    message = board.notice().inner_text()
    assert "#26 was not changed" in message
    assert "now an untriaged S1, which is fixed immediately anyway" in message
    assert len(board.github.writes) == writes_before
    assert board.cycle(26).startswith("Yes")
    assert board.first_switch(26).count() == 0
    assert board.github.labels(26) == {"S1", "needs-triage"}


def test_start_with_this_while_saving_and_by_keyboard(board: Board) -> None:
    """#385: like the dropdowns, the switch is off and shows the choice while its change is on
    the way, and it works from the keyboard (Space) with the focus kept."""
    board.open(TOKEN)
    board.github.hold = {11}
    board.first_switch(11).click()
    expect(board.row(11)).to_have_class(re.compile("saving"))
    expect(board.first_switch(11)).to_be_disabled()
    expect(board.first_switch(11)).to_be_checked()
    board.page.locator("#f-title").fill("export")  # a redraw meanwhile
    expect(board.first_switch(11)).to_be_disabled()
    expect(board.first_switch(11)).to_be_checked()
    board.page.locator("#f-title").fill("")
    board.github.release()
    board.settled()
    expect(board.first_switch(11)).to_be_enabled()
    assert board.github.labels(11) == {"feature", "P2", "do-first"}

    board.first_switch(26).focus()
    board.page.keyboard.press("Space")
    board.settled()
    assert board.github.labels(26) == {"P3", "do-first"}
    expect(board.first_switch(26)).to_be_focused()
    board.page.keyboard.press("Space")
    board.settled()
    assert board.github.labels(26) == {"P3"}
    expect(board.first_switch(26)).to_be_focused()


def test_only_the_box_and_its_words_switch(board: Board) -> None:
    """QA on #389: a click in the empty space to the right of "Start with this" (the column is
    wider than the words) must not mark the task; a click on the words does."""
    board.open(TOKEN)
    label = board.row(11).locator("label.first")
    words = label.bounding_box()
    cell = board.cell(11, CYCLE).bounding_box()
    assert words and cell
    assert cell["width"] - words["width"] > 40  # there is empty space to miss into
    board.page.mouse.click(cell["x"] + cell["width"] - 14, words["y"] + words["height"] / 2)
    board.settled()
    expect(board.first_switch(11)).not_to_be_checked()
    assert board.github.writes == []

    board.page.mouse.click(words["x"] + words["width"] - 6, words["y"] + words["height"] / 2)
    board.settled()
    assert board.github.labels(11) == {"feature", "P2", "do-first"}


def test_focus_after_a_link_that_disappears_by_keyboard(board: Board) -> None:
    """QA on #386 and #389: "Mark as triaged" and "Remove the mark" are gone once they worked.
    By keyboard the focus then goes to what is left in that cell, else to the row's priority,
    not to the top of the page."""
    for number in (14, 16):
        board.github.issues[number]["labels"].append({"name": "do-first"})
    board.open(TOKEN)

    board.row(14).get_by_role("button", name="Remove the mark").focus()
    board.page.keyboard.press("Enter")
    board.settled()
    assert board.github.labels(14) == {"P1"}
    expect(board.priority_select(14)).to_be_focused()

    board.row(16).get_by_role("button", name="Remove the mark").focus()
    board.page.keyboard.press("Enter")
    board.settled()
    expect(board.row(16).get_by_role("button", name="Mark as triaged")).to_be_focused()
    board.page.keyboard.press("Enter")
    board.settled()
    assert board.github.labels(16) == {"P2"}
    expect(board.first_switch(16)).to_be_focused()

    # A link that is still there after a refusal keeps the focus.
    board.github.issues[14]["labels"].append({"name": "do-first"})
    board.page.get_by_role("button", name="Reload").click()
    board.wait_loaded()
    board.github.refuse_writes = (403, "Resource not accessible by personal access token")
    board.row(14).get_by_role("button", name="Remove the mark").focus()
    board.page.keyboard.press("Enter")
    board.settled()
    assert "#14 was not changed" in board.notice().inner_text()
    expect(board.row(14).get_by_role("button", name="Remove the mark")).to_be_focused()


# ---------------------------------------------------------------- the Overview tab


def overview(board: Board, title: str) -> list[list[str]]:
    """One table of the Overview tab as text: the column names, then the rows."""
    table = board.page.get_by_role("table", name=title, exact=True)
    rows: list[list[str]] = table.locator("tr").evaluate_all(
        "rows => rows.map(r => [...r.cells].map(c => c.innerText.trim()))"
    )
    return rows


NAME_1 = "1: our family and a few friends"
NAME_2 = "2: the chatbot answers well"


def test_overview_counts_open_tasks_and_prds_per_milestone(board: Board) -> None:
    """Overview: open tasks per milestone by priority and by type, with totals (the finished
    task isn't counted), and the PRDs of docs/prd/README.md; "Tasks" goes back to the table."""
    board.open()
    page = board.page
    page.get_by_role("tab", name="Overview").click()
    expect(page.locator("#tasks-panel")).to_be_hidden()
    assert overview(board, "Open tasks by priority") == [
        ["Milestone", "P1", "P2", "P3", "No priority", "Total"],
        [NAME_1, "2", "4", "3", "1", "10"],
        [NAME_2, "1", "0", "0", "1", "2"],
        ["7: Later ideas", "0", "0", "1", "0", "1"],
        ["No milestone", "0", "2", "1", "2", "5"],
        ["All", "3", "6", "5", "4", "18"],
    ]
    by_type = overview(board, "Open tasks by type")
    names = ["bug", "feature", "ui", "docs", "refactor", "test", "ci", "chore", "analysis"]
    assert by_type[0] == ["Milestone", *names, "Total"]
    assert by_type[1] == [NAME_1, "1", "1", "1", "2", "0", "0", "1", "3", "1", "10"]
    assert by_type[-1] == ["All", "3", "2", "3", "2", "1", "1", "1", "4", "1", "18"]

    prds = overview(board, "PRDs by milestone")
    assert [row[:2] for row in prds] == [
        ["Milestone", "Number"],
        [NAME_1, "2"],
        [NAME_2, "1"],
        ["7: Later ideas", "0"],
        ["Unknown milestone", "1"],
        ["No milestone", "1"],
        ["All", "5"],
    ]
    assert "0002: Bigger buttons · draft (questions open)" in prds[1][2]
    link = page.get_by_role("link", name="0001: Export “everything”")
    base = "https://github.com/yothad/baby-sleep-app/blob/dev/docs/prd/"
    assert link.get_attribute("href") == base + "0001-11-export.md"

    page.get_by_role("tab", name="Tasks").click()
    expect(page.locator("#overview")).to_be_hidden()
    assert board.numbers() == DEFAULT_ORDER


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        (f"{NAME_1}, P2", [11, 16, 17, 22]),
        ("No milestone, No priority", [21, 25]),
        ("All, ui", [23, 24, 26]),
        (f"{NAME_1}, total", [10, 11, 12, 15, 16, 17, 18, 20, 22, 26]),
    ],
)
def test_overview_number_opens_exactly_those_tasks(
    board: Board, label: str, expected: list[int]
) -> None:
    """Overview: a click on a number opens the Tasks tab with those tasks, whatever was
    filtered before."""
    board.open()
    board.page.locator("#f-title").fill("cache")
    board.page.get_by_role("tab", name="Overview").click()
    # A total is in both tables: the first one is enough.
    name = f"{len(expected)}: {label}"
    board.page.get_by_role("button", name=name, exact=True).first.click()
    assert sorted(board.numbers()) == expected
    expect(board.page.locator("#tasks-panel")).to_be_visible()
    expect(board.page.locator("#tab-tasks")).to_be_focused()
    board.page.keyboard.press("Control+ArrowRight")  # the browser's own shortcuts are left alone
    expect(board.page.locator("#tab-tasks")).to_be_focused()
    board.page.keyboard.press("ArrowRight")
    expect(board.page.locator("#tab-overview")).to_be_focused()
    expect(board.page.locator("#overview")).to_be_visible()


def test_overview_follows_a_change_and_a_reload(board: Board) -> None:
    """Overview: the numbers follow a change made in the table, and Reload while it is open;
    when GitHub refuses the reload no old number stays."""
    board.open(TOKEN)
    page = board.page
    board.priority_select(15).select_option("P1")
    board.settled()
    page.get_by_role("tab", name="Overview").click()
    assert overview(board, "Open tasks by priority")[1] == [NAME_1, "3", "4", "3", "0", "10"]

    board.github.issues[70] = issue(70, "fix: a new one", ("P1",), M1)
    for number in (23, 24, 26):  # no open ui task any more: its column stays, with zeros
        board.github.issues[number]["title"] = "chore: made up"
        board.github.issues[number]["labels"] = [{"name": "P3"}]
    page.get_by_role("button", name="Reload").click()
    board.wait_loaded()
    assert overview(board, "Open tasks by priority")[1] == [NAME_1, "4", "4", "3", "0", "11"]
    by_type = overview(board, "Open tasks by type")
    assert by_type[0][1:4] == ["bug", "feature", "ui"]
    assert by_type[-1][3] == "0"

    board.github.rate_limited = True
    page.get_by_role("button", name="Reload").click()
    expect(page.locator("#summary")).to_have_text("Could not load the tasks.")
    assert page.locator("#overview table").count() == 0
    page.get_by_role("tab", name="Tasks").click()
    expect(page.locator("#summary")).to_have_text("Could not load the tasks.")


@pytest.mark.parametrize("readme", [None, "# PRDs, listed in another way\n"])
def test_overview_says_when_the_prd_list_cannot_be_read(board: Board, readme: str | None) -> None:
    """Overview: a missing or changed PRD list is said above that table only; the tasks and
    the other two tables work."""
    board.github.prd_readme = readme
    board.open()
    assert board.numbers() == DEFAULT_ORDER
    assert board.notice().inner_text() == ""
    board.page.get_by_role("tab", name="Overview").click()
    expect(board.page.get_by_text("The PRD list could not be read.")).to_be_visible()
    assert overview(board, "PRDs by milestone") == [["Milestone", "Number", "PRDs"]]
    assert overview(board, "Open tasks by priority")[-1][-1] == "18"


# ---------------------------------------------------------------- closed tasks


@pytest.mark.parametrize("board", ["Asia/Jerusalem"], indirect=True)
def test_closed_tasks_show_sort_and_filter_by_the_day_they_were_closed(board: Board) -> None:
    """Closed tasks: after the open ones, the latest first, with the day on this computer's
    clock; the column sorts, and its filter leaves out what is still open."""
    now = datetime.now(UTC)
    for number, closed in [(80, now - timedelta(days=3)), (81, now - timedelta(days=20))]:
        board.github.issues[number] = issue(
            number, f"chore: made up {number}", ("P3",), M2, closed_at=closed.isoformat()
        )
    board.github.issues[31]["closed_at"] = "2026-11-01T22:30:00Z"  # already the 2nd in Israel
    board.open(TOKEN)
    page = board.page
    # By the closing day alone, whether done or not.
    board_order = [n for n in board.numbers() if n in (80, 32, 30, 31)]
    assert board_order == [80, 32, 30, 31]
    assert set(board.numbers()[-5:]) == {80, 81, 32, 30, 31}
    assert board.cell(31, CLOSED).inner_text() == "2 Nov 2026"
    assert board.cell(10, CLOSED).inner_text() == ""
    expect(board.milestone_select(80)).to_be_disabled()

    page.locator("#f-closed").select_option("7")
    assert board.numbers() == [80]
    page.locator("#f-closed").select_option("30")
    assert {80, 81} <= set(board.numbers())
    assert not {10, 31} & set(board.numbers())
    page.locator("#f-closed").select_option("older")
    assert 31 in board.numbers()
    assert not {10, 80, 81} & set(board.numbers())
    page.get_by_role("button", name="Clear filters").click()

    header = page.locator("thead tr.titles th").nth(CLOSED)
    header.click()
    assert board.numbers()[0] == 31  # the oldest first, and no open task above it
    header.click()  # the second click: the latest first
    assert header.get_attribute("aria-sort") == "descending"
    closed_rows = [n for n in board.numbers() if n in (30, 31, 32, 80, 81)]
    assert closed_rows == board.numbers()[:5]
    assert closed_rows[-1] == 31


def test_all_columns_fit_in_a_small_laptop_window(board: Board) -> None:
    """The table: at 1280 px wide every column is in view, without scrolling sideways."""
    board.page.set_viewport_size({"width": 1280, "height": 720})
    board.open()
    wrap = board.page.locator("#tasks-panel")
    assert wrap.evaluate("e => e.scrollWidth - e.clientWidth") <= 0
    # What makes room for real, longer names: the narrower milestone dropdown.
    assert board.milestone_select(10).evaluate("e => e.offsetWidth") == 210


def test_a_list_too_long_to_read_is_said(board: Board) -> None:
    """Closed tasks: the page stops after 5,000 items of one list, and then says so."""
    board.github.tags += [
        {"name": f"nightly-{n}", "commit": {"sha": "d" * 40}} for n in range(5000)
    ]
    board.open()
    assert "more than 5000 items" in board.notice().inner_text()
    assert board.numbers() == DEFAULT_ORDER


def test_every_page_of_the_closed_tasks_is_read_and_no_task_is_shown_twice(board: Board) -> None:
    """Closed tasks: all of them, also above 100; an issue closed between GitHub's two answers
    is in both lists and still has one row, as closed."""
    for number in range(100, 330):
        board.github.issues[number] = issue(
            number, f"chore: made up {number}", (), M1, closed_at="2026-11-05T09:00:00Z"
        )
    board.github.in_both_lists.add(10)
    board.open()
    assert len(board.numbers()) == 21 + 230
    assert len(set(board.numbers())) == 21 + 230
    assert board.status(10) == "Done"


# ---------------------------------------------------------------- changing the status (#513)

COMPLETED = {"state": "closed", "state_reason": "completed"}
NOT_PLANNED = {"state": "closed", "state_reason": "not_planned"}


@pytest.mark.parametrize(
    ("number", "choice", "body"),
    [
        (10, "Done", COMPLETED),
        (16, "Not done", NOT_PLANNED),  # waits for triage, with a milestone and a priority
        (31, "Open", {"state": "open"}),
        (32, "Open", {"state": "open"}),
        (31, "Not done", NOT_PLANNED),
        (32, "Done", COMPLETED),
    ],
)
def test_choosing_a_status_sends_one_change_and_nothing_else(
    board: Board, number: int, choice: str, body: dict[str, str]
) -> None:
    """Status: each choice is one request with the state and the reason; the labels
    (`do-first` and `needs-triage` too) and the milestone stay as they are."""
    board.github.issues[number]["labels"].append({"name": "do-first"})
    labels = board.github.labels(number)
    milestone = board.github.issues[number]["milestone"]
    board.open(TOKEN)
    board.status_select(number).select_option(choice)
    board.settled()

    assert [(w["path"], w["body"]) for w in board.github.writes] == [
        (f"{REPO_PATH}/issues/{number}", body)
    ]
    assert board.github.labels(number) == labels
    assert board.github.issues[number]["milestone"] == milestone
    assert board.status(number) == choice
    assert board.notice().inner_text().startswith(f"#{number} is now {choice}.")
    # The milestone and the priority can be changed only while it is open.
    for select in (board.milestone_select(number), board.priority_select(number)):
        expect(select).to_be_enabled(enabled=choice == "Open")
    expect(board.status_select(number)).to_be_enabled()
    if number in (31, 32) and choice != "Open":  # Done ↔ Not done: the closing day stays
        day = {31: "1 Dec 2026", 32: "13 Dec 2026"}[number]
        assert board.cell(number, CLOSED).inner_text() == day


def test_the_table_and_the_overview_follow_a_status(board: Board) -> None:
    """Status: the closing day is the one GitHub answered, and the order, the two yes/no
    columns, the counts and the Overview follow, without a reload."""
    board.open(TOKEN)
    lists_read = len(board.github.requests)
    board.status_select(10).select_option("Done")
    board.settled()
    assert board.cell(10, CLOSED).inner_text() == "20 Dec 2026"
    assert board.cell(10, RELEASE).inner_text() == "Yes"
    assert board.cell(10, CYCLE).inner_text() == "No"
    assert board.numbers() == [*DEFAULT_ORDER[1:18], 10, *DEFAULT_ORDER[18:]]  # the latest closed
    assert "17 open" in board.summary()
    assert "2 finished since v0.10.0" in board.summary()
    board.page.get_by_role("tab", name="Overview").click()
    assert overview(board, "Open tasks by type")[-1][:2] == ["All", "2"]  # bugs: 21 and 25
    board.page.get_by_role("tab", name="Tasks").click()

    board.status_select(31).select_option("Open")  # finished before the release
    board.settled()
    assert board.cell(31, CLOSED).inner_text() == ""
    assert board.numbers().index(31) < 18
    assert "18 open" in board.summary()

    board.page.get_by_role("tab", name="Overview").click()
    assert overview(board, "Open tasks by type")[-1][:2] == ["All", "3"]  # and 31
    read_again = [r for r in board.github.requests[lists_read:] if r["path"].endswith("/issues")]
    assert read_again == []


def test_a_filtered_out_row_is_said_and_undo_brings_it_back(board: Board) -> None:
    """Status: a row the filters no longer match leaves with a message and an Undo; Undo goes
    away once used, and at the next change."""
    board.open(TOKEN)
    board.set_filter("status", "open")
    board.status_select(10).select_option("Done")
    board.settled()
    expect(board.row(10)).to_have_count(0)
    assert (
        "#10 is now Done. It left the list, because of the filters." in board.notice().inner_text()
    )

    board.undo().click()
    expect(board.row(10)).to_have_count(1)
    board.settled()
    assert board.status(10) == "Open"
    assert board.github.writes[-1]["body"] == {"state": "open"}
    assert board.notice().inner_text() == "#10 is Open again."
    expect(board.undo()).to_have_count(0)

    board.status_select(10).select_option("Done")
    board.settled()
    expect(board.undo()).to_have_count(1)
    board.priority_select(11).select_option("P3")
    board.settled()
    assert board.notice().inner_text() == ""


@pytest.mark.parametrize("choice", ["Open", "Done"])
def test_undo_puts_back_a_duplicate(board: Board, choice: str) -> None:
    """Status: a duplicate shows as Not done, and Undo closes it as a duplicate again, not as
    "not planned". GitHub gives a reopened one a new closing day, and the message says so."""
    board.github.issues[32]["state_reason"] = "duplicate"
    board.open(TOKEN)
    assert board.status(32) == "Not done"
    board.status_select(32).select_option(choice)
    board.settled()
    board.undo().click()
    expect(board.undo()).to_have_count(0)
    board.settled()
    assert board.github.writes[-1]["body"] == {"state": "closed", "state_reason": "duplicate"}
    assert board.github.issues[32]["state_reason"] == "duplicate"
    assert board.status(32) == "Not done"
    new_day = " Its closing day is 20 Dec 2026." if choice == "Open" else ""
    assert board.notice().inner_text() == "#32 is Not done again." + new_day


@pytest.mark.parametrize("by_undo", [False, True])
def test_a_status_changed_on_github_meanwhile_is_not_overwritten(
    board: Board, by_undo: bool
) -> None:
    """Status: GitHub has another status than the row showed → nothing is sent, the row shows
    the real one and a message says so. The same for Undo."""
    board.open(TOKEN)
    if by_undo:
        board.status_select(10).select_option("Done")
        board.settled()
    writes = len(board.github.writes)
    board.github.issues[10].update(
        state="closed", state_reason="not_planned", closed_at="2026-12-16T09:00:00Z"
    )
    if by_undo:
        board.undo().click()
        expect(board.undo()).to_have_count(0)  # it would undo another change now
    else:
        board.status_select(10).select_option("Done")
    board.settled()
    assert len(board.github.writes) == writes
    assert "#10 was not changed. On GitHub it is Not done now" in board.notice().inner_text()
    assert board.status(10) == "Not done"
    assert board.cell(10, CLOSED).inner_text() == "16 Dec 2026"


def test_a_refused_status_says_why_and_shows_the_real_one(board: Board) -> None:
    """Status: refused, or answered "OK" and not made → the reason, the real status, no Undo."""
    board.open(TOKEN)
    board.github.refuse_writes = (403, "Resource not accessible by personal access token")
    board.status_select(10).select_option("Done")
    board.settled()
    assert "#10 was not changed. GitHub answered 403" in board.notice().inner_text()
    assert board.status(10) == "Open"
    expect(board.undo()).to_have_count(0)

    board.github.refuse_writes = None
    board.github.ignore_writes = True
    board.status_select(10).select_option("Done")
    board.settled()
    assert "did not make the change" in board.notice().inner_text()
    assert board.status(10) == "Open"
    expect(board.undo()).to_have_count(0)


def test_two_changes_that_end_together_keep_both_messages(board: Board) -> None:
    """Status: a change that ends while another one's message is shown doesn't hide it."""
    board.open(TOKEN)
    board.github.hold = {10, 11}
    board.status_select(10).select_option("Done")
    board.status_select(11).select_option("Not done")
    expect(board.page.locator("#rows tr.saving")).to_have_count(2)
    assert board.status(10) == "Done"  # the chosen one shows while it is on its way
    # Both must have been sent before they are answered.
    for _ in range(100):
        if len(board.github.writes) == 2:
            break
        board.page.wait_for_timeout(20)
    board.github.release()
    board.settled()
    assert "#10 is now Done." in board.notice().inner_text()
    assert "#11 is now Not done." in board.notice().inner_text()
    board.page.get_by_role("button", name="Undo the change of #10").click()
    expect(board.status_select(10)).to_have_value("open")
    board.settled()
    assert board.status(11) == "Not done"


def test_status_by_keyboard_keeps_the_place_in_a_long_list(board: Board) -> None:
    """Status, by keyboard: the focus stays on the row's dropdown while it is in view. When the
    row has moved out of view or is filtered out, the focus is on Undo and the list doesn't
    jump; Undo gives the focus back to the row."""
    for number in range(100, 160):
        board.github.issues[number] = issue(number, f"chore: made up {number}", ("P2",), M1)
    board.open(TOKEN)
    page = board.page
    wrap = page.locator("#tasks-panel")
    board.status_select(140).focus()
    before = wrap.evaluate("e => e.scrollTop")
    assert before > 0
    page.keyboard.press("ArrowDown")  # Open → Done: it goes below the open tasks
    expect(board.undo()).to_be_focused()
    board.settled()
    assert board.status(140) == "Done"
    assert abs(wrap.evaluate("e => e.scrollTop") - before) < 5

    page.keyboard.press("Enter")
    expect(board.status_select(140)).to_be_focused()
    assert board.status(140) == "Open"
    expect(board.status_select(140)).to_be_in_viewport()

    page.locator("#f-title").fill("made up 14")  # a short list: the row stays in view
    board.status_select(140).focus()
    page.keyboard.press("ArrowDown")
    board.settled()
    assert board.status(140) == "Done"
    expect(board.status_select(140)).to_be_focused()

    board.set_filter("status", "open")
    board.status_select(141).focus()
    page.keyboard.press("ArrowDown")
    expect(board.undo()).to_be_focused()
    expect(board.row(141)).to_have_count(0)


@pytest.mark.parametrize("field", ["status", "priority", "milestone"])
def test_a_connection_lost_after_sending_is_not_called_unchanged(board: Board, field: str) -> None:
    """Changing: GitHub made the change but its answer never arrived → the page says it can't
    tell, not "was not changed"; Reload shows what GitHub has."""
    board.open(TOKEN)
    board.github.lose_answers = True
    select, value = {
        "status": (board.status_select(10), "done"),
        "priority": (board.priority_select(10), "P3"),
        "milestone": (board.milestone_select(10), "2"),
    }[field]
    select.select_option(value)
    board.settled()
    message = board.notice().inner_text()
    assert "#10: The connection to GitHub was lost" in message
    assert "can't tell whether the change was made. Press Reload" in message
    assert "was not changed" not in message

    board.page.get_by_role("button", name="Reload").click()
    board.wait_loaded()
    expect(select).to_have_value(value)


def test_the_message_says_when_a_filtered_out_row_is_still_shown(board: Board) -> None:
    """Status: while another row is in use the changed row stays where it is, so the message
    doesn't say it left; it leaves the next time the table is drawn."""
    board.open(TOKEN)
    board.set_filter("status", "open")
    board.github.hold = {10}
    board.status_select(10).select_option("Done")
    expect(board.row(10)).to_have_class(re.compile("saving"))
    board.priority_select(11).focus()
    board.github.release()
    expect(board.undo()).to_have_count(1)
    expect(board.row(10)).to_have_count(1)
    assert "it leaves the list the next time the table is drawn" in board.notice().inner_text()
    assert "It left the list" not in board.notice().inner_text()


def test_a_failed_undo_can_be_tried_again(board: Board) -> None:
    """Status: when GitHub refuses an Undo, its button stays, also for a duplicate; when the
    answer got lost it may have worked, so there is no button, only "press Reload"."""
    board.github.issues[32]["state_reason"] = "duplicate"
    board.open(TOKEN)
    board.status_select(32).select_option("Open")
    board.settled()
    board.github.refuse_writes = (500, "Server Error")
    board.undo().click()
    expect(board.notice()).to_contain_text("#32 was not changed")
    expect(board.undo()).to_have_count(1)
    board.settled()

    board.github.refuse_writes = None
    board.undo().click()
    expect(board.notice()).to_contain_text("#32 is Not done again.")
    expect(board.undo()).to_have_count(0)
    assert board.github.issues[32]["state_reason"] == "duplicate"

    board.status_select(10).select_option("Done")
    board.settled()
    board.github.lose_answers = True
    board.undo().click()
    expect(board.notice()).to_contain_text("#10: The connection to GitHub was lost")
    expect(board.undo()).to_have_count(0)


@pytest.mark.parametrize(("width", "height"), [(1280, 600), (1280, 650), (1024, 600), (1280, 900)])
def test_a_refusal_is_in_view_in_a_low_window_with_the_help_open(
    board: Board, width: int, height: int
) -> None:
    """Changing: with the help open in a low window the message is in view without scrolling the
    page, and it covers neither the row in use nor the last row; the help itself can scroll."""
    for number in range(100, 160):
        board.github.issues[number] = issue(number, f"chore: made up {number}", ("P2",), M1)
    board.page.set_viewport_size({"width": width, "height": height})
    board.open(TOKEN)
    page = board.page
    page.locator("#help summary").click()
    board.github.refuse_writes = (403, "Resource not accessible by personal access token")

    for number in (140, board.numbers()[-1]):  # one in the middle, and the last row
        select = board.status_select(number)
        select.scroll_into_view_if_needed()
        before = select.bounding_box()
        select.select_option("dropped")
        expect(board.notice()).to_contain_text(f"#{number} was not changed. GitHub answered 403")
        board.settled()
        expect(board.notice()).to_be_in_viewport(ratio=1)
        assert page.evaluate("document.documentElement.scrollHeight <= window.innerHeight")
        frame = page.locator("#tasks-panel").bounding_box()
        message = board.notice().bounding_box()
        assert before and frame and message and frame["y"] + frame["height"] <= message["y"]
        # Nothing lies over the row: it can still be clicked, at most after scrolling the table.
        board.status_select(number).click(trial=True)
        if number == 140:
            assert board.status_select(number).bounding_box() == before

    last_line = page.locator("#help p").last
    last_line.scroll_into_view_if_needed()
    expect(last_line).to_be_in_viewport()


def test_undo_never_outlives_a_reload(board: Board) -> None:
    """Status: a change that ends during a Reload is said without an Undo, and an Undo whose
    status the row no longer has is refused."""
    board.open(TOKEN)
    board.github.hold = {10}
    board.status_select(10).select_option("Done")
    expect(board.row(10)).to_have_class(re.compile("saving"))
    board.page.get_by_role("button", name="Reload").click()
    expect(board.page.locator("#summary")).to_have_text("Loading…")
    board.github.release()
    board.wait_loaded()
    expect(board.notice()).to_contain_text("#10 is now Done.")
    expect(board.undo()).to_have_count(0)

    # The second guard. No click leads here, so the row's data is changed from the test.
    board.status_select(11).select_option("Done")
    board.settled()
    board.github.issues[11]["state_reason"] = "not_planned"
    board.page.evaluate("state.issues.find((t) => t.number === 11).status = 'dropped'")
    writes = len(board.github.writes)
    board.undo().click()
    expect(board.notice()).to_contain_text("On GitHub it is Not done now")
    assert len(board.github.writes) == writes
    expect(board.undo()).to_have_count(0)


def test_focus_after_an_undo_that_does_not_bring_the_row_back(board: Board) -> None:
    """Status, by keyboard: closed again today, the row doesn't match "closed over 30 days ago"
    any more; the focus goes to the Status filter, not to the start of the page."""
    board.github.issues[31]["closed_at"] = "2020-01-01T09:00:00Z"
    board.open(TOKEN)
    board.set_filter("closed", "older")
    board.status_select(31).focus()
    board.page.keyboard.press("ArrowUp")  # Done → Open
    expect(board.undo()).to_be_focused()
    board.github.closed_now = datetime.now(UTC).isoformat()
    board.page.keyboard.press("Enter")
    expect(board.notice()).to_contain_text("#31 is Done again.")
    expect(board.row(31)).to_have_count(0)
    expect(board.page.locator("#f-status")).to_be_focused()


def test_a_message_does_not_move_the_table(board: Board) -> None:
    """Status: the rows stay where they are when the message comes and goes, so a second click
    can't land on another task."""
    board.open(TOKEN)

    def top() -> float:
        box = board.row(10).bounding_box()
        assert box
        return box["y"]

    before = top()
    board.status_select(30).select_option("Not done")  # below #10, and it stays there
    board.settled()
    expect(board.undo()).to_be_in_viewport()
    assert top() == before
    board.page.get_by_role("button", name="Reload").click()
    board.wait_loaded()
    assert board.notice().inner_text() == ""
    assert top() == before


@pytest.fixture
def github_server() -> Iterator[tuple[FakeGitHub, str]]:
    """The fake GitHub behind a real local address, with GitHub's cache header: Playwright's
    interception (``Board``) turns the browser's cache off, so it can't show a stale answer."""
    github = FakeGitHub()

    class Handler(BaseHTTPRequestHandler):
        def answer(self) -> None:
            url = urlparse(self.path)
            text = self.rfile.read(int(self.headers.get("content-length") or 0))
            asked = {
                "method": self.command,
                "path": url.path,
                "query": parse_qs(url.query),
                "authorization": self.headers.get("authorization"),
                "body": json.loads(text) if text else None,
            }
            github.requests.append(asked)
            status, data, headers = (
                (200, None, {}) if self.command == "OPTIONS" else github._answer(asked)
            )
            body = json.dumps(data).encode()
            self.send_response(status)
            for name, value in {
                **CORS,
                **headers,
                "cache-control": "private, max-age=60",
                "content-type": "application/json",
                "content-length": str(len(body)),
            }.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_PATCH = do_OPTIONS = answer

        def log_message(self, *args: Any) -> None:
            """Quiet."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield github, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_the_browser_cache_never_shows_an_old_answer(
    browser: Browser, github_server: tuple[FakeGitHub, str], tmp_path: Path
) -> None:
    """GitHub lets a browser reuse an answer for a minute. Reload still shows what GitHub has,
    and the check before a change sees a change made on GitHub a moment ago."""
    github, address = github_server
    copy = tmp_path / "tasks.html"  # the same page, talking to the local address
    text = PAGE_FILE.read_text(encoding="utf-8")
    copy.write_text(text.replace("https://api.github.com", address), encoding="utf-8")
    context = browser.new_context(viewport={"width": 1400, "height": 900}, locale="en-US")
    context.set_default_timeout(WAIT_MS)
    page = context.new_page()
    # The token is there from the start, so the first load's answers are the ones to reuse.
    page.add_init_script(f"localStorage.setItem('baby-sleep-tasks.github-token', '{TOKEN}')")
    page.goto(copy.as_uri())
    status = page.get_by_label("Status of #10", exact=True)
    expect(status).to_have_value("open")

    status.select_option("done")
    expect(page.locator("#notice")).to_contain_text("#10 is now Done.")
    page.get_by_role("button", name="Reload").click()
    expect(page.locator("#notice")).to_be_hidden()
    expect(page.locator("#summary")).to_contain_text("17 open")
    expect(status).to_have_value("done")

    # Reopened on GitHub: the row still says Done, so choosing another status changes nothing.
    github._set_state(github.issues[10], {"state": "open"})
    writes = len(github.writes)
    status.select_option("dropped")
    expect(page.locator("#notice")).to_contain_text("On GitHub it is Open now")
    assert len(github.writes) == writes
    context.close()
