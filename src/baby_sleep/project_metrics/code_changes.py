"""Code changes: the PRs merged into ``dev`` per UTC day (#380, dashboard "2. Code changes").

Every definition here is written in plain words in ``docs/PROJECT_METRICS.md`` ("Code
changes"); a change to a rule changes that page in the same PR. In short, for each PR
merged into ``dev``:

- **kind**, from the title prefix: ``fix`` is a bug, ``feat`` a feature; a PR whose files
  are all under ``docs/analysis/`` is an analysis; anything else is a chore (PRD 0004,
  answer 3; decision 0017);
- **review rounds**: its comments whose first line starts with ``Review:``; **QA rounds**:
  those starting ``QA: pass`` or ``QA: fail`` (``passed``/``failed`` included). Only
  comments by the owner, members and collaborators count. Leading ``#``, ``*`` and spaces are
  skipped (``## Review: approve``, ``**QA: passed**``). The comments that exist are
  counted, not the round number written in them (#372 has "round 1" and "approve": 2);
- **from a PRD**: the issue it closes (``Closes #n``) links a file under ``docs/prd/``.

Stored per day, kind and from-a-PRD: counts and sums only, never a PR's number or text.
"""

import re
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt

from baby_sleep.project_metrics.github import GitHubClient, PullRequest

Kind = Literal["bug", "feature", "chore", "analysis"]
YesNo = Literal["yes", "no"]

# Only PRs into this branch count; release PRs into ``main`` don't (PRD answer 3).
COUNTED_BASE = "dev"
ANALYSIS_FOLDER = "docs/analysis/"
# PRs read from GitHub at the same time. Small, to stay far from GitHub's limits on
# concurrent requests; enough to keep the daily run short.
GITHUB_PARALLEL_REQUESTS = 6

# The Conventional Commits type at the start of a title: "fix(log): ...", "feat!: ...".
TITLE_TYPE = re.compile(r"^\s*([A-Za-z]+)(?:\([^)]*\))?!?:")
KIND_OF_TYPE: dict[str, Kind] = {"fix": "bug", "feat": "feature"}

# What may come before the marker on a comment's first line: Markdown headings (#), bold
# or italics (*) and spaces.
LEADING_DECORATION = re.compile(r"^[#*\s]+")
REVIEW_MARKERS = ("review:",)
# "pass" and "fail" also cover "passed" and "failed"; QA wrote "QA: pass (head ...)" too.
# A "QA:" line without a verdict ("QA: reproduced") isn't a round.
QA_MARKERS = ("qa: pass", "qa: fail")
# Only comments by people with a role in the repository count as rounds: the repository
# is public, so anyone could otherwise add "Review: approve" to a PR (#380, security
# review). GitHub's ``author_association`` of the comment says it.
COUNTED_AUTHORS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# GitHub's closing keywords followed by an issue number in the same repository
# ("Closes #380", "fixes: #12"). https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue
CLOSES_ISSUE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+#(\d{1,9})\b", re.IGNORECASE
)
# A link to a PRD file: "docs/prd/0002-....md", as a path or inside a GitHub URL.
PRD_LINK = re.compile(r"docs/prd/[\w.-]+\.md")


def kind_from_title(title: str) -> Kind | None:
    """``bug`` or ``feature`` from a ``fix``/``feat`` title, else None (look at the files)."""
    match = TITLE_TYPE.match(title)
    return KIND_OF_TYPE.get(match.group(1).lower()) if match else None


def is_analysis(filenames: Iterable[str]) -> bool:
    """True when the PR changed at least one file and all of them are under docs/analysis/."""
    names = list(filenames)
    return bool(names) and all(name.startswith(ANALYSIS_FOLDER) for name in names)


def first_line_marker(comment: str | None) -> str:
    """A comment's first line, lower-cased, without leading ``#``, ``*`` or spaces."""
    lines = (comment or "").strip().splitlines()
    return LEADING_DECORATION.sub("", lines[0]).lower() if lines else ""


def count_marked(comments: Iterable[str | None], markers: tuple[str, ...]) -> int:
    """How many comments have a first line that starts with one of ``markers``."""
    return sum(first_line_marker(c).startswith(markers) for c in comments)


def closed_issues(pr_body: str | None) -> list[int]:
    """The issue numbers a PR body closes with GitHub's keywords, in order, no repeats."""
    numbers = [int(n) for n in CLOSES_ISSUE.findall(pr_body or "")]
    return list(dict.fromkeys(numbers))


