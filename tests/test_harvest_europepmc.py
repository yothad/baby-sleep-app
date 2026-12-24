"""The Europe PMC harvester survives slow answers and continues a stopped run (no network)."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

requests = pytest.importorskip("requests")  # the script is run with `uv run --with requests`

SCRIPT = Path(__file__).parents[1] / "scripts" / "harvest_europepmc.py"
XML = "<article><body><sec><title>Results</title><p>Slept longer.</p></sec></body></article>"


@pytest.fixture
def harvester(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("harvest_europepmc", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    return module


class FakeEuropePmc:
    """Three usable papers; ``slow`` says how many times each paper times out first."""

    def __init__(self, slow: dict[str, int] | None = None) -> None:
        self.slow = dict(slow or {})
        self.fetched: list[str] = []

    def get(self, url: str, params: Any = None, timeout: int = 0) -> SimpleNamespace:
        if url.endswith("/search"):
            papers = [
                {"pmcid": f"PMC{n}", "license": "cc by", "title": "Infant sleep"} for n in (1, 2, 3)
            ]
            data = {"hitCount": 3, "resultList": {"result": papers}}
            return SimpleNamespace(
                status_code=200, json=lambda: data, raise_for_status=lambda: None
            )
        pmcid = url.split("/")[-2]
        self.fetched.append(pmcid)
        if self.slow.get(pmcid, 0) > 0:
            self.slow[pmcid] -= 1
            raise requests.exceptions.ReadTimeout("slow")
        return SimpleNamespace(status_code=200, text=XML)


def run(
    harvester: ModuleType, monkeypatch: pytest.MonkeyPatch, api: FakeEuropePmc, *argv: str
) -> None:
    monkeypatch.setattr(harvester.requests, "get", api.get)
    monkeypatch.setattr("sys.argv", ["harvest_europepmc.py", *argv])
    harvester.main()


def saved(path: Path) -> list[str]:
    return [json.loads(line)["source_id"] for line in path.read_text("utf-8").splitlines()]


def test_slow_paper_is_tried_again_and_folder_is_created(
    harvester: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "new" / "folder" / "corpus.jsonl"
    api = FakeEuropePmc(slow={"PMC2": 1})
    run(harvester, monkeypatch, api, "--out", str(out))
    assert saved(out) == ["pmc:PMC1", "pmc:PMC2", "pmc:PMC3"]


def test_paper_that_never_answers_is_skipped_and_resume_gets_it(
    harvester: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "corpus.jsonl"
    run(harvester, monkeypatch, FakeEuropePmc(slow={"PMC2": 99}), "--out", str(out))
    assert saved(out) == ["pmc:PMC1", "pmc:PMC3"]

    api = FakeEuropePmc()
    run(harvester, monkeypatch, api, "--out", str(out), "--resume")
    assert api.fetched == ["PMC2"]
    assert sorted(saved(out)) == ["pmc:PMC1", "pmc:PMC2", "pmc:PMC3"]


def test_resume_drops_a_half_written_last_line(
    harvester: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "corpus.jsonl"
    out.write_text('{"source_id": "pmc:PMC1"}\n{"source_id": "pmc:PM', encoding="utf-8")
    api = FakeEuropePmc()
    run(harvester, monkeypatch, api, "--out", str(out), "--resume")
    assert api.fetched == ["PMC2", "PMC3"]
    assert saved(out) == ["pmc:PMC1", "pmc:PMC2", "pmc:PMC3"]
