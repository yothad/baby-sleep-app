"""Tokens per task: the runs of the usage records, the issue each belongs to, their table and
the panels (#510).

Everything here is made up: records written by hand or by the real script from small event
logs (``tests/test_period_usage.py``), and issues and PRs of a fake GitHub. The database tests
run on a local throwaway Postgres (``TEST_DATABASE_URL``) and are skipped without it.
"""

import json
import re
from datetime import UTC, date, datetime
from typing import Any

import psycopg
import pytest

from baby_sleep.project_metrics.agent_tokens import RECORDS_ISSUE
from baby_sleep.project_metrics.collector import Collector
from baby_sleep.project_metrics.grafana import DASHBOARDS_DIR
from baby_sleep.project_metrics.grafana_access import grafana_read_problem
from baby_sleep.project_metrics.schema import (
    apply_schema,
    environment_problems,
    label_value_problems,
    metrics_columns,
    privacy_problems,
)
from baby_sleep.project_metrics.task_tokens import TaskTokensRow, TaskTokensSource
from tests.fake_github import FakeGitHub, FakePR
from tests.metrics_db import Logins, dashboard_panels, needs_postgres
from tests.test_period_usage import nightly_thread, pu, record_of
from tests.test_token_counts import su

FIRST, TODAY = date(2026, 12, 20), date(2027, 1, 12)
OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"
MERGED = datetime(2027, 1, 2, tzinfo=UTC)
KINDS = ("nightly", "interactive")


def run(role: str, task: Any, sent: int, model: str = OPUS, **more: Any) -> dict[str, Any]:
    """One agent's run in a record: ``sent`` tokens, spread over the three counts."""
    return {"session_kind": "nightly", "role": role, "model": model, "task": task,
            "is_pr": False, "messages": 1, "input": 1, "cache_read": sent - 3, "cache_write": 2,
            **more}  # fmt: skip


def comment(*runs: dict[str, Any], day: int = 1, main: int = 1000, **changes: Any) -> str:
    """A period record that began on ``day`` January, with ``runs`` and the main session's own
    ``main`` tokens. Its rows are the sums of its runs, as the script writes them."""
    rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in [run("orchestrator", None, main), *runs]:
        row = rows.setdefault(
            (r["session_kind"], r["role"], r["model"]),
            {"session_kind": r["session_kind"], "role": r["role"], "model": r["model"],
             "messages": 0, "input": 0, "cache_read": 0, "cache_write": 0, "output": 7,
             "cost_usd": 0.1},
        )  # fmt: skip
        for key in ("messages", "input", "cache_read", "cache_write"):
            row[key] += r[key]
    record = {
        "kind": "period_usage",
        "since": f"2027-01-{day:02}T02:00:00Z",
        "until": f"2027-01-{day + 1:02}T01:00:00Z",
        "rows": list(rows.values()),
        "runs": list(runs),
        **changes,
    }
    return str(su.comment_body(f"{pu.MARKER}\nwords", record))


def github_with(*comments: str) -> FakeGitHub:
    """Issues 11 (a feature), 12 (a bug) and 13 (no label); PR 20 closes 11, 21 closes none,
    22 closes two, 23 closes a number that doesn't exist, 24 closes a PR."""
    github = FakeGitHub()
    github.issue_comments[RECORDS_ISSUE] = list(comments)
    github.issues = {11: "a synthetic body", 12: "", 13: ""}
    github.issue_labels = {11: ["P2", "feature"], 12: ["bug", "S3"], 13: ["agent"], 20: ["bug"]}
    bodies = {20: "Closes #11", 21: "Part of #11", 22: "Closes #11, closes #12",
              23: "Fixes #99", 24: "Closes #21"}  # fmt: skip
    github.prs = [FakePR(n, "feat: synthetic", MERGED, body=b) for n, b in bodies.items()]
    return github


def rows_of(*comments: str) -> list[TaskTokensRow]:
    return TaskTokensSource(github_with(*comments).client()).rows(FIRST, TODAY)


