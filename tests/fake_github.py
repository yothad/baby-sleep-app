"""A fake GitHub REST API for the project-metrics tests (#380). No network.

``FakeGitHub`` is an ``httpx.MockTransport`` handler that answers the few read-only calls
the collector makes (``project_metrics/github.py``): the list of PRs (filtered by base,
newest update first, in pages with a ``Link`` header like GitHub's), a PR's comments and
files, an issue, the comments of an issue that isn't a PR (the usage records, #381) and
the workflow runs created on a day (#382).
Its PRs, comments and issues are synthetic.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from baby_sleep.project_metrics.github import GitHubClient

REPO = "example/repo"


@dataclass
class FakePR:
    """A synthetic PR: what GitHub would list, plus its comments and files."""

    number: int
    title: str
    merged_at: datetime | None
    base: str = "dev"
    body: str = ""
    # A comment is its text (written by the repository's owner) or (text, GitHub's
    # author_association), e.g. ("Review: approve", "NONE") for a stranger.
    comments: list[str | tuple[str, str]] = field(default_factory=list)
    files: list[str] = field(default_factory=lambda: ["src/baby_sleep/app.py"])
    updated_at: datetime | None = None  # defaults to merged_at

    def listed(self) -> dict[str, Any]:
        """The PR as ``GET /pulls`` lists it (with a few fields the collector ignores)."""
        updated = self.updated_at or self.merged_at or datetime(2026, 1, 1, tzinfo=UTC)
        return {
            "number": self.number,
            "title": self.title,
            "body": self.body,
            "state": "closed",
            "user": {"login": "someone"},
            "updated_at": updated.isoformat().replace("+00:00", "Z"),
            "merged_at": self.merged_at.isoformat().replace("+00:00", "Z")
            if self.merged_at
            else None,
            "base": {"ref": self.base, "sha": "abc"},
        }


@dataclass
class FakeRun:
    """A synthetic workflow run (#382): its workflow file, when it was created, how long
    its last attempt ran and whether it has finished."""

    path: str | None
    created_at: datetime
    minutes: float = 0
    status: str = "completed"
    name: str = "Display Name (free text)"
    queued_seconds: int = 0  # between being created and starting

    def listed(self) -> dict[str, Any]:
        """The run as ``GET /actions/runs`` lists it (with fields the collector ignores)."""

        def stamp(at: datetime) -> str:
            return at.isoformat().replace("+00:00", "Z")

        started = self.created_at + timedelta(seconds=self.queued_seconds)
        return {
            "id": 123456789,
            "name": self.name,
            "path": self.path,
            "status": self.status,
            "conclusion": "success" if self.status == "completed" else None,
            "head_branch": "some-branch",
            "actor": {"login": "someone"},
            "created_at": stamp(self.created_at),
            "run_started_at": stamp(started),
            "updated_at": stamp(started + timedelta(minutes=self.minutes)),
        }


class FakeGitHub:
    """GitHub's API for one repository, in memory. ``fail_with`` makes every call fail."""

    def __init__(self, page_size: int = 2) -> None:
        self.prs: list[FakePR] = []
        self.issues: dict[int, str] = {}  # number -> body
        self.issue_labels: dict[int, list[str]] = {}  # number -> its labels' names
        # The comments of an issue that isn't a PR: number -> texts, or (text, GitHub's
        # author_association), as for a PR's comments. An unknown number has none.
        self.issue_comments: dict[int, list[str | tuple[str, str]]] = {}
        self.runs: list[FakeRun] = []  # workflow runs (#382)
        self.gone: dict[int, int] = {}  # number -> 410 (deleted) or 301 (moved away)
        self.unlisted: set[int] = set()  # not changed lately: not in the list of issues
        self.page_size = page_size  # small, so the tests go through several pages
        self.requests: list[httpx.Request] = []
        self.fail_with: int | None = None
        self.next_page_host: str | None = None  # a Link "next" URL on another host

    def client(self) -> GitHubClient:
        return GitHubClient(repository=REPO, token="test-token", transport=self.transport())

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_with:
            return httpx.Response(self.fail_with, json={"message": "refused"})
        path = request.url.path.removeprefix(f"/repos/{REPO}")
        parts = path.strip("/").split("/")
        if parts == ["pulls"]:
            return self._list_pulls(request)
        if parts == ["issues"]:
            assert request.url.params["state"] == "all" and request.url.params["since"]
            numbers = {*self.issues, *(pr.number for pr in self.prs)} - {*self.gone, *self.unlisted}
            return self._page(request, [self._issue(n) for n in sorted(numbers)])
        if parts == ["actions", "runs"]:
            return self._list_runs(request)
        if len(parts) == 3 and parts[0] == "issues" and parts[2] == "comments":
            number = int(parts[1])
            is_pr = any(pr.number == number for pr in self.prs)
            comments = self._pr(number).comments if is_pr else self.issue_comments.get(number, [])
            pairs = [(c, "OWNER") if isinstance(c, str) else c for c in comments]
            return self._json(
                [{"body": b, "author_association": a, "user": {"login": "x"}} for b, a in pairs]
            )
        if len(parts) == 3 and parts[0] == "pulls" and parts[2] == "files":
            pr = self._pr(int(parts[1]))
            return self._json([{"filename": f, "status": "added"} for f in pr.files])
        if len(parts) == 2 and parts[0] == "issues":
            number = int(parts[1])
            if number in self.gone:
                return httpx.Response(self.gone[number], json={"message": "Gone or moved"})
            known = number in self.issues or any(pr.number == number for pr in self.prs)
            if not known:
                return httpx.Response(404, json={"message": "Not Found"})
            return self._json(self._issue(number))
        return httpx.Response(404, json={"message": "Not Found"})

    def _issue(self, number: int) -> dict[str, Any]:
        """An issue, or a PR: GitHub answers for both, and says when it is a PR."""
        labels = [{"id": 1, "name": n} for n in self.issue_labels.get(number, [])]
        found: dict[str, Any] = {
            "number": number,
            "body": self.issues.get(number),
            "labels": labels,
        }
        for pr in self.prs:
            if pr.number == number:
                found |= {"body": pr.body, "pull_request": {"url": "https://api.github.com/x"}}
        return found

    def _pr(self, number: int) -> FakePR:
        return next(pr for pr in self.prs if pr.number == number)

    def _list_pulls(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        assert params["state"] == "closed"
        assert (params["sort"], params["direction"]) == ("updated", "desc")
        prs = [pr.listed() for pr in self.prs if pr.base == params.get("base", pr.base)]
        prs.sort(key=lambda p: p["updated_at"], reverse=True)
        return self._page(request, prs)

    def _page(self, request: httpx.Request, items: list[dict[str, Any]]) -> httpx.Response:
        """One page of a list, with GitHub's ``Link`` header when there is another."""
        params = request.url.params
        page = int(params.get("page", "1"))
        chunk = items[(page - 1) * self.page_size : page * self.page_size]
        headers = {}
        if page * self.page_size < len(items):
            next_url = request.url.copy_merge_params({"page": str(page + 1)})
            if self.next_page_host:
                next_url = next_url.copy_with(host=self.next_page_host)
            headers["Link"] = f'<{next_url}>; rel="next"'
        return httpx.Response(200, content=json.dumps(chunk), headers=headers)

    def _list_runs(self, request: httpx.Request) -> httpx.Response:
        """The runs created on the UTC day asked for, wrapped in an object like GitHub's."""
        params = request.url.params
        runs = [
            r.listed() for r in self.runs if r.created_at.date().isoformat() == params["created"]
        ]
        page = int(params.get("page", "1"))
        chunk = runs[(page - 1) * self.page_size : page * self.page_size]
        headers = {}
        if page * self.page_size < len(runs):
            next_url = request.url.copy_merge_params({"page": str(page + 1)})
            headers["Link"] = f'<{next_url}>; rel="next"'
        body = {"total_count": len(runs), "workflow_runs": chunk}
        return httpx.Response(200, content=json.dumps(body), headers=headers)

    @staticmethod
    def _json(data: Any) -> httpx.Response:
        return httpx.Response(200, json=data)
