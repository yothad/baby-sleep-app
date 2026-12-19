"""Small helpers shared by the test files (#129).

They used to be copied into each test file, word for word; now they live here once:

- ``STATIC``: the phone app's folder (``src/baby_sleep/static``);
- ``static_text(name)``: the text of a file in it, as many tests check the page, the scripts
  and the styles as text (``static_text("app.js")``);
- ``NODE`` and ``run_node_test(path)``: run one of the node tests in ``tests/js`` and fail with
  node's output unless every test in it passed. Tests that use it are skipped where node isn't
  installed (``@pytest.mark.skipif(NODE is None, ...)``); CI has node.

Tested by ``tests/test_helpers.py``.
"""

import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
NODE = shutil.which("node")


def static_text(name: str) -> str:
    """The text of ``src/baby_sleep/static/<name>``, read as UTF-8 (the files are UTF-8)."""
    return (STATIC / name).read_text("utf-8")


def run_node_test(test_file: Path, env: Mapping[str, str] | None = None) -> None:
    """Run ``node --test`` on ``test_file`` and fail unless it ran tests and all of them passed.

    The TAP reporter is asked for by name, because node's default reporter differs between
    versions (CI's node defaults to "spec") and the check below reads TAP's summary lines.
    "# pass 0" is refused too: a file whose tests were all skipped or never registered would
    otherwise pass silently. ``env`` replaces the environment (e.g. to set ``TZ``); by default
    node gets this process's environment.
    """
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(test_file)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=None if env is None else dict(env),
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout
