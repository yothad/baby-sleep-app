"""Sleep refusals carry a fixed code the app translates (#112).

The Add / Edit sheet used to show the server's English text as it came, also in Hebrew, and
the two paths said the same thing differently ("end_at cannot be in the future" on Add,
"Wake-up time cannot be in the future" on Edit). Now every refusal the sheet can get has a
code, the same codes "Add several" already uses (``SleepBulkProblem.type``):

* a 422 from ``POST /sleep`` (the request's own times): the code is the problem's ``type``;
* a 409 (the times against the clock or the log): the code is ``code``, next to ``detail``.

The status codes and the 409 ``detail`` texts stay as they were, so nothing that reads them
breaks (the big button still matches the English text until #163 moves it to the codes).
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from baby_sleep.services.sleep import (
    END_IN_FUTURE,
    NOT_SLEEPING,
    OVERLAPS,
    START_IN_FUTURE,
    WAKE_BEFORE_START,
)
from tests.conftest import World


def _iso(minutes_from_now: int) -> str:
    """An ISO time n minutes from now (UTC; negative = ago), whole minutes like the picker."""
    at = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=minutes_from_now)
    return at.isoformat()


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _add(client: TestClient, world: World, start: int, end: int) -> Any:
    """POST /sleep with times n minutes from now; the response."""
    body = {"start_at": _iso(start), "end_at": _iso(end)}
    return client.post(_base(world), json=body, headers=world.mom)


def _one_problem(r: Any) -> dict[str, Any]:
    """The single problem of a 422."""
    assert r.status_code == 422, r.text
    [problem] = r.json()["detail"]
    assert isinstance(problem, dict)
    return problem


# ---------- Add: 422 with the code as the problem's type ----------


def test_add_with_the_wake_up_before_the_start_has_a_code(client: TestClient, world: World) -> None:
    p = _one_problem(_add(client, world, -10, -30))
    assert p["type"] == "end_before_start"
    # Plain words, the same as on Edit; no internal field name (the issue's own check).
    assert p["msg"] == WAKE_BEFORE_START
    assert "end_at" not in str(p["msg"])


def test_add_with_a_future_wake_up_has_a_code(client: TestClient, world: World) -> None:
    p = _one_problem(_add(client, world, -30, 5))
    assert p["type"] == "end_in_future"
    assert p["msg"] == END_IN_FUTURE


def test_add_that_overlaps_has_a_code(client: TestClient, world: World) -> None:
    assert _add(client, world, -120, -60).status_code == 201
    r = _add(client, world, -90, -30)
    assert r.status_code == 409, r.text
    assert r.json() == {"detail": OVERLAPS, "code": "overlaps_existing"}


# ---------- Edit: 409 with ``code`` next to the unchanged ``detail`` ----------


def test_edit_refusals_have_codes(client: TestClient, world: World) -> None:
    first = _add(client, world, -300, -240)
    sid = _add(client, world, -120, -60).json()["id"]
    assert first.status_code == 201
    edit = f"{_base(world)}/{sid}"

    def patch(body: dict[str, str]) -> tuple[int, Any]:
        r = client.patch(edit, json=body, headers=world.mom)
        return r.status_code, r.json()

    assert patch({"end_at": _iso(5)}) == (409, {"detail": END_IN_FUTURE, "code": "end_in_future"})
    assert patch({"start_at": _iso(5)}) == (
        409,
        {"detail": START_IN_FUTURE, "code": "start_in_future"},
    )
    # The same words as on Add, not "end_at must be after start_at" (#112).
    assert patch({"start_at": _iso(-10), "end_at": _iso(-30)}) == (
        409,
        {"detail": WAKE_BEFORE_START, "code": "end_before_start"},
    )
    assert patch({"start_at": _iso(-270)}) == (
        409,
        {"detail": OVERLAPS, "code": "overlaps_existing"},
    )


def test_a_refusal_without_a_code_keeps_its_detail(client: TestClient, world: World) -> None:
    """A refusal with no code yet (#163) answers exactly as before: ``detail`` only."""
    r = client.post(f"{_base(world)}/stop", headers=world.mom)
    assert r.status_code == 409
    assert r.json() == {"detail": NOT_SLEEPING}


def test_add_it_from_a_question_has_the_same_codes(client: TestClient, world: World) -> None:
    """ "Add it" on "Did you forget to log a sleep?" saves through the Add sheet too (#30): a
    future wake-up there gets the same code."""
    body = {
        "gap_key": "00000000-0000-4000-8000-000000000000",
        "answer": "add",
        "sleep": {"start_at": _iso(-30), "end_at": _iso(5)},
    }
    r = client.post(f"{_base(world)}/prompt/forgot-sleep", json=body, headers=world.mom)
    assert _one_problem(r)["type"] == "end_in_future"
