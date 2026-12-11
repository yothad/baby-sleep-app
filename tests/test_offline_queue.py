"""The offline queue (#26): taps that couldn't be sent are kept on the phone and sent later.

The queue itself (order, baby and person per item, tap times kept, what is dropped and why)
runs in node from ``static/tapqueue.js`` (``tests/js/tap_queue.test.cjs``). The app's side
(when a tap is queued, the status line, the sync and its no-duplicate check) runs with the
real ``app.js`` functions in ``tests/js/tap_time_retry.test.cjs``; both are skipped where node
isn't installed (CI has it). The real browser, with the server unreachable, is in
``tests/e2e/test_offline_queue.py``.

The checks below pin what the queue relies on from the server, without any new database
column: a tap sent late keeps its own time; sending it again after it landed is refused with
the 409s the app recognises as its own tap; and the refusals that make the app drop a waiting
tap (access ended: 403/404) are real answers. Plus the wiring: strings in both languages, the
status line, the service worker.
"""

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import World

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
APP_JS = (STATIC / "app.js").read_text("utf-8")
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "tap_queue.test.cjs"
KEYS = (
    "sync.waiting",
    "sync.waiting.one",
    "sync.queued",
    "sync.queuedBehind",
    "sync.done",
    "sync.dropped.access",
    "sync.dropped.future",
    "sync.dropped.refused",
)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_queue_logic_in_node() -> None:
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


def _tap(minutes_ago: float) -> str:
    """A tap time like the phone keeps it: UTC, milliseconds, ``Z``."""
    t = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _same_instant(a: str, b: str) -> bool:
    return datetime.fromisoformat(a) == datetime.fromisoformat(b.replace("Z", "+00:00"))


def test_taps_sent_hours_late_keep_their_times_and_a_resend_saves_nothing_twice(
    client: TestClient, world: World
) -> None:
    """SLEEP and WAKE UP kept on the phone overnight, then sent in order (and sent again,
    as after a lost answer): one sleep, with the two tap times."""
    base = f"/api/babies/{world.baby_id}/sleep"
    start, stop = _tap(180), _tap(95)
    assert client.post(f"{base}/start", json={"at": start}, headers=world.mom).status_code == 201
    assert client.post(f"{base}/stop", json={"at": stop}, headers=world.mom).status_code == 200
    again_start = client.post(f"{base}/start", json={"at": start}, headers=world.mom)
    again_stop = client.post(f"{base}/stop", json={"at": stop}, headers=world.mom)
    # The messages the app matches as "this tap already landed" (mayHaveLanded in app.js).
    assert again_start.status_code == 409
    assert again_start.json()["detail"] == "Overlaps an existing sleep entry"
    assert again_stop.status_code == 409
    assert again_stop.json()["detail"] == "Baby is not sleeping"
    [sleep] = client.get(f"{base}?limit=2", headers=world.mom).json()
    assert _same_instant(sleep["start_at"], start)
    assert _same_instant(sleep["end_at"], stop)


def test_a_waiting_tap_for_a_baby_no_longer_shared_is_refused_for_real(
    client: TestClient, world: World
) -> None:
    """403/404 are real answers: the app drops the tap and says access ended."""
    base = f"/api/babies/{world.baby_id}/sleep"
    r = client.post(f"{base}/start", json={"at": _tap(10)}, headers=world.stranger)
    assert r.status_code in (403, 404)
    assert client.get(base, headers=world.mom).json() == []


def test_only_the_two_taps_are_ever_queued() -> None:
    """Edits and deletes are never kept for later: the one place that adds to the queue is
    the big button's keepTap, and the sync only POSTs start / stop."""
    assert APP_JS.count("tapQueue.add(") == 1
    keep = APP_JS[APP_JS.index("function keepTap") :]
    assert "tapQueue.add(" in keep[: keep.index("\n}\n")]
    send = APP_JS[APP_JS.index("async function sendQueued") :]
    send = send[: send.index("\n}\n")]
    assert "postStartOrStop(" in send and "PATCH" not in send and "DELETE" not in send


def test_strings_in_english_and_hebrew() -> None:
    for lang in ("en", "he"):
        strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
        for key in KEYS:
            assert strings.get(key), (lang, key)
        assert "{n}" in strings["sync.waiting"], lang
    he = json.loads((STATIC / "locales" / "he.json").read_text("utf-8"))
    assert all(re.search(r"[֐-׿]", he[k]) for k in KEYS), "Hebrew, not English"


def test_status_line_and_service_worker() -> None:
    html = (STATIC / "index.html").read_text("utf-8")
    assert 'id="sync-status"' in html
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 61
    assert '"/tapqueue.js"' in sw, "the queue module works offline too"
    assert 'from "/tapqueue.js"' in APP_JS
