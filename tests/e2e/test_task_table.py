"""Browser tests for the task table, ``tools/tasks.html`` (PRD 0003, #374).

The page is opened from its file, as Yotam opens it, and **every request to api.github.com
is answered here** by ``FakeGitHub`` from made-up issues, milestones and tags. Nothing
reaches the real GitHub and no real token is used; a request to any other address fails the
test. These tests need Chromium only: no app server, no database.

Each test names the PRD's acceptance criteria it covers.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from playwright.sync_api import Browser, Locator, Page, Request, Route, expect

from tests.e2e.harness import WAIT_MS

PAGE_FILE = Path(__file__).resolve().parents[2] / "tools" / "tasks.html"
REPO_PATH = "/repos/yothad/baby-sleep-app"
# Made up: it only has to be recognisable in the requests the page sends.
TOKEN = "made-up-token-for-the-tests"
# What GitHub sends so a page on another address may read its answers.
CORS = {
    "access-control-allow-origin": "*",
    "access-control-allow-headers": "authorization, content-type, accept",
    "access-control-allow-methods": "GET, POST, PATCH, PUT, DELETE",
    "access-control-expose-headers": "x-ratelimit-remaining, x-ratelimit-limit",
}
RELEASE_SHA = "b" * 40
RELEASE_DATE = "2026-12-10T10:00:00Z"  # the commit of the newest version tag, v0.10.0
PRIORITIES = {"P1", "P2", "P3"}
# The columns of a row, in order.
NUM, NAME, TYPE, MILESTONE, PRIORITY, CYCLE, RELEASE, STATUS = range(8)

M1 = {"number": 1, "title": "Milestone 1: our family and a few friends", "state": "open"}
M2 = {"number": 2, "title": "Milestone 2: the chatbot answers well", "state": "open"}
M7 = {"number": 7, "title": "Later ideas", "state": "open"}  # a title in another form


def issue(
    number: int,
    title: str,
    labels: tuple[str, ...] = (),
    milestone: dict[str, Any] | None = None,
    *,
    closed_at: str | None = None,
    state_reason: str | None = None,
    updated_at: str | None = None,
    pull_request: bool = False,
) -> dict[str, Any]:
    """One issue as GitHub's API returns it (the fields the page reads)."""
    data: dict[str, Any] = {
        "number": number,
        "title": title,
        "html_url": f"https://github.com/yothad/baby-sleep-app/issues/{number}",
        "labels": [{"name": name} for name in labels],
        "milestone": milestone,
        "state": "closed" if closed_at else "open",
        "state_reason": state_reason or ("completed" if closed_at else None),
        "closed_at": closed_at,
        "updated_at": updated_at or closed_at or "2026-12-15T08:00:00Z",
    }
    if pull_request:
        data["pull_request"] = {"url": "https://api.github.com/made-up"}
    return data


XSS_TITLE = '<img src="x" onerror="window.hacked=1"> a title with HTML'


def standard_issues() -> list[dict[str, Any]]:
    """19 tasks (18 open, 1 finished since the release), plus what must not be shown."""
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
        issue(25, "fix: a prefix that is not a type", ("needs-triage",)),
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


