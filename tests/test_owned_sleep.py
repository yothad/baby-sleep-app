"""One check for "this sleep belongs to this baby, or 404" (#129).

``routers/sleep.py``, ``routers/comments.py`` and ``routers/unread_comments.py`` each wrote it
out; now they all call ``_get_owned`` in ``routers/sleep.py``. Its answer is unchanged: the
sleep when it is the baby's, else 404 "Sleep entry not found", for a missing sleep and for
another baby's alike (so nobody learns that another family's sleep exists). Synthetic data
only.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import Baby, SleepSession, SleepSource
from baby_sleep.routers.sleep import _get_owned

START = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def _sleep_of(db: Session, baby: Baby) -> SleepSession:
    s = SleepSession(
        baby_id=baby.id,
        start_at=START,
        end_at=START + timedelta(hours=1),
        source=SleepSource.MANUAL,
    )
    db.add(s)
    db.flush()
    return s


def test_returns_the_babys_own_sleep(db_session_factory: sessionmaker[Session]) -> None:
    with db_session_factory() as db:
        baby = Baby(name="Synthetic")
        db.add(baby)
        db.flush()
        s = _sleep_of(db, baby)
        assert _get_owned(db, baby.id, s.id) is s


@pytest.mark.parametrize("whose", ["another baby's", "missing"])
def test_another_babys_or_a_missing_sleep_is_404(
    db_session_factory: sessionmaker[Session], whose: str
) -> None:
    with db_session_factory() as db:
        baby, other = Baby(name="Synthetic"), Baby(name="Other")
        db.add_all([baby, other])
        db.flush()
        sleep_id = _sleep_of(db, other).id if whose == "another baby's" else uuid.uuid4()
        with pytest.raises(HTTPException) as e:
            _get_owned(db, baby.id, sleep_id)
    assert e.value.status_code == 404
    assert e.value.detail == "Sleep entry not found"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("delete", "/sleep/{sid}", None),
        ("post", "/comments", {"body": "a note", "sleep_session_id": "{sid}"}),
        ("post", "/comments/seen", {"sleep_session_id": "{sid}"}),
    ],
)
def test_each_router_answers_404_for_another_babys_sleep(
    client, world, method: str, path: str, body: dict[str, str] | None
) -> None:
    """The three routers that use it: a sleep of the stranger's baby, asked for through
    Mom's baby, is 404 with the same message."""
    r = client.post(
        f"/api/babies/{world.other_baby_id}/sleep",
        json={"start_at": START.isoformat(), "end_at": (START + timedelta(hours=1)).isoformat()},
        headers=world.stranger,
    )
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    url = f"/api/babies/{world.baby_id}{path.format(sid=sid)}"
    payload = None if body is None else {k: v.format(sid=sid) for k, v in body.items()}
    r = client.request(method.upper(), url, json=payload, headers=world.mom)
    assert r.status_code == 404
    assert r.json()["detail"] == "Sleep entry not found"