def links(rows: list[TaskTokensRow]) -> dict[int, tuple[int | None, str]]:
    return {r.github_number: (r.task_number, r.task_kind) for r in rows if r.github_number}


def asked(github: FakeGitHub) -> list[int]:
    """The numbers GitHub was asked about by themselves, one entry per request."""
    paths = [r.url.path.split("/") for r in github.requests]
    return [int(p[-1]) for p in paths if p[-2] == "issues"]


def lists(github: FakeGitHub) -> int:
    return sum(r.url.path.endswith("/issues") for r in github.requests)


# ---------- which task ----------


def test_a_run_counts_for_its_issue_or_the_one_its_pr_closes() -> None:
    """Whether the number is a PR is GitHub's answer, not the label's words. What leads to no
    issue, or to several, says so and is never guessed."""
    numbers = (11, 12, 13, 20, 21, 22, 23, 24, 98)
    rows = rows_of(comment(*(run("developer", n, 100 + n) for n in numbers)))
    assert links(rows) == {
        11: (11, "feature"),
        12: (12, "bug"),
        13: (13, "chore"),  # without a label: decision 0017
        20: (11, "feature"),  # the issue's kind, not the PR's
        21: (None, "not-linked"),
        22: (None, "no-single-task"),
        23: (None, "not-linked"),
        24: (None, "not-linked"),
        98: (None, "not-linked"),
    }
    assert {r.github_number: r.sent_tokens for r in rows if r.github_number} == {
        n: 100 + n for n in numbers
    }


def test_the_main_session_and_runs_without_a_number_are_apart() -> None:
    rows = rows_of(comment(run("qa", None, 50), run("qa", None, 60), main=1000))
    assert [(r.task_kind, r.role, r.sent_tokens) for r in rows] == [
        ("main-session", "orchestrator", 1000),
        ("no-single-task", "qa", 110),
    ]
    assert {(r.github_number, r.task_number) for r in rows} == {(0, None)}


def test_the_rows_add_up_to_the_records_input_and_cache_tokens() -> None:
    """On a record made by the real script, output left out."""
    record = record_of(nightly_thread())
    github = github_with(pu.comment_body(pu.render(record), record))
    github.issues[412] = ""
    rows = TaskTokensSource(github.client()).rows(FIRST, TODAY)
    total = record["total"]
    assert sum(r.sent_tokens for r in rows) == (
        total["input"] + total["cache_read"] + total["cache_write"]
    )
    assert {(r.role, r.github_number, r.sent_tokens) for r in rows if r.github_number} == {
        ("developer", 412, 5_000), ("qa", 490, 3_000)
    }  # fmt: skip
    assert {str(r.day) for r in rows} == {"2027-01-01"}


@pytest.mark.parametrize(
    "runs",
    [
        None,
        [],  # left out: too many agents for one comment
        "text",
        [{"task": "free text"}],
        [run("developer", 11, 100, input=-1)],
        [run("developer", 11, 100, input="1e400")],
        [run("developer", 2**70, 100)],
        [run("developer", 11, 101)],  # more than the role's own total
        [run("qa", 11, 100)],  # a role that isn't in the totals
    ],
)
def test_runs_that_are_missing_or_odd_are_not_used_and_no_token_is_lost(runs: Any) -> None:
    rows = rows_of(comment(run("developer", 11, 100), runs=runs))
    assert [(r.task_kind, r.role, r.task_number, r.sent_tokens) for r in rows] == [
        ("agent-not-known", "developer", None, 100),
        ("main-session", "orchestrator", None, 1000),
    ]


def test_only_labels_and_numbers_are_taken_from_a_record() -> None:
    odd = run("someone@example.com", 11, 100, model="two words", note="a note")
    row = next(r for r in rows_of(comment(odd)) if r.task_number)
    assert (row.role, row.model) == ("other", "other")