DEFAULT_ORDER = [10, 22, 11, 26, 12, 21, 20, 17, 16, 18, 15, 14, 24, 23, 27, 13, 19, 25, 30]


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
        self.requests: list[dict[str, Any]] = []  # every request to api.github.com
        self.elsewhere: list[str] = []  # requests to any other address (there must be none)
        # Switches a test sets to make GitHub refuse:
        self.refuse_writes: tuple[int, str] | None = None  # (status, message) for every change
        self.offline_for_writes = False  # a change gets no answer at all
        self.writes_before_failing: int | None = None  # after this many changes, answer 500
        self.rate_limited = False  # the hourly limit is used up
        self.reject_token = False  # a request with a token gets 401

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
        method = request.method
        body = json.loads(request.post_data) if request.post_data else None
        self.requests.append(
            {
                "method": method,
                "path": url.path,
                "query": parse_qs(url.query),
                "authorization": request.headers.get("authorization"),
                "body": body,
            }
        )
        if method == "OPTIONS":  # the browser's permission check before a change
            route.fulfill(status=204, headers=CORS)
            return
        if method != "GET" and self.offline_for_writes:
            route.abort("internetdisconnected")
            return
        status, data, headers = self._answer(method, url.path, parse_qs(url.query), body, request)
        route.fulfill(
            status=status,
            headers={**CORS, **headers, "content-type": "application/json"},
            body=json.dumps(data),
        )

    def _answer(
        self, method: str, path: str, query: dict[str, list[str]], body: Any, request: Request
    ) -> tuple[int, Any, dict[str, str]]:
        if self.reject_token and request.headers.get("authorization"):
            return 401, {"message": "Bad credentials"}, {}
        if self.rate_limited:
            message = "API rate limit exceeded for 203.0.113.5."
            return 403, {"message": message}, {"x-ratelimit-remaining": "0"}
        if method != "GET":
            if self.refuse_writes:
                return self.refuse_writes[0], {"message": self.refuse_writes[1]}, {}
            if self.writes_before_failing is not None:
                if self.writes_before_failing == 0:
                    return 500, {"message": "Server Error"}, {}
                self.writes_before_failing -= 1
        assert path.startswith(REPO_PATH), f"a request outside the repository: {path}"
        rest = path[len(REPO_PATH) :]

        if method == "GET" and rest == "/milestones":
            return 200, self._page(self.milestones, query), {}
        if method == "GET" and rest == "/tags":
            return 200, self._page(self.tags, query), {}
        if method == "GET" and rest == f"/commits/{RELEASE_SHA}":
            return 200, {"sha": RELEASE_SHA, "commit": {"committer": {"date": RELEASE_DATE}}}, {}
        if method == "GET" and rest == "/issues":
            state = query["state"][0]
            found = [i for i in self.issues.values() if i["state"] == state]
            if "since" in query:  # GitHub's "since" is about the last update
                found = [i for i in found if i["updated_at"] >= query["since"][0]]
            return 200, self._page(found, query), {}

        match = re.fullmatch(r"/issues/(\d+)(/labels(?:/(.+))?)?", rest)
        if not match or int(match.group(1)) not in self.issues:
            return 404, {"message": "Not Found"}, {}
        found_issue = self.issues[int(match.group(1))]
        if not match.group(2):
            if method == "PATCH":
                assert body and set(body) <= {"milestone", "labels"}, f"not the page's: {body}"
                if "milestone" in body:
                    by_number = {m["number"]: m for m in self.milestones}
                    found_issue["milestone"] = by_number.get(body["milestone"])
                if "labels" in body:
                    found_issue["labels"] = [{"name": name} for name in body["labels"]]
            return 200, found_issue, {}
        # The label endpoints. The page as it is now doesn't use them (it changes an issue with
        # one PATCH); they are here so a version that does still gets GitHub's real behaviour.
        names = [label["name"] for label in found_issue["labels"]]
        if method == "POST":
            names += [name for name in body["labels"] if name not in names]
        elif method == "PUT":
            names = list(body["labels"])
        elif method == "DELETE":
            names = [name for name in names if name != unquote(match.group(3))]
        found_issue["labels"] = [{"name": name} for name in names]
        return 200, found_issue["labels"], {}

    @staticmethod
    def _page(items: list[dict[str, Any]], query: dict[str, list[str]]) -> list[dict[str, Any]]:
        """One page of a list, 30 at a time unless asked otherwise (at most 100), as GitHub."""
        per_page = min(int(query.get("per_page", ["30"])[0]), 100)
        start = (int(query.get("page", ["1"])[0]) - 1) * per_page
        return items[start : start + per_page]


