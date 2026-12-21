"""The big button sends the phone's tap time and retries once (#16).

The app's flows (tap time sent, one retry on 503 / no answer, none on 409 / 422, the 409
after a retry recognised as the same tap, cancel on a baby switch, the #117 Undo) run in node
with the real functions from ``app.js`` (``tests/js/tap_time_retry.test.cjs``; skipped where
node isn't installed, CI has it). The browser runs (EN + HE at 360 and 320 px) are listed in
the PR.

The #29 question on WAKE UP after the automatic-stop limit ("end it now, or at the automatic
stop time?") runs in the same node file; its server side is in ``test_auto_stop.py``.

The tests below pin what the app relies on:

* a start / stop with ``at`` stores exactly that time, to the millisecond, and the newest
  sleep in ``GET /sleep?limit=1`` gives it back as an instant (with its zone), so the app can
  tell its own tap from the other parent's;
* repeating a start or stop that was already saved is refused with 409 and the exact
  messages the app matches (``ALREADY_SLEEPING`` / ``NOT_SLEEPING`` in ``app.js``), and saves
  nothing twice;
* a fast phone clock's "in the future" refusals have the exact messages in the app's
  ``FUTURE_REFUSALS`` (the only ones it resends without a time), and the other parent's tap
  meanwhile gives the messages the retry checks against its first request having landed.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import World
from tests.helpers import NODE, STATIC, run_node_test, static_text

APP_JS = static_text("app.js")
TEST = Path(__file__).resolve().parent / "js" / "tap_time_retry.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_tap_time_and_retry_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)


def _js_strings(name: str) -> list[str]:
    """The string(s) of a top-level ``const name = ...`` in app.js (a list or one string)."""
    m = re.search(rf"^const {name} = (.*?);$", APP_JS, flags=re.M)
    assert m, name
    value = m.group(1)
    if value.startswith("["):
        return list(json.loads(value))
    return [json.loads(value.split(",")[0])]


def _js_const(name: str) -> str:
    """One string constant, also from a line declaring two (``const A = "..", B = "..";``)."""
    m = re.search(rf'\b{name} = ("[^"]*")', APP_JS)
    assert m, name
    return str(json.loads(m.group(1)))


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _tap(seconds_ago: float) -> str:
    """A tap time like the phone sends: UTC, milliseconds, ``Z``."""
    t = datetime.now(UTC) - timedelta(seconds=seconds_ago)
    return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _same_instant(a: str, b: str) -> bool:
    """Whether two ISO times are the same instant; both must carry their zone, since the app
    reads them with Date.parse (a time without a zone would be read on the phone's clock)."""
    pa, pb = datetime.fromisoformat(a), datetime.fromisoformat(b)
    assert pa.tzinfo is not None and pb.tzinfo is not None, (a, b)
    return pa == pb


def test_start_and_stop_keep_the_tap_time_to_the_millisecond(
    client: TestClient, world: World
) -> None:
    at = _tap(40)
    r = client.post(f"{_base(world)}/start", json={"at": at}, headers=world.mom)
    assert r.status_code == 201, r.text
    assert _same_instant(r.json()["start_at"], at)
    newest = client.get(f"{_base(world)}?limit=1", headers=world.mom).json()[0]
    assert _same_instant(newest["start_at"], at) and newest["end_at"] is None

    stop_at = _tap(1.5)
    r = client.post(f"{_base(world)}/stop", json={"at": stop_at}, headers=world.mom)
    assert r.status_code == 200, r.text
    assert _same_instant(r.json()["end_at"], stop_at)
    newest = client.get(f"{_base(world)}?limit=1", headers=world.mom).json()[0]
    assert _same_instant(newest["end_at"], stop_at)


def test_a_repeated_start_or_stop_is_refused_with_the_messages_the_app_matches(
    client: TestClient, world: World
) -> None:
    """A retry of a request that reached the server: 409, nothing saved twice."""
    at = _tap(10)
    first = client.post(f"{_base(world)}/start", json={"at": at}, headers=world.mom)
    assert first.status_code == 201
    again = client.post(f"{_base(world)}/start", json={"at": at}, headers=world.mom)
    assert again.status_code == 409
    assert again.json()["detail"] == _js_const("ALREADY_SLEEPING")

    stop_at = _tap(5)
    first = client.post(f"{_base(world)}/stop", json={"at": stop_at}, headers=world.mom)
    assert first.status_code == 200
    again = client.post(f"{_base(world)}/stop", json={"at": stop_at}, headers=world.mom)
    assert again.status_code == 409
    assert again.json()["detail"] == _js_const("NOT_SLEEPING")
    assert len(client.get(_base(world), headers=world.mom).json()) == 1


def test_future_refusals_are_the_only_ones_the_app_resends_without_a_time(
    client: TestClient, world: World
) -> None:
    """A fast phone clock: the start / stop in the future is refused with the messages in the
    app's FUTURE_REFUSALS, and the same tap without a time (the server's now) works."""
    seen: set[str] = set()
    future = _tap(-120)  # two minutes ahead of the server
    r = client.post(f"{_base(world)}/start", json={"at": future}, headers=world.mom)
    assert r.status_code == 409
    seen.add(r.json()["detail"])
    assert client.post(f"{_base(world)}/start", headers=world.mom).status_code == 201
    r = client.post(f"{_base(world)}/stop", json={"at": future}, headers=world.mom)
    assert r.status_code == 409
    seen.add(r.json()["detail"])
    assert client.post(f"{_base(world)}/stop", headers=world.mom).status_code == 200
    assert seen == set(_js_strings("FUTURE_REFUSALS"))


def test_the_other_parents_tap_meanwhile_gives_the_messages_the_retry_checks(
    client: TestClient, world: World
) -> None:
    """A retry after the other parent tapped on top: a stop before their new start, a start
    overlapping the sleep they ended. The app then checks whether its first request landed
    (review on #122), so these messages must be the ones it matches."""
    first = client.post(f"{_base(world)}/start", json={"at": _tap(600)}, headers=world.mom)
    assert first.status_code == 201
    stopped = client.post(f"{_base(world)}/stop", json={"at": _tap(300)}, headers=world.dad)
    assert stopped.status_code == 200
    r = client.post(f"{_base(world)}/start", json={"at": _tap(600)}, headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == _js_const("OVERLAPS")
    assert client.post(f"{_base(world)}/start", headers=world.dad).status_code == 201
    r = client.post(f"{_base(world)}/stop", json={"at": _tap(300)}, headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == _js_const("WAKE_BEFORE_START")


def test_app_messages_match_the_service_constants() -> None:
    """The messages the app matches are the service's named constants."""
    from baby_sleep.services import sleep as svc

    names = ("ALREADY_SLEEPING", "NOT_SLEEPING", "WAKE_BEFORE_START", "OVERLAPS")
    for name in (*names, "SLEEP_ENDED_MEANWHILE"):
        assert _js_const(name) == getattr(svc, name), name
    assert set(_js_strings("FUTURE_REFUSALS")) == {svc.START_IN_FUTURE, svc.END_IN_FUTURE}


def test_tap_refusals_have_the_apps_words_in_both_languages() -> None:
    """#253: the two start/stop refusals without a code ("already sleeping" / "not
    sleeping") are told apart by the service's own texts, and each has its words in
    en.json and he.json (the translation check only sees keys passed to ``t(...)``)."""
    from baby_sleep.services import sleep as svc

    m = re.search(r"^const TAP_REFUSAL_KEYS = new Map\(\[(.*)\]\);$", APP_JS, flags=re.M)
    assert m, "TAP_REFUSAL_KEYS"
    pairs = dict(re.findall(r'\[(\w+), "([\w.]+)"\]', m.group(1)))
    assert set(pairs) == {"ALREADY_SLEEPING", "NOT_SLEEPING"}
    assert {_js_const(n) for n in pairs} == {svc.ALREADY_SLEEPING, svc.NOT_SLEEPING}
    for lang in ("en", "he"):
        strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
        for key in pairs.values():
            assert strings.get(key), (lang, key)


def test_page_has_the_overdue_question() -> None:
    """The sheet WAKE UP opens on a sleep past its automatic-stop limit (#29), with its strings
    in English and Hebrew."""
    html = static_text("index.html")
    assert '<dialog id="overdue-dialog"' in html
    for el in ("overdue-question", "overdue-now", "overdue-limit", "overdue-cancel"):
        assert f'id="{el}"' in html, el
    locales = STATIC / "locales"
    for lang in ("en", "he"):
        strings = json.loads((locales / f"{lang}.json").read_text("utf-8"))
        assert "{dur}" in strings["overdue.question"] and "{time}" in strings["overdue.question"]
        assert "{time}" in strings["overdue.endAtLimit"], lang
        assert strings["overdue.endNow"] and strings["log.autoStopped"], lang
