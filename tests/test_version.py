"""The app's version is written in two places; they must never disagree.

`pyproject.toml` is what packaging and the release agent read, and
`baby_sleep.__version__` is what `/api/health` reports on the live app.
"""

import tomllib
from pathlib import Path

import baby_sleep

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def test_pyproject_and_package_versions_match() -> None:
    """A release bump that forgets one of the two files fails here."""
    project_version = tomllib.loads(PYPROJECT.read_text())["project"]["version"]
    assert baby_sleep.__version__ == project_version


def test_health_reports_the_package_version(client) -> None:  # type: ignore[no-untyped-def]
    """`/api/health` is how Yotam checks which release is live."""
    assert client.get("/api/health").json()["version"] == baby_sleep.__version__