def links_prd(issue_body: str | None) -> bool:
    """True when an issue's body links a file under ``docs/prd/``."""
    return PRD_LINK.search(issue_body or "") is not None


@dataclass(frozen=True)
class MergedPR:
    """One merged PR reduced to what is counted. Never stored as it is."""

    day: date  # the UTC day it merged
    kind: Kind
    from_prd: bool
    review_rounds: int
    qa_rounds: int


class CodeChangeRow(BaseModel):
    """One row of ``metrics.code_changes``: one day, kind and from-a-PRD value."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    day: date
    kind: Kind
    from_prd: YesNo
    prs: PositiveInt
    review_rounds: NonNegativeInt
    reviewed_prs: NonNegativeInt
    qa_rounds: NonNegativeInt
    qa_prs: NonNegativeInt


def aggregate(prs: Iterable[MergedPR]) -> list[CodeChangeRow]:
    """Sum the PRs into rows per (day, kind, from a PRD), in that order.

    ``reviewed_prs`` counts the PRs with at least one review round, so a dashboard's
    average (``review_rounds / reviewed_prs``) leaves out PRs never reviewed (an
    analysis, a PRD draft); likewise ``qa_prs`` for QA.
    """
    sums: dict[tuple[date, Kind, YesNo], list[int]] = defaultdict(lambda: [0, 0, 0, 0, 0])
    for pr in prs:
        totals = sums[(pr.day, pr.kind, "yes" if pr.from_prd else "no")]
        totals[0] += 1
        totals[1] += pr.review_rounds
        totals[2] += pr.review_rounds > 0
        totals[3] += pr.qa_rounds
        totals[4] += pr.qa_rounds > 0
    return [
        CodeChangeRow(
            day=day,
            kind=kind,
            from_prd=from_prd,
            prs=t[0],
            review_rounds=t[1],
            reviewed_prs=t[2],
            qa_rounds=t[3],
            qa_prs=t[4],
        )
        for (day, kind, from_prd), t in sorted(sums.items())
    ]


class CodeChangesSource:
    """The collector's source for ``metrics.code_changes``, read from GitHub's API."""

    name = "code changes"
    table = "code_changes"
    row_model = CodeChangeRow

    def __init__(self, github: GitHubClient) -> None:
        self.github = github
        self._prd_of_issue: dict[int, bool] = {}

    def rows(self, first_day: date, last_day: date) -> list[CodeChangeRow]:
        """Rows for the PRs merged into ``dev`` from ``first_day`` to ``last_day`` (UTC)."""
        since = datetime.combine(first_day, time.min, tzinfo=UTC)
        counted = []
        for pr in self.github.merged_pulls(COUNTED_BASE, since):
            if pr.merged_at is None:
                continue
            day = pr.merged_at.astimezone(UTC).date()
            if day <= last_day:
                counted.append((pr, day))
        # Each PR needs one to three GitHub requests; asked a few at a time, a month of
        # PRs takes well under a minute instead of two (the run's budget is 3 minutes).
        with ThreadPoolExecutor(max_workers=GITHUB_PARALLEL_REQUESTS) as pool:
            merged = list(pool.map(lambda pair: self._reduce(*pair), counted))
        return aggregate(merged)

    def _reduce(self, pr: PullRequest, day: date) -> MergedPR:
        """One PR reduced to its kind, rounds and PRD flag (``day``: the UTC day it merged)."""
        kind = kind_from_title(pr.title)
        if kind is None:
            # Only PRs that aren't fix/feat need their files: fewer requests.
            files = self.github.changed_files(pr.number)
            kind = "analysis" if is_analysis(f.filename for f in files) else "chore"
        bodies = [
            c.body
            for c in self.github.comments(pr.number)
            if c.author_association in COUNTED_AUTHORS
        ]
        return MergedPR(
            day=day,
            kind=kind,
            from_prd=any(self._issue_links_prd(n) for n in closed_issues(pr.body)),
            review_rounds=count_marked(bodies, REVIEW_MARKERS),
            qa_rounds=count_marked(bodies, QA_MARKERS),
        )

    def _issue_links_prd(self, number: int) -> bool:
        """Whether issue ``number`` links a PRD; asked about once per issue per run.

        Two threads may ask for the same issue at the same moment; both get the same
        answer, so the cache needs no lock.
        """
        if number not in self._prd_of_issue:
            issue = self.github.issue(number)
            self._prd_of_issue[number] = issue is not None and links_prd(issue.body)
        return self._prd_of_issue[number]