def test_each_use_is_counted_once_and_only_by_people_of_the_repository() -> None:
    """The same rules as for the agent tokens: an overlap, a stranger, a future record and the
    old form of record, which has no runs."""
    good = comment(run("developer", 11, 100))
    again = comment(run("developer", 11, 300), until="2027-01-02T02:00:00Z")
    old = json.loads(good.split("```json\n")[1].split("\n```")[0])
    old |= {"kind": "session_usage", "session": "0" * 16}
    session = su.comment_body("<!-- session-usage v1 -->\nwords", old)
    future = comment(run("developer", 11, 100), day=20)
    github = github_with(good, again, session, future, "a person's note")
    github.issue_comments[RECORDS_ISSUE].append((comment(run("qa", 11, 100), day=5), "NONE"))
    rows = TaskTokensSource(github.client()).rows(FIRST, TODAY)
    assert [r.sent_tokens for r in rows if r.task_number] == [300]


def test_a_deleted_or_moved_issue_and_an_absurd_number_are_not_linked() -> None:
    """None of them stops the source."""
    github = github_with(comment(*(run("developer", n, 100) for n in (12, 13, 20, 21))))
    github.gone = {11: 301, 12: 410, 13: 301}
    github.prs[1].body = "Closes #" + "1" * 5000
    rows = TaskTokensSource(github.client()).rows(FIRST, TODAY)
    assert links(rows) == dict.fromkeys((12, 13, 20, 21), (None, "not-linked"))


def test_an_issue_with_two_kinds_is_the_first_of_bug_feature_analysis() -> None:
    github = github_with(comment(run("developer", 11, 100), run("developer", 12, 100)))
    github.issue_labels = {11: ["feature", "bug"], 12: ["analysis", "feature"]}
    rows = TaskTokensSource(github.client()).rows(FIRST, TODAY)
    assert links(rows) == {11: (11, "bug"), 12: (12, "feature")}


def test_records_from_outside_the_days_are_left_out() -> None:
    """One began the day before the first day; one began after midnight in Israel, tomorrow's
    date, and ended before midnight UTC."""
    short = comment(run("qa", 11, 5), since="2027-01-12T22:30:00Z", until="2027-01-12T23:00:00Z")
    body = comment(run("developer", 11, 100), day=3)
    source = TaskTokensSource(github_with(body, short).client())
    assert {str(r.day) for r in source.rows(date(2027, 1, 3), TODAY)} == {"2027-01-03"}
    assert source.rows(date(2027, 1, 4), TODAY) == []


# ---------- few requests, and one kind per task ----------


def test_github_is_asked_for_one_list_and_only_for_what_is_not_in_it() -> None:
    runs = [run(role, n, 100) for role in ("developer", "qa") for n in (11, 20, 21, 98)]
    github = github_with(comment(*runs), comment(*runs, day=3))
    github.page_size = 100
    github.unlisted = {11}
    source = TaskTokensSource(github.client())
    assert links(source.rows(FIRST, TODAY))[20] == (11, "feature")
    assert (lists(github), sorted(asked(github))) == (1, [11, 98])
    # without a number in any record, nothing is asked
    github = github_with(comment(run("qa", None, 50)))
    TaskTokensSource(github.client()).rows(FIRST, TODAY)
    assert (lists(github), asked(github)) == (0, [])


@needs_postgres
@pytest.mark.parametrize("numbers", [(13, 20), (20, 13)])
def test_a_task_has_one_kind_when_its_label_is_corrected(
    admin: psycopg.Connection, numbers: tuple[int, int]
) -> None:
    """Between the issue's own run and the run of the PR that closes it, in both orders.
    Within the recomputed days every row follows; an older one keeps its kind, and the
    dashboard uses the newest."""
    github = github_with(comment(run("developer", numbers[0], 100)))
    github.prs[0].body = "Closes #13"
    source = TaskTokensSource(github.client())
    Collector(admin, [source]).run(date(2027, 1, 2))
    assert stored(admin) == {numbers[0]: (13, "chore")}
    github.issue_labels[13] = ["bug"]
    github.issue_comments[RECORDS_ISSUE].append(comment(run("qa", numbers[1], 300), day=9))

    Collector(admin, [source]).run(date(2027, 1, 10))
    assert stored(admin) == dict.fromkeys(numbers, (13, "bug"))

    admin.execute("UPDATE metrics.task_tokens SET task_kind = 'chore' WHERE role = 'developer'")
    found = results(admin)
    assert found[33] == [("bug", 1, 400)]
    assert [row[:3] for row in found[35]] == [(13, "bug", 400)]


