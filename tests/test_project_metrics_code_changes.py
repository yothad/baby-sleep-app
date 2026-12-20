"""Code changes: PRs merged into ``dev`` by day, kind, rounds and PRD (#380, PRD 0004).

No network and no database: the counting rules on their own, then the source read
through a fake GitHub (``tests/fake_github.py``) with synthetic PRs, comments and issues.
The definitions tested here are the ones in ``docs/PROJECT_METRICS.md`` ("Code changes").
"""

from datetime import UTC, date, datetime

import pytest

from baby_sleep.project_metrics.code_changes import (
    QA_MARKERS,
    REVIEW_MARKERS,
    CodeChangeRow,
    CodeChangesSource,
    MergedPR,
    aggregate,
    closed_issues,
    count_marked,
    first_line_marker,
    is_analysis,
    kind_from_title,
    links_prd,
)
from baby_sleep.project_metrics.github import GitHubClient, GitHubError
from tests.fake_github import FakeGitHub, FakePR

FIRST_DAY, LAST_DAY = date(2026, 11, 16), date(2026, 12, 20)
PRD_ISSUE_BODY = (
    "Slice 2 of 6 ([PRD 0002](https://github.com/example/repo/blob/dev/docs/prd/"
    "0002-310-quiet-night.md)). What it does: ..."
)


def utc(day: int, hour: int = 12, minute: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


# ---------- the rules ----------


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        ("fix(log): keep the time", "bug"),
        ("feat(ui): new tab bar", "feature"),
        ("feat!: breaking", "feature"),
        ("Fix: capital letter", "bug"),
        ("chore(db): add a check", None),
        ("refactor(app): merge CSS", None),
        ("docs(prd): PRD 0004", None),
        ('Revert "fix(log): keep the time"', None),
        ("fixed the thing", None),  # no Conventional Commits prefix
        ("", None),
    ],
)
def test_kind_from_title(title: str, kind: str | None) -> None:
    assert kind_from_title(title) == kind


def test_analysis_only_when_every_file_is_under_docs_analysis() -> None:
    assert is_analysis(["docs/analysis/2026-12-17-model-per-agent.md"])
    assert not is_analysis(["docs/analysis/a.md", "docs/BACKLOG.md"])
    assert not is_analysis(["docs/analysisX/a.md"])
    assert not is_analysis([])


@pytest.mark.parametrize(
    ("comment", "marker"),
    [
        ("Review: approve", "review: approve"),
        (
            "## Review: changes requested (round 2)\n\nMust fix: ...",
            "review: changes requested (round 2)",
        ),
        ("**QA: passed** (head abc)", "qa: passed** (head abc)"),
        ("\n\n  QA: failed\nsteps", "qa: failed"),
        ("", ""),
        (None, ""),
    ],
)
def test_first_line_marker_skips_headings_bold_and_spaces(comment: str | None, marker: str) -> None:
    assert first_line_marker(comment) == marker


def test_rounds_count_the_comments_not_the_numbers_written_in_them() -> None:
    """#372: "round 1" then "approve" is 2 rounds; security and other comments aren't."""
    comments = [
        "## Security & privacy: changes requested",
        "QA: passed (head 5058ba3)",
        "Review: changes requested (round 1)",
        "Review: approve",
        "A note that mentions Review: later in the line",
        "QA rounds: none needed",  # not "QA: pass..." / "QA: fail..."
        "**QA: reproduced** (the bug, before the fix)",  # a QA line without a verdict
        "QA: pass (head 1a2b3c)",  # the short form QA also writes (#350, #359)
    ]
    assert count_marked(comments, REVIEW_MARKERS) == 2
    assert count_marked(comments, QA_MARKERS) == 2


def test_closed_issues_reads_githubs_closing_keywords() -> None:
    assert closed_issues("Closes #380") == [380]
    assert closed_issues("fixes #12, resolves: #13 and closes #12 again") == [12, 13]
    assert closed_issues("Closes #<issue>\nSee #99") == []  # the template's placeholder
    assert closed_issues(None) == []


