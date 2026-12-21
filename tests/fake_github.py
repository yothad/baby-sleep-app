"""A fake GitHub REST API for the project-metrics tests (#380). No network.

``FakeGitHub`` is an ``httpx.MockTransport`` handler that answers the few read-only calls
the collector makes (``project_metrics/github.py``): the list of PRs (filtered by base,
newest update first, in pages with a ``Link`` header like GitHub's), a PR's comments and
files, an issue, and the comments of an issue that isn't a PR (the usage records, #381).
Its PRs, comments and issues are synthetic.
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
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


class FakeGitHub:
    """GitHub's API for one repository, in memory. ``fail_with`` makes every call fail."""

    def __init__(self, page_size: int = 2) -> None:
        self.prs: list[FakePR] = []
        self.issues: dict[int, str] = {}  # number -> body
        # The comments of an issue that isn't a PR: number -> texts, or (text, GitHub's
        # author_association), as for a PR's comments. An unknown number has none.
        self.issue_comments: dict[int, list[str | tuple[str, str]]] = {}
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
            body = self.issues.get(int(parts[1]))
            if body is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return self._json({"number": int(parts[1]), "body": body})
        return httpx.Response(404, json={"message": "Not Found"})

    def _pr(self, number: int) -> FakePR:
        return next(pr for pr in self.prs if pr.number == number)

    def _list_pulls(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        assert params["state"] == "closed"
        assert (params["sort"], params["direction"]) == ("updated", "desc")
        prs = [pr.listed() for pr in self.prs if pr.base == params.get("base", pr.base)]
        prs.sort(key=lambda p: p["updated_at"], reverse=True)
        page = int(params.get("page", "1"))
        chunk = prs[(page - 1) * self.page_size : page * self.page_size]
        headers = {}
        if page * self.page_size < len(prs):
            next_url = request.url.copy_merge_params({"page": str(page + 1)})
            if self.next_page_host:
                next_url = next_url.copy_with(host=self.next_page_host)
            headers["Link"] = f'<{next_url}>; rel="next"'
        return httpx.Response(200, content=json.dumps(chunk), headers=headers)

    @staticmethod
    def _json(data: Any) -> httpx.Response:
        return httpx.Response(200, json=data)