@needs_postgres
def test_days_that_are_not_recomputed_any_more_keep_what_is_stored(
    admin: psycopg.Connection,
) -> None:
    github = github_with(comment(run("developer", 11, 100)))
    source = TaskTokensSource(github.client())
    Collector(admin, [source]).run(TODAY)
    github.issue_labels[11] = ["bug"]
    Collector(admin, [source]).run(date(2027, 3, 1))
    assert stored(admin) == {11: (11, "feature")}


def stored(conn: psycopg.Connection) -> dict[int, tuple[int | None, str]]:
    query = "SELECT DISTINCT github_number, task_number, task_kind FROM metrics.task_tokens"
    return {n: (task, kind) for n, task, kind in conn.execute(query).fetchall() if n}


@needs_postgres
def test_earlier_rows_stay_when_github_fails(admin: psycopg.Connection) -> None:
    github = github_with(comment(run("developer", 11, 100)))
    source = TaskTokensSource(github.client())
    assert [r.ok for r in Collector(admin, [source]).run(TODAY)] == [True]
    before = stored(admin)
    github.fail_with = 403
    assert [r.ok for r in Collector(admin, [source]).run(TODAY)] == [False]
    assert stored(admin) == before != {}


# ---------- the table ----------


@needs_postgres
def test_the_table_is_private_and_both_logins_work(logins: Logins) -> None:
    source = TaskTokensSource(github_with(comment(run("developer", 11, 100))).client())
    with logins.connect(logins.collector) as conn:
        for _ in range(2):  # a second run gives the same rows
            assert [r.rows for r in Collector(conn, [source]).run(TODAY)] == [2]
            assert grafana_read_problem(conn, logins.grafana) is None
        security = "SELECT relrowsecurity FROM pg_class WHERE oid = 'metrics.task_tokens'::regclass"
        assert conn.execute(security).fetchone() == (True,)
        columns = [c.name for c in metrics_columns(conn) if c.table == "task_tokens"]
        assert columns == list(TaskTokensRow.model_fields)
        assert privacy_problems(metrics_columns(conn)) == []
        assert environment_problems(conn) == []
        assert label_value_problems(conn) == []
    with logins.connect(logins.grafana) as conn:
        assert conn.execute("SELECT count(*) FROM metrics.task_tokens").fetchone() == (2,)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM metrics.task_tokens")


@needs_postgres
@pytest.mark.parametrize(
    ("task", "kind", "role"),
    [
        (None, "bug", "qa"),  # a kind of task without its task
        (11, "not-linked", "qa"),
        (11, "a kind", "qa"),
        (11, "bug", "John Smith"),
    ],
)
def test_the_table_refuses_what_is_not_a_task_or_a_label(
    admin: psycopg.Connection, task: int | None, kind: str, role: str
) -> None:
    apply_schema(admin)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "INSERT INTO metrics.task_tokens VALUES "
            "('2027-01-01', 'nightly', 11, %s, %s, %s, 'claude-opus-5-5', 5)",
            (task, kind, role),
        )


# ---------- the panels ----------

START = "istory starts with the first usage record after 26 Dec 2026"


def panels() -> dict[int, dict[str, Any]]:
    board = json.loads((DASHBOARDS_DIR / "agent-tokens.json").read_text())
    return {p["id"]: p for p in dashboard_panels(board) if 30 < p["id"] < 40}


def results(conn: psycopg.Connection, kinds: tuple[str, ...] = KINDS) -> dict[int, list[Any]]:
    found = {}
    for number, panel in panels().items():
        sql = panel["targets"][0]["rawSql"]
        sql = sql.replace("$__timeFilter(day)", "day BETWEEN '2026-12-20' AND '2027-01-31'")
        sql = sql.replace("$session_kind", ",".join(f"'{k}'" for k in kinds))
        assert "$" not in sql
        found[number] = conn.execute(sql).fetchall()
    return found


