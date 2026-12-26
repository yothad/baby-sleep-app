"""Copying the dashboard files in ``grafana/dashboards/`` to Grafana (#379, PRD 0004).

No network: a fake Grafana (``httpx.MockTransport``) keeps folders and dashboards in
memory and answers the same few API calls the real one does. The tests check: a missing
dashboard is created, a changed one updated, matching files change nothing, the dry run
changes nothing, and the repository's own dashboard files are valid.
"""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from baby_sleep import cli
from baby_sleep.project_metrics.grafana import (
    DASHBOARDS_DIR,
    DATA_SOURCE_NAME,
    FOLDER_UID,
    DashboardSync,
    GrafanaClient,
    GrafanaError,
    load_dashboards,
)
from tests.metrics_db import dashboard_panels

ROOT = Path(__file__).resolve().parents[1]


class FakeGrafana:
    """Grafana's folder and dashboard API, in memory, like the real one stores them."""

    def __init__(self) -> None:
        self.folders: dict[str, dict[str, Any]] = {}
        self.dashboards: dict[str, dict[str, Any]] = {}
        self.writes: list[str] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.method == "GET" and path.startswith("/api/folders/"):
            folder = self.folders.get(path.removeprefix("/api/folders/"))
            return httpx.Response(200, json=folder) if folder else httpx.Response(404)
        if request.method == "POST" and path == "/api/folders":
            body = json.loads(request.content)
            self.folders[body["uid"]] = {"uid": body["uid"], "title": body["title"]}
            self.writes.append(f"folder {body['uid']}")
            return httpx.Response(200, json=self.folders[body["uid"]])
        if request.method == "GET" and path.startswith("/api/dashboards/uid/"):
            stored = self.dashboards.get(path.removeprefix("/api/dashboards/uid/"))
            return httpx.Response(200, json=stored) if stored else httpx.Response(404)
        if request.method == "POST" and path == "/api/dashboards/db":
            body = json.loads(request.content)
            dashboard = dict(body["dashboard"])
            old = self.dashboards.get(dashboard["uid"])
            # Grafana adds its own id and a version number that grows with each save.
            dashboard["id"] = 7
            dashboard["version"] = (old["dashboard"]["version"] + 1) if old else 1
            self.dashboards[dashboard["uid"]] = {
                "dashboard": dashboard,
                "meta": {"folderUid": body["folderUid"]},
            }
            self.writes.append(f"dashboard {dashboard['uid']}")
            return httpx.Response(200, json={"status": "success", "uid": dashboard["uid"]})
        return httpx.Response(500, json={"message": f"unexpected {request.method} {path}"})


def _write(folder: Path, uid: str, title: str, panels: int = 1) -> None:
    dashboard = {"uid": uid, "title": title, "panels": [{"id": i} for i in range(panels)]}
    (folder / f"{uid}.json").write_text(json.dumps(dashboard), encoding="utf-8")


def _sync(fake: FakeGrafana) -> DashboardSync:
    client = GrafanaClient("https://grafana.test", transport=httpx.MockTransport(fake))
    return DashboardSync(client)


def test_creates_the_folder_and_a_missing_dashboard(tmp_path: Path) -> None:
    _write(tmp_path, "one", "One")
    fake = FakeGrafana()
    changes = _sync(fake).run(load_dashboards(tmp_path))
    assert [(c.uid, c.action) for c in changes] == [("one", "create")]
    assert fake.writes == [f"folder {FOLDER_UID}", "dashboard one"]
    stored = fake.dashboards["one"]
    assert stored["meta"]["folderUid"] == FOLDER_UID
    assert stored["dashboard"]["title"] == "One"


def test_updates_a_changed_dashboard_and_leaves_a_matching_one(tmp_path: Path) -> None:
    _write(tmp_path, "one", "One")
    _write(tmp_path, "two", "Two")
    fake = FakeGrafana()
    _sync(fake).run(load_dashboards(tmp_path))
    fake.writes.clear()

    _write(tmp_path, "two", "Two", panels=2)
    changes = _sync(fake).run(load_dashboards(tmp_path))
    assert [(c.uid, c.action) for c in changes] == [("one", "unchanged"), ("two", "update")]
    assert fake.writes == ["dashboard two"]
    assert len(fake.dashboards["two"]["dashboard"]["panels"]) == 2


def test_changes_nothing_when_the_files_match(tmp_path: Path) -> None:
    _write(tmp_path, "one", "One")
    fake = FakeGrafana()
    _sync(fake).run(load_dashboards(tmp_path))
    fake.writes.clear()
    changes = _sync(fake).run(load_dashboards(tmp_path))
    assert [c.action for c in changes] == ["unchanged"]
    assert fake.writes == []


def test_a_hand_edit_in_grafana_is_overwritten(tmp_path: Path) -> None:
    """The files are the source (PRD answer 8): a change made in Grafana is replaced."""
    _write(tmp_path, "one", "One")
    fake = FakeGrafana()
    _sync(fake).run(load_dashboards(tmp_path))
    fake.dashboards["one"]["dashboard"]["title"] = "Edited by hand"
    changes = _sync(fake).run(load_dashboards(tmp_path))
    assert [c.action for c in changes] == ["update"]
    assert fake.dashboards["one"]["dashboard"]["title"] == "One"


