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
    "sync.dropped.otherSleep",
    "sync.notSaved",
    "sync.notSaved.one",
    "sync.why.access",
    "sync.why.future",
    "sync.why.refused",
    "sync.why.otherSleep",
    # Log out with taps waiting (#261).
    "logout.title",
    "logout.waiting",
    "logout.waiting.one",
    "logout.anyway",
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
        assert "{n}" in strings["sync.notSaved"], lang
        assert "{n}" in strings["logout.waiting"], lang
        # Each not-saved tap: its kind, time and why, in the order this language reads them.
        assert all(f"{{{v}}}" in strings["sync.notSavedItem"] for v in ("kind", "when", "why"))
    he = json.loads((STATIC / "locales" / "he.json").read_text("utf-8"))
    assert all(re.search(r"[֐-׿]", he[k]) for k in KEYS), "Hebrew, not English"


def test_status_line_and_service_worker() -> None:
    html = (STATIC / "index.html").read_text("utf-8")
    assert 'id="sync-status"' in html
    assert 'id="dropped-taps"' in html and 'id="dropped-dismiss"' in html
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 87, "bumped for the Log out question (#261)"
    assert 'id="logout-dialog"' in html and 'id="logout-anyway"' in html
    assert '"/tapqueue.js"' in sw, "the queue module works offline too"
    assert 'from "/tapqueue.js"' in APP_JS


# ---------- a waiting WAKE UP names the sleep it saw (Yotam on #231, question c) ----------


def test_a_waiting_wake_up_never_ends_the_other_parents_newer_sleep(
    client: TestClient, world: World
) -> None:
    """Mom's phone saw sleep 1 running and kept her WAKE UP offline. Meanwhile dad ended
    sleep 1 and started sleep 2. When mom's WAKE UP syncs, it names sleep 1, so the server
    refuses it (409 with a fixed code) instead of ending dad's sleep 2 at mom's tap time."""
    base = f"/api/babies/{world.baby_id}/sleep"
    first = client.post(f"{base}/start", json={"at": _tap(120)}, headers=world.mom).json()
    mom_wake = _tap(30)  # kept on mom's phone, not sent yet
    client.post(f"{base}/stop", json={"at": _tap(60)}, headers=world.dad)
    second = client.post(f"{base}/start", json={"at": _tap(20)}, headers=world.dad).json()

    r = client.post(
        f"{base}/stop", json={"at": mom_wake, "sleep_id": first["id"]}, headers=world.mom
    )
    assert r.status_code == 409
    assert r.json()["code"] == "different_sleep_open"
    assert r.json()["detail"] == "A different sleep is running now"
    still = client.get(f"{base}/status", headers=world.mom).json()
    assert still["is_sleeping"] and still["current"]["id"] == second["id"], (
        "dad's sleep is untouched"
    )


def test_a_wake_up_that_names_the_open_sleep_ends_it(client: TestClient, world: World) -> None:
    base = f"/api/babies/{world.baby_id}/sleep"
    sleep = client.post(f"{base}/start", json={"at": _tap(60)}, headers=world.mom).json()
    wake = _tap(5)
    r = client.post(f"{base}/stop", json={"at": wake, "sleep_id": sleep["id"]}, headers=world.mom)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == sleep["id"] and _same_instant(r.json()["end_at"], wake)


def test_a_wake_up_without_a_sleep_id_works_as_before(client: TestClient, world: World) -> None:
    """The field is optional: online taps and older app versions send no id."""
    base = f"/api/babies/{world.baby_id}/sleep"
    client.post(f"{base}/start", json={"at": _tap(60)}, headers=world.mom)
    assert client.post(f"{base}/stop", json={"at": _tap(5)}, headers=world.mom).status_code == 200
    client.post(f"{base}/start", headers=world.mom)
    assert client.post(f"{base}/stop", headers=world.mom).status_code == 200


def test_a_named_sleep_with_nothing_open_is_still_not_sleeping(
    client: TestClient, world: World
) -> None:
    """Already ended (maybe by this very tap, its answer lost): the usual "not sleeping", which
    the app checks against its own tap having landed."""
    base = f"/api/babies/{world.baby_id}/sleep"
    sleep = client.post(f"{base}/start", json={"at": _tap(60)}, headers=world.mom).json()
    wake = _tap(5)
    body = {"at": wake, "sleep_id": sleep["id"]}
    assert client.post(f"{base}/stop", json=body, headers=world.mom).status_code == 200
    again = client.post(f"{base}/stop", json=body, headers=world.mom)
    assert again.status_code == 409
    assert again.json() == {"detail": "Baby is not sleeping"}


def test_a_sleep_id_that_is_not_an_id_is_refused(client: TestClient, world: World) -> None:
    base = f"/api/babies/{world.baby_id}/sleep"
    client.post(f"{base}/start", json={"at": _tap(60)}, headers=world.mom)
    r = client.post(f"{base}/stop", json={"sleep_id": "nope"}, headers=world.mom)
    assert r.status_code == 422
    assert client.get(f"{base}/status", headers=world.mom).json()["is_sleeping"]
