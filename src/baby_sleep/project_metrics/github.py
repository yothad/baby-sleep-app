"""Read-only calls to GitHub's REST API for the daily collector (#380, PRD 0004).

The collector reads this repository's merged PRs, their comments and the issues they
close, the usage records posted as comments on the records issue (#381) and the runs of
the repository's workflows (#382). In the
scheduled workflow it signs in with the workflow's own short-lived token
(``GITHUB_TOKEN``, read-only permissions); without a token it asks anonymously, which is
enough for a quick local ``--dry-run`` on the public repository (60 requests an hour).

Only what the counting needs is kept from each answer (the Pydantic models below); the
rest of GitHub's JSON is dropped at the boundary. Nothing here writes to GitHub.
"""

import os
from collections.abc import Iterator
from datetime import date, datetime
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

GITHUB_API = "https://api.github.com"
# The repository the collector counts. In GitHub Actions, ``GITHUB_REPOSITORY`` says it.
DEFAULT_REPOSITORY = "yothad/baby-sleep-app"
# GitHub's largest page: fewer requests, so the daily run stays well under its 3 minutes.
PAGE_SIZE = 100
# Not here (any more): never was, deleted, or moved to another repository.
GONE = frozenset({404, 410, 301})
# The labels that say what kind of task an issue is; of two, the first here counts.
ISSUE_KINDS: tuple[Literal["bug", "feature", "analysis"], ...] = ("bug", "feature", "analysis")


class GitHubError(Exception):
    """GitHub couldn't be reached, refused, or answered something unexpected.

    The message names the request and the status code only: never a token or a body.
    """