class Board:
    """The task table open in a browser tab, talking to a ``FakeGitHub``."""

    def __init__(self, browser: Browser) -> None:
        self.github = FakeGitHub()
        self.context = browser.new_context(viewport={"width": 1400, "height": 900}, locale="en-US")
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

    def chosen(self, select: Locator) -> str:
        """The text of the option a dropdown shows."""
        return str(select.evaluate("s => s.options[s.selectedIndex].textContent"))

    def settled(self) -> None:
        """Wait until a change has finished: the row is grey ("saving") from the click until
        GitHub answered and the table was drawn again."""
        expect(self.page.locator("#rows tr.saving")).to_have_count(0)

    def cycle(self, number: int) -> str:
        """The "This dev cycle" cell: "Yes", or "No" and the reason on the next line."""
        return re.sub(r"\s*\n\s*", "\n", self.cell(number, CYCLE).inner_text().strip())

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
def board(browser: Browser) -> Iterator[Board]:
    """A fresh tab and a fresh fake GitHub per test. Fails the test if the page threw a
    JavaScript error or asked any address other than api.github.com for something."""
    b = Board(browser)
    yield b
    b.context.close()
    assert not b.page_errors, f"JavaScript errors on the page: {b.page_errors}"
    assert not b.github.elsewhere, f"requests to other addresses: {b.github.elsewhere}"


# ---------------------------------------------------------------- the table


def test_one_row_per_issue_view_only_without_a_token(board: Board) -> None:
    """The table, line 1: a row per issue and none per pull request, the eight columns, the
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
    ]
    assert board.cell(10, NUM).inner_text() == "#10"
    link = board.cell(10, NAME).get_by_role("link")
    assert link.inner_text() == "Night sleep is cut at midnight"
    assert link.get_attribute("href") == "https://github.com/yothad/baby-sleep-app/issues/10"
    assert board.cell(10, STATUS).inner_text() == "Open"

    assert page.locator("#tokenState").inner_text() == "View only"
    assert page.locator("#rows select:enabled").count() == 0
    assert page.locator("#rows select:disabled").count() == 2 * len(DEFAULT_ORDER)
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
    to open question 6 (20 Dec): there is a "ui" type, by the label or a "ui:" title."""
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
        25: "chore",  # "fix: …" with no label: only the label makes a bug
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
        16: "No\nwaiting for triage: it has a milestone and a priority; "
        "change either of them here (and back) to mark it as triaged",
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
    table, Done, Yes; open → No; closed before the tag or as "not planned" → not shown."""
    board.open()
    assert board.cell(30, STATUS).inner_text() == "Done"
    assert board.cell(30, RELEASE).inner_text() == "Yes"
    for number in (10, 13, 21):
        assert board.cell(number, RELEASE).inner_text() == "No"
    assert 31 not in board.numbers()  # closed before the release
    assert 32 not in board.numbers()  # closed as "not planned"
    # The newest version is v0.10.0 (10 > 2), not the last in the alphabet.
    assert "1 finished since v0.10.0 (2026-12-10)" in board.summary()
    asked_commits = [r["path"] for r in board.github.requests if "/commits/" in r["path"]]
    assert asked_commits == [f"{REPO_PATH}/commits/{RELEASE_SHA}"]


def test_no_version_tag_shows_only_open_issues(board: Board) -> None:
    """This release, line 3: no vX.Y.Z tag → only open issues, every row says No."""
    board.github.tags = [{"name": "before-redesign", "commit": {"sha": "c" * 40}}]
    board.open()
    assert sorted(board.numbers()) == sorted(n for n in DEFAULT_ORDER if n != 30)
    release_cells = board.page.locator(f"#rows tr td:nth-child({RELEASE + 1})").all_inner_texts()
    assert set(release_cells) == {"No"}
    assert "finished since" not in board.summary()


# ---------------------------------------------------------------- filters and order


def test_a_filter_under_every_column(board: Board) -> None:
    """Filters, line 1: a search box under Task (it also finds "#17" and a label's name) and
    a list starting with "All" under each of the other columns."""
    board.open()
    page = board.page
    # The filter row covers all eight columns: the search box sits under "#" and "Task".
    spans = page.locator("thead tr.filters th").evaluate_all("cells => cells.map(c => c.colSpan)")
    assert sum(spans) == 8
    assert page.locator("thead tr.filters th").first.locator("input#f-title").count() == 1
    for column in ("type", "milestone", "priority", "cycle", "release", "status"):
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
        ("priority", "none", [15, 21, 24, 25]),
        ("cycle", "yes", [10, 11, 12, 21, 22, 26]),
        ("release", "yes", [30]),
        ("status", "done", [30]),
    ]:
        board.set_filter(column, value)
        assert sorted(board.numbers()) == expected, (column, value)
        board.set_filter(column, "")


def test_filters_combine_and_clear(board: Board) -> None:
    """Filters, line 2: only rows that match every filter; "Showing 2 of 19 tasks"; the
    message when nothing matches; "Clear filters" shows everything again."""
    board.open()
    page = board.page
    board.set_filter("milestone", "1")
    board.set_filter("cycle", "no")
    assert sorted(board.numbers()) == [15, 16, 17, 18, 20, 30]
    board.set_filter("status", "open")
    board.set_filter("priority", "P2")
    assert sorted(board.numbers()) == [16, 17]
    assert board.summary().startswith("Showing 2 of 19 tasks")
    expect(page.locator("#empty")).to_be_hidden()

    page.locator("#f-title").fill("no task has this text")
    assert board.numbers() == []
    assert board.summary().startswith("Showing 0 of 19 tasks")
    expect(page.locator("#empty")).to_be_visible()
    assert page.locator("#empty").inner_text() == "No tasks match these filters."

    page.get_by_role("button", name="Clear filters").click()
    assert board.numbers() == DEFAULT_ORDER
    assert board.summary().startswith("Showing 19 of 19 tasks")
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
    assert board.summary().startswith("Showing 0 of 19 tasks")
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
    has a priority, also loses `needs-triage`, in the same single change. There is no
    separate "Mark as triaged"."""
    board.open(TOKEN)
    assert board.page.locator("#rows button").count() == 0
    assert board.page.get_by_text("Mark as triaged").count() == 0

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

    # Another priority for a task that already had both and was still waiting.
    board.priority_select(16).select_option("P3")
    board.settled()
    assert board.github.labels(16) == {"P3"}
    assert board.cycle(16) == "Yes"

    assert len(board.github.writes) == 3  # one change per choice
    assert board.notice().inner_text() == ""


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
        board.github.offline_for_writes = True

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
    board.github.offline_for_writes = False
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
    """Token, line 1: a saved token is stored in this browser, survives opening the page
    again and goes to api.github.com only; "Forget token" removes it; the page loads nothing
    (scripts, fonts, images) from any other address."""
    board.open()
    page = board.page
    assert board.stored_token() is None

    board.save_token(TOKEN)
    assert board.stored_token() == TOKEN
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

    page.get_by_role("button", name="GitHub token…").click()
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
    # The token window tells which token to make, and links to GitHub's page for it.
    page.get_by_role("button", name="GitHub token…").click()
    dialog = page.locator("#tokenDialog")
    expect(dialog).to_contain_text("fine-grained token")
    expect(dialog).to_contain_text("Issues: Read and write")
    assert dialog.get_by_role("link").get_attribute("href") == (
        "https://github.com/settings/personal-access-tokens/new"
    )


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

    # After the hour: Reload works and the message is gone.
    board.github.rate_limited = False
    board.page.get_by_role("button", name="Reload").click()
    expect(board.page.locator("#summary")).to_contain_text("Showing 19 of 19 tasks")
    assert board.notice().inner_text() == ""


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
    expect(board.page.locator("#summary")).to_contain_text("Showing 19 of 19 tasks")
    assert board.notice().inner_text() == ""
