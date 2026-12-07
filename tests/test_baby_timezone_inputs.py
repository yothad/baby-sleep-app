"""The sleep pickers read and write the baby's timezone, like the log (#12, #113).

The ``datetime-local`` pickers (Add/Edit, "Earlier…", Edit start time) used the phone's
timezone, while the log and the status line show the baby's. A parent in London typing
10:00 for a baby in Jerusalem saved a sleep the log showed at 12:00. ``static/app.js`` now
converts picker values with ``Intl.DateTimeFormat`` in ``state.baby.timezone``
(``zonedInput`` / ``fromBabyInput`` / ``toBabyInput``), including the prefill, ``max`` /
``min`` and the Save-time checks. A value that isn't a real time (a 5-digit year) gets
"Pick a time." instead of a silent ``RangeError`` (#113).

The behaviour runs in node with the real functions, a fake clock and a fake server
(``tests/js/baby_timezone_inputs.test.cjs``), once per phone timezone: the process's ``TZ``
is the phone's zone. Skipped where node isn't installed (CI has it). The Playwright runs
(EN + HE, 360 px and 320 px) are in the PR.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "baby_timezone_inputs.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("phone_tz", ["Europe/London", "America/New_York"])
def test_pickers_use_the_baby_timezone_in_node(phone_tz: str) -> None:
    """Babies in Jerusalem and New York, the phone in London or New York, DST edges included."""
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={**os.environ, "TZ": phone_tz},
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_no_picker_uses_the_phone_timezone_any_more() -> None:
    """The old phone-timezone helpers are gone, so no sheet can drift back to them."""
    js = (ROOT / "src" / "baby_sleep" / "static" / "app.js").read_text("utf-8")
    assert "getTimezoneOffset" not in js
    assert not re.search(r"\b(toLocalInput|fromLocalInput)\b", js)


def test_service_worker_cache_bumped() -> None:
    """Phones with the old app.js cached pick up the fix (v28 is #76/#18; this PR is v29)."""
    sw = (ROOT / "src" / "baby_sleep" / "static" / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 29