class _GitHubModel(BaseModel):
    """GitHub sends many more fields than these; the extra ones are ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class BranchRef(_GitHubModel):
    ref: str


class PullRequest(_GitHubModel):
    """A PR as the list of PRs gives it. ``merged_at`` is None for a PR closed unmerged."""

    number: int
    title: str
    body: str | None = None
    updated_at: datetime
    merged_at: datetime | None = None
    base: BranchRef


class Comment(_GitHubModel):
    """A comment and how its author relates to the repository (``OWNER``, ``NONE``, ...)."""

    body: str | None = None
    author_association: str | None = None


class ChangedFile(_GitHubModel):
    filename: str


class Label(_GitHubModel):
    name: str


class Issue(_GitHubModel):
    """An issue, or a PR: GitHub answers for both, and says which (``pull_request``)."""

    number: int
    body: str | None = None
    labels: list[Label] = []
    pull_request: dict[str, Any] | None = None

    @property
    def is_pull(self) -> bool:
        return self.pull_request is not None

    @property
    def kind(self) -> Literal["bug", "feature", "chore", "analysis"]:
        """The kind of task from the issue's labels; without one it is a chore (decision
        0017)."""
        names = {label.name for label in self.labels}
        for kind in ISSUE_KINDS:
            if kind in names:
                return kind
        return "chore"


class WorkflowRun(_GitHubModel):
    """One run of a workflow (#382). ``path`` is the workflow's file, such as
    ``.github/workflows/ci.yml``; ``run_started_at`` is when its last attempt started and
    ``updated_at`` when the run last changed (for a finished run: when it finished)."""

    path: str | None = None
    status: str | None = None
    created_at: datetime
    run_started_at: datetime | None = None
    updated_at: datetime


class GitHubClient:
    """The few read-only GET calls the collector needs, for one repository."""

    def __init__(
        self,
        repository: str | None = None,
        token: str | None = None,
        transport: httpx.BaseTransport | None = None,
        base_url: str = GITHUB_API,
        timeout: float = 30.0,
    ) -> None:
        self.repository = repository or os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPOSITORY
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(
            base_url=base_url, headers=headers, transport=transport, timeout=timeout
        )

    def _get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response | None:
        """One GET; None when what it asks for is ``GONE`` (a deleted issue, say)."""
        path = httpx.URL(url).path
        try:
            response = self._http.get(url, params=params)
        except httpx.HTTPError as e:
            raise GitHubError(f"GET {path}: {type(e).__name__}") from e
        if response.status_code in GONE:
            return None
        if response.is_error:
            raise GitHubError(f"GET {path}: {response.status_code}")
        return response

    def _pages(
        self, path: str, params: dict[str, Any], key: str | None = None
    ) -> Iterator[list[Any]]:
        """Each page of a list, following GitHub's ``Link: rel="next"`` header.

        Some lists come wrapped in an object (``{"total_count": 3, "workflow_runs":
        [...]}``); ``key`` names the field that holds the list.
        """
        url: str | None = f"/repos/{self.repository}{path}"
        page_params: dict[str, Any] | None = {**params, "per_page": PAGE_SIZE}
        while url:
            response = self._get(url, page_params)
            if response is None:
                raise GitHubError(f"GET {path}: not found")
            items = response.json()
            if key is not None and isinstance(items, dict):
                items = items.get(key)
            if not isinstance(items, list):
                raise GitHubError(f"GET {path}: expected a list")
            yield items
            url = response.links.get("next", {}).get("url")
            if url and httpx.URL(url).host != self._http.base_url.host:
                # The token goes with every request: never to a host GitHub's answer names.
                raise GitHubError(f"GET {path}: the next page is on another host")
            page_params = None  # the next page's URL already holds them

    def merged_pulls(self, base: str, since: datetime) -> list[PullRequest]:
        """PRs into ``base`` merged at ``since`` or later, newest change first.

        GitHub can't filter by merge time, so the closed PRs are read newest *update*
        first and the reading stops at the first page that ends before ``since``: a PR
        merged after ``since`` was also last updated after it.
        """
        found: list[PullRequest] = []
        params = {"state": "closed", "base": base, "sort": "updated", "direction": "desc"}
        for page in self._pages("/pulls", params):
            pulls = [_parse(PullRequest, item, "/pulls") for item in page]
            found += [p for p in pulls if p.merged_at is not None and p.merged_at >= since]
            if not pulls or pulls[-1].updated_at < since:
                break
        # The list was asked for one base; checked again so another branch never counts.
        return [p for p in found if p.base.ref == base]

    def comments(self, number: int, since: datetime | None = None) -> list[Comment]:
        """The comments of PR (or issue) ``number``, oldest first.

        With ``since``, only those written or last edited at that time or later.
        """
        path = f"/issues/{number}/comments"
        params = {"since": since.strftime("%Y-%m-%dT%H:%M:%SZ")} if since else {}
        return [_parse(Comment, c, path) for page in self._pages(path, params) for c in page]

    def changed_files(self, number: int) -> list[ChangedFile]:
        """The files PR ``number`` changed (GitHub lists up to 3,000)."""
        path = f"/pulls/{number}/files"
        return [_parse(ChangedFile, f, path) for page in self._pages(path, {}) for f in page]

    def workflow_runs(self, day: date) -> list[WorkflowRun]:
        """Every workflow run created on UTC ``day``, of any workflow and state.

        Asked one day at a time: GitHub returns at most 1,000 runs for one filter.
        """
        path = "/actions/runs"
        pages = self._pages(path, {"created": day.isoformat()}, key="workflow_runs")
        return [_parse(WorkflowRun, run, path) for page in pages for run in page]

    def issues(self, since: datetime) -> dict[int, Issue]:
        """The issues and PRs changed at ``since`` or later, open or closed, by number."""
        params = {"state": "all", "since": since.strftime("%Y-%m-%dT%H:%M:%SZ")}
        pages = self._pages("/issues", params)
        found = [_parse(Issue, item, "/issues") for page in pages for item in page]
        return {issue.number: issue for issue in found}

    def issue(self, number: int) -> Issue | None:
        """Issue or PR ``number``, or None if it doesn't exist (any more)."""
        response = self._get(f"/repos/{self.repository}/issues/{number}")
        return None if response is None else _parse(Issue, response.json(), "/issues")


def _parse[M: _GitHubModel](model: type[M], data: Any, path: str) -> M:
    """``data`` as ``model``, or a ``GitHubError`` that names the request only."""
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise GitHubError(f"GET {path}: unexpected answer ({e.error_count()} errors)") from e