@needs_postgres
def test_the_panels_count_tasks_and_their_average_tokens(admin: psycopg.Connection) -> None:
    """Issue 11: 400 by developer (its label names the issue one night, its PR the other), 100
    by qa on sonnet. Issue 12: 200 by developer, 30 by an agent without a column."""
    first = comment(
        run("developer", 11, 100), run("qa", 20, 100, SONNET), run("developer", 12, 200),
        run("Explore", 12, 30), run("reviewer", 21, 40), run("reviewer", 22, 60),
        run("qa", None, 70), main=400,
    )  # fmt: skip
    by_day = run("developer", 20, 300, session_kind="interactive")
    second = comment(by_day, day=3, main=700)
    github = github_with(first, second)
    assert [r.ok for r in Collector(admin, [TaskTokensSource(github.client())]).run(TODAY)] == [
        True
    ]
    found = results(admin)
    assert found[31] == [("developer", 2, 300), ("Explore", 1, 30), ("qa", 1, 100)]
    assert found[32] == [(OPUS, 2, 315), (SONNET, 1, 100)]
    assert found[33] == [("bug", 1, 230), ("feature", 1, 500)]
    assert [(name, n) for name, n, _ in found[34]] == [
        ("Main session, no task of its own", 1100),
        ("Agents, on a task", 730),
        ("Agents, no single task", 130),
        ("Agents, number not linked to an issue", 40),
    ]
    assert sum(share for *_, share in found[34]) == pytest.approx(100)
    none = [None] * 7
    assert [row[:3] for row in found[35]] == [
        (11, "feature", 500), (12, "bug", 230),
        (22, "PR that closes several issues", 60), (21, "not linked to an issue", 40),
    ]  # fmt: skip
    heads = re.findall(r'AS "([^"]+)"', panels()[35]["targets"][0]["rawSql"])
    assert heads == ["Number", "Kind of task", "All agents", "PRD (spec)", "Developer", "Reviewer",
                     "Security", "QA", "Analyst", "Release", "Other agents"]  # fmt: skip
    assert found[35][0][3:] == (None, 400, None, None, 100, None, None, None)
    assert found[35][1][3:] == (None, 200, *none[:5], 30)
    assert all(sum(n or 0 for n in row[3:]) == row[2] for row in found[35])

    # the Sessions switch: the nights alone
    nightly = results(admin, ("nightly",))
    assert nightly[31][0] == ("developer", 2, 150)
    assert nightly[35][0][:3] == (12, "bug", 230)


@needs_postgres
def test_without_records_the_panels_are_empty_and_say_when_history_starts(
    admin: psycopg.Connection,
) -> None:
    apply_schema(admin)
    assert set(map(len, results(admin).values())) == {0}
    board = json.loads((DASHBOARDS_DIR / "agent-tokens.json").read_text())
    # the averages say that the largest part of the tokens isn't in them
    for number in (31, 32, 33, 35):
        assert "The main session's own tokens aren't in it" in panels()[number]["description"]
    title = next(p["title"] for p in board["panels"] if p["id"] == 30)
    assert START in title
    for number in (31, 32, 33, 34):
        assert START in panels()[number]["fieldConfig"]["defaults"]["noValue"]
    # there it would also fill every cell of a role that didn't work on the task
    assert "noValue" not in panels()[35]["fieldConfig"]["defaults"]


def test_the_table_of_tasks_has_a_column_for_every_agent_of_this_repository() -> None:
    folder = DASHBOARDS_DIR.parents[1] / ".claude" / "agents"
    sql = panels()[35]["targets"][0]["rawSql"]
    missing = {f.stem for f in folder.glob("*.md") if f"role = '{f.stem}'" not in sql}
    assert missing == {"usage-reader"}  # it reads logs for the token record, never for a task
