"""The name a download is saved under on the phone (#61): ``tests/js/download_name.test.cjs``.

The server puts a name outside ASCII (Hebrew, Arabic, Cyrillic) in ``filename*=UTF-8''…`` and
an ASCII fallback in ``filename="…"``; ``downloadName()`` in app.js prefers the first, decoded.
The node test runs the real function. Skipped where node isn't installed (CI has it).
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "download_name.test.cjs"
APP_JS = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static" / "app.js"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_download_name_in_node() -> None:
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_downloads_use_download_name() -> None:
    """downloadFile() (Excel, CSV and the templates) takes its name from downloadName()."""
    js = APP_JS.read_text("utf-8")
    start = js.index("async function downloadFile(")
    body = js[start : js.index("\n}\n", start)]
    assert "downloadName(" in body
    assert 'filename="' not in body  # no second, older parser left behind


def test_service_worker_cache_was_bumped() -> None:
    """app.js changed, so phones must fetch a fresh copy (v51 was the version before #61)."""
    sw = (APP_JS.parent / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 52