def test_links_prd_needs_a_file_under_docs_prd() -> None:
    assert links_prd(PRD_ISSUE_BODY)
    assert links_prd("Spec: docs/prd/0004-376-project-dashboards.md")
    assert not links_prd("Specs live in docs/prd/ (none for this one)")
    assert not links_prd("See docs/decisions/0017-bug-feature-chore-in-turn.md")
    assert not links_prd(None)


def test_aggregate_sums_per_day_kind_and_prd() -> None:
    day = date(2026, 12, 20)
    rows = aggregate(
        [
            MergedPR(day, "bug", False, review_rounds=2, qa_rounds=1),
            MergedPR(day, "bug", False, review_rounds=0, qa_rounds=0),
            MergedPR(day, "bug", True, review_rounds=1, qa_rounds=2),
        ]
    )
    assert rows == [
        CodeChangeRow(day=day, kind="bug", from_prd="no", prs=2, review_rounds=2,
                      reviewed_prs=1, qa_rounds=1, qa_prs=1),
        CodeChangeRow(day=day, kind="bug", from_prd="yes", prs=1, review_rounds=1,
                      reviewed_prs=1, qa_rounds=2, qa_prs=1),
    ]  # fmt: skip


# ---------- the source, through a fake GitHub ----------


@pytest.fixture
def github() -> FakeGitHub:
    """Synthetic PRs covering every case of #380's "Done when"."""
    fake = FakeGitHub()
    fake.issues = {
        310: PRD_ISSUE_BODY,
        320: "A bug report with no PRD.",
    }
    fake.prs = [
        FakePR(1, "fix(log): one", utc(10), body="Closes #320",
               comments=["Review: changes requested (round 1)", "Review: approve",
                         "**QA: passed**", "## Security & privacy: OK"]),
        FakePR(2, "feat(ui): two", utc(10), body="Closes #310",
               comments=["QA: failed", "QA: passed", "Review: approve"]),
        FakePR(3, "docs(analysis): three", utc(10),
               files=["docs/analysis/2026-12-10-a.md", "docs/analysis/data.csv"]),
        FakePR(4, "perf: four, an unknown prefix", utc(10), body="No issue closed"),
        FakePR(5, "chore(db): five, never reviewed", utc(10), body="Closes #999"),
        FakePR(6, "fix(app): late", utc(11, 23, 59)),
        FakePR(7, "fix(app): early", utc(12, 0, 1)),
        FakePR(8, "chore(release): into main", utc(12), base="main"),
        FakePR(9, "feat: closed, not merged", None, updated_at=utc(12)),
        FakePR(10, "fix: too old", utc(14, month=11), updated_at=utc(14, month=11)),
    ]  # fmt: skip
    return fake


def rows_by_key(rows: list[CodeChangeRow]) -> dict[tuple[date, str, str], CodeChangeRow]:
    return {(r.day, r.kind, r.from_prd): r for r in rows}


def test_each_pr_lands_in_its_kind_once_on_its_merge_day(github: FakeGitHub) -> None:
    rows = rows_by_key(CodeChangesSource(github.client()).rows(FIRST_DAY, LAST_DAY))
    day10 = date(2026, 12, 10)
    assert {k: r.prs for k, r in rows.items()} == {
        (day10, "bug", "no"): 1,  # 1
        (day10, "feature", "yes"): 1,  # 2: its issue links PRD 0002
        (day10, "analysis", "no"): 1,  # 3: every file under docs/analysis/
        (day10, "chore", "no"): 2,  # 4 (unknown prefix) and 5 (issue 999 doesn't exist)
        (date(2026, 12, 11), "bug", "no"): 1,  # 6, merged 23:59 UTC
        (date(2026, 12, 12), "bug", "no"): 1,  # 7, merged 00:01 UTC the next day
    }  # 8 (into main), 9 (not merged) and 10 (before the window) aren't counted


def test_rounds_and_the_review_average_leave_out_unreviewed_prs(github: FakeGitHub) -> None:
    rows = rows_by_key(CodeChangesSource(github.client()).rows(FIRST_DAY, LAST_DAY))
    day10 = date(2026, 12, 10)
    bug = rows[(day10, "bug", "no")]
    assert (bug.review_rounds, bug.reviewed_prs, bug.qa_rounds, bug.qa_prs) == (2, 1, 1, 1)
    feature = rows[(day10, "feature", "yes")]
    assert (feature.review_rounds, feature.qa_rounds) == (1, 2)
    chores = rows[(day10, "chore", "no")]
    # Two PRs, none reviewed: counted as PRs, left out of the average (0 / 0 = no point).
    assert (chores.prs, chores.review_rounds, chores.reviewed_prs, chores.qa_prs) == (2, 0, 0, 0)


def test_files_are_asked_only_for_prs_that_arent_fix_or_feat(github: FakeGitHub) -> None:
    CodeChangesSource(github.client()).rows(FIRST_DAY, LAST_DAY)
    asked = sorted(r.url.path for r in github.requests if r.url.path.endswith("/files"))
    assert asked == [f"/repos/example/repo/pulls/{n}/files" for n in (3, 4, 5)]


def test_the_pr_list_stops_at_the_first_page_older_than_the_window(github: FakeGitHub) -> None:
    """GitHub has years of PRs; the list is read only as far back as the window."""
    old = [FakePR(100 + i, "fix: old", utc(1 + i, month=10)) for i in range(10)]
    github.prs += old
    CodeChangesSource(github.client()).rows(FIRST_DAY, LAST_DAY)
    pages = [r for r in github.requests if r.url.path.endswith("/pulls")]
    # 9 PRs into dev, 2 a page: the window's PRs fill 5 pages; the 5th already ends with
    # an old PR, so none of the 10 October pages after it is read.
    assert len(pages) == 5


def test_the_workflow_token_is_sent_and_only_get_is_used(github: FakeGitHub) -> None:
    CodeChangesSource(github.client()).rows(FIRST_DAY, LAST_DAY)
    assert {r.method for r in github.requests} == {"GET"}
    assert {r.headers["Authorization"] for r in github.requests} == {"Bearer test-token"}


def test_github_refusing_raises_an_error_that_names_no_secret(github: FakeGitHub) -> None:
    github.fail_with = 403
    with pytest.raises(GitHubError) as error:
        CodeChangesSource(github.client()).rows(FIRST_DAY, LAST_DAY)
    assert str(error.value) == "GET /repos/example/repo/pulls: 403"


def test_only_the_owners_members_and_collaborators_comments_are_rounds(
    github: FakeGitHub,
) -> None:
    """The repository is public: a stranger's "Review: approve" or "QA: passed" isn't a
    round (#380, security review)."""
    github.prs = [
        FakePR(1, "fix(log): one", utc(10), comments=[
            ("Review: approve", "NONE"),
            ("QA: passed", "CONTRIBUTOR"),
            ("Review: changes requested (round 1)", "COLLABORATOR"),
            ("Review: approve", "MEMBER"),
            ("QA: failed", "OWNER"),
        ]),
    ]  # fmt: skip
    (row,) = CodeChangesSource(github.client()).rows(FIRST_DAY, LAST_DAY)
    assert (row.review_rounds, row.qa_rounds) == (2, 1)


def test_a_next_page_on_another_host_is_refused(github: FakeGitHub) -> None:
    """The token goes with every request, so a Link header naming another host isn't
    followed."""
    github.next_page_host = "evil.example.com"
    client = GitHubClient(repository="example/repo", token="t", transport=github.transport())
    with pytest.raises(GitHubError, match="the next page is on another host"):
        CodeChangesSource(client).rows(FIRST_DAY, LAST_DAY)
    assert {r.url.host for r in github.requests} == {"api.github.com"}
