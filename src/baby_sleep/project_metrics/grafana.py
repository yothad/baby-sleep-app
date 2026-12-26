"""Copy the dashboard files in ``grafana/dashboards/`` to Grafana (PRD 0004, answer 8).

The files in the repository are the source: a new or changed chart is a PR, and after it
merges into ``dev`` the session that merged it runs ``uv run baby-sleep
grafana-dashboards``. Each file is matched to a Grafana dashboard by its fixed ``uid``:
a missing one is created, a different one is replaced, an equal one is left alone. A
change made by hand in Grafana is therefore overwritten at the next copy; to keep it,
export the dashboard's JSON back into its file in a PR.

Authentication: none here. In the cloud environment ``baby-sleep-app`` the network proxy
adds the ``claude-dashboards`` service account's token to every request to the stack, so
the token is never in the repository, an environment variable or this process. Elsewhere
Grafana answers 401 and nothing changes.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

GRAFANA_URL = "https://tinymonorail3193.grafana.net"
# The repository's dashboard files, found from this file (src/baby_sleep/project_metrics/),
# so the command works from any folder of the checkout.
DASHBOARDS_DIR = Path(__file__).resolve().parents[3] / "grafana" / "dashboards"
FOLDER_UID = "baby-sleep-project"
FOLDER_TITLE = "Baby Sleep project"
# The name Yotam gives the Postgres data source in Grafana (docs/SETUP.md). Dashboards
# find it by this name through their ``metrics_db`` variable, because a data source made
# in Grafana's screens gets a random uid.
DATA_SOURCE_NAME = "baby-sleep-metrics"

# Grafana's own fields on a stored dashboard: never in a file, ignored when comparing.
SERVER_FIELDS = ("id", "version")
# Grafana's rule for a uid: letters, digits, "-" and "_", at most 40 characters.
UID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")

Action = Literal["create", "update", "unchanged"]


class GrafanaError(Exception):
    """A dashboard file that can't be sent, or an error answer from Grafana."""


@dataclass(frozen=True)
class Dashboard:
    """One dashboard file: its fixed ``uid``, its title and its whole JSON (``body``)."""

    path: Path
    uid: str
    title: str
    body: dict[str, Any]


@dataclass(frozen=True)
class Change:
    """What the copy did, or would do in a dry run, to one dashboard."""

    uid: str
    title: str
    action: Action


def load_dashboards(folder: Path) -> list[Dashboard]:
    """Read every ``*.json`` file in ``folder``, in name order, and check each one.

    A file must be a JSON object with a valid ``uid`` and a ``title``, without Grafana's
    own ``id``/``version`` (left over when a dashboard is exported), and no two files may
    share a ``uid``. A folder with no file is an error, not "nothing to do": it almost
    always means the wrong folder.
    """
    paths = sorted(folder.glob("*.json"))
    if not paths:
        raise GrafanaError(f"no dashboard file (*.json) in {folder}")
    dashboards: list[Dashboard] = []
    for path in paths:
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise GrafanaError(f"{path.name}: not valid JSON ({e})") from e
        if not isinstance(body, dict):
            raise GrafanaError(f"{path.name}: expected a JSON object")
        uid, title = body.get("uid"), body.get("title")
        if not isinstance(uid, str) or not UID_PATTERN.match(uid):
            raise GrafanaError(f"{path.name}: needs a uid of up to 40 letters, digits, - or _")
        if not isinstance(title, str) or not title:
            raise GrafanaError(f"{path.name}: needs a title")
        leftovers = [field for field in SERVER_FIELDS if field in body]
        if leftovers:
            raise GrafanaError(f"{path.name}: remove Grafana's own field(s) {leftovers}")
        if any(d.uid == uid for d in dashboards):
            raise GrafanaError(f"{path.name}: the uid {uid!r} is used by another file")
        dashboards.append(Dashboard(path=path, uid=uid, title=title, body=body))
    return dashboards


class GrafanaClient:
    """The few calls of Grafana's HTTP API the copy needs (folders and dashboards)."""

    def __init__(
        self,
        base_url: str = GRAFANA_URL,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._http = httpx.Client(base_url=base_url, transport=transport, timeout=timeout)

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        """Send one request; return the JSON answer, or None when Grafana says 404."""
        try:
            response = self._http.request(method, path, json=body)
        except httpx.HTTPError as e:
            raise GrafanaError(f"{method} {path}: {e}") from e
        if response.status_code == 404:
            return None
        if response.is_error:
            # Grafana's error answers carry a short "message"; nothing secret in them.
            raise GrafanaError(f"{method} {path}: {response.status_code} {response.text[:200]}")
        return response.json()

    def get_folder(self, uid: str) -> dict[str, Any] | None:
        result: dict[str, Any] | None = self._call("GET", f"/api/folders/{uid}")
        return result

    def create_folder(self, uid: str, title: str) -> None:
        self._call("POST", "/api/folders", {"uid": uid, "title": title})

    def get_dashboard(self, uid: str) -> dict[str, Any] | None:
        """``{"dashboard": {...}, "meta": {"folderUid": ...}}``, or None if missing."""
        result: dict[str, Any] | None = self._call("GET", f"/api/dashboards/uid/{uid}")
        return result

    def save_dashboard(self, body: dict[str, Any], folder_uid: str) -> None:
        """Create or replace the dashboard with ``body["uid"]`` in ``folder_uid``."""
        self._call(
            "POST",
            "/api/dashboards/db",
            {
                "dashboard": body,
                "folderUid": folder_uid,
                "overwrite": True,  # the file wins over whatever Grafana has
                "message": "Copied from the repository (grafana/dashboards)",
            },
        )


class DashboardSync:
    """Make Grafana's dashboards in one folder equal to the files (create or update)."""

    def __init__(
        self,
        client: GrafanaClient,
        folder_uid: str = FOLDER_UID,
        folder_title: str = FOLDER_TITLE,
    ) -> None:
        self.client = client
        self.folder_uid = folder_uid
        self.folder_title = folder_title

    def run(self, dashboards: list[Dashboard], dry_run: bool = False) -> list[Change]:
        """Compare each file with Grafana and, unless ``dry_run``, send what differs.

        A dry run only reads (GET requests), so it shows what a real run would change.
        Dashboards in Grafana with no file are left alone: nothing is ever deleted.
        """
        if not dry_run and self.client.get_folder(self.folder_uid) is None:
            self.client.create_folder(self.folder_uid, self.folder_title)
        changes = []
        for dashboard in dashboards:
            action = self._action(dashboard)
            if action != "unchanged" and not dry_run:
                self.client.save_dashboard(dashboard.body, self.folder_uid)
            changes.append(Change(uid=dashboard.uid, title=dashboard.title, action=action))
        return changes

    def _action(self, dashboard: Dashboard) -> Action:
        stored = self.client.get_dashboard(dashboard.uid)
        if stored is None:
            return "create"
        in_grafana = {k: v for k, v in stored["dashboard"].items() if k not in SERVER_FIELDS}
        same_folder = stored.get("meta", {}).get("folderUid") == self.folder_uid
        return "unchanged" if in_grafana == dashboard.body and same_folder else "update"