def test_a_dashboard_in_another_folder_is_moved_back(tmp_path: Path) -> None:
    _write(tmp_path, "one", "One")
    fake = FakeGrafana()
    _sync(fake).run(load_dashboards(tmp_path))
    fake.dashboards["one"]["meta"]["folderUid"] = "somewhere-else"
    assert [c.action for c in _sync(fake).run(load_dashboards(tmp_path))] == ["update"]


def test_dry_run_reports_and_changes_nothing(tmp_path: Path) -> None:
    _write(tmp_path, "one", "One")
    fake = FakeGrafana()
    changes = _sync(fake).run(load_dashboards(tmp_path), dry_run=True)
    assert [(c.uid, c.action) for c in changes] == [("one", "create")]
    assert fake.writes == []
    assert all(r.method == "GET" for r in fake.requests)


def test_sends_no_authorization_header(tmp_path: Path) -> None:
    """The cloud environment's proxy adds the token; the script never holds one."""
    _write(tmp_path, "one", "One")
    fake = FakeGrafana()
    _sync(fake).run(load_dashboards(tmp_path))
    assert fake.requests
    assert all("authorization" not in r.headers for r in fake.requests)


def test_an_error_answer_stops_with_a_clear_message(tmp_path: Path) -> None:
    _write(tmp_path, "one", "One")

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "Permissions needed"})

    client = GrafanaClient("https://grafana.test", transport=httpx.MockTransport(refuse))
    with pytest.raises(GrafanaError, match="403"):
        DashboardSync(client).run(load_dashboards(tmp_path))


def test_load_refuses_a_file_without_uid_or_with_a_duplicate(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text(json.dumps({"title": "No uid"}), encoding="utf-8")
    with pytest.raises(GrafanaError, match=r"a\.json"):
        load_dashboards(tmp_path)
    (tmp_path / "a.json").write_text(json.dumps({"uid": "same", "title": "A"}), encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps({"uid": "same", "title": "B"}), encoding="utf-8")
    with pytest.raises(GrafanaError, match="same"):
        load_dashboards(tmp_path)


def test_load_refuses_a_folder_without_dashboard_files(tmp_path: Path) -> None:
    """An empty or wrong folder is an error, not a silent "nothing to do" (round 1)."""
    with pytest.raises(GrafanaError, match="no dashboard file"):
        load_dashboards(tmp_path)


def test_cli_finds_the_repository_dashboards_from_any_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The default folder is found from the code, not from the current directory."""
    fake = FakeGrafana()
    monkeypatch.setattr(cli, "grafana_transport", lambda: httpx.MockTransport(fake))
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli.app, ["grafana-dashboards", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "create  bsp-it-works" in result.output
    assert fake.writes == []


def test_cli_fails_on_a_folder_without_dashboard_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGrafana()
    monkeypatch.setattr(cli, "grafana_transport", lambda: httpx.MockTransport(fake))
    result = CliRunner().invoke(cli.app, ["grafana-dashboards", "--dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "no dashboard file" in result.stderr
    assert fake.requests == []


def test_load_refuses_a_file_with_grafanas_own_id(tmp_path: Path) -> None:
    """An exported dashboard keeps Grafana's ``id``; the files are matched by ``uid`` only."""
    (tmp_path / "a.json").write_text(
        json.dumps({"uid": "a", "title": "A", "id": 12}), encoding="utf-8"
    )
    with pytest.raises(GrafanaError, match="id"):
        load_dashboards(tmp_path)


def test_the_repository_dashboards_are_valid_and_use_the_metrics_data_source() -> None:
    """Every file in grafana/dashboards loads, and each panel reads the staging data source
    through the ``metrics_db`` variable, which picks it by name (Yotam creates it in the UI,
    so its uid isn't known in advance)."""
    assert DASHBOARDS_DIR == ROOT / "grafana" / "dashboards"
    dashboards = load_dashboards(DASHBOARDS_DIR)
    assert dashboards, "no dashboard file in the repository"
    for dashboard in dashboards:
        variables = {v["name"]: v for v in dashboard.body["templating"]["list"]}
        source = variables["metrics_db"]
        assert source["type"] == "datasource"
        assert source["query"] == "grafana-postgresql-datasource"
        assert source["regex"] == f"/^{DATA_SOURCE_NAME}$/"
        # A closed row holds its panels itself; it reads nothing.
        for panel in dashboard_panels(dashboard.body):
            assert panel["datasource"]["uid"] == "${metrics_db}"
            for target in panel["targets"]:
                assert "metrics." in target["rawSql"], "a panel reads outside the metrics schema"


def test_cli_dry_run_prints_the_plan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _write(tmp_path, "one", "One")
    fake = FakeGrafana()
    monkeypatch.setattr(cli, "grafana_transport", lambda: httpx.MockTransport(fake))
    result = CliRunner().invoke(
        cli.app, ["grafana-dashboards", "--dir", str(tmp_path), "--dry-run"]
    )
    assert result.exit_code == 0, result.output
    assert "create  one  One" in result.output
    assert "dry run" in result.output
    assert fake.writes == []
