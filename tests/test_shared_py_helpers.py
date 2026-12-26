"""Python helpers that replaced code written out two or three times (#129).

- ``devtools.birth_date_for_age``: a birth date that makes a baby ``months`` old on a day
  (30.4375-day months), used by ``seed-test-user``, ``demo-setup`` and the QA families;
- ``services.sleep.lock_again``: re-read a sleep under a row lock before changing it, or
  refuse with "Sleep entry not found" when it is gone (edit, reopen and discard);
- ``routers.sleep.rows_invalid``: the 422 answer that lists every row problem of "Add
  several" and of a file import.

Behaviour is unchanged; the tests of the commands and endpoints that use them (test_cli.py,
test_qa_seed.py, test_sleep*.py, test_sleep_import.py) still pass as they were. Synthetic data
only.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.devtools import birth_date_for_age
from baby_sleep.models import Baby, SleepSession, SleepSource
from baby_sleep.routers.sleep import rows_invalid
from baby_sleep.schemas import SleepBulkProblem
from baby_sleep.services import sleep_bulk
from baby_sleep.services.sleep import SleepError, lock_again

START = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("months", "days_before"),
    [(0, 0), (1, 30), (4, 122), (7, 213), (7.0, 213), (0.5, 15)],
)
def test_birth_date_for_age(months: float, days_before: int) -> None:
    """``months`` times 30.4375 days before ``today``, rounded to a whole day."""
    today = date(2026, 12, 20)
    assert birth_date_for_age(today, months) == today - timedelta(days=days_before)


def _saved_sleep(factory: sessionmaker[Session]) -> tuple[Baby, SleepSession]:
    with factory() as db:
        baby = Baby(name="Synthetic")
        db.add(baby)
        db.flush()
        s = SleepSession(
            baby_id=baby.id,
            start_at=START,
            end_at=START + timedelta(hours=1),
            source=SleepSource.MANUAL,
        )
        db.add(s)
        db.commit()
        db.expunge_all()
        return baby, s


def test_lock_again_returns_the_row_as_saved_now(
    db_session_factory: sessionmaker[Session],
) -> None:
    """The other parent's change, saved after this request loaded the row, is seen."""
    _, s = _saved_sleep(db_session_factory)
    with db_session_factory() as db, db_session_factory() as other:
        mine = db.get(SleepSession, s.id)
        assert mine is not None and mine.notes is None
        theirs = other.get(SleepSession, s.id)
        assert theirs is not None
        theirs.notes = "saved meanwhile"
        other.commit()
        fresh = lock_again(db, mine)
        assert fresh is mine  # the same object, refreshed in place
        assert fresh.notes == "saved meanwhile"


def test_lock_again_refuses_a_row_deleted_meanwhile(
    db_session_factory: sessionmaker[Session],
) -> None:
    _, s = _saved_sleep(db_session_factory)
    with db_session_factory() as db, db_session_factory() as other:
        mine = db.get(SleepSession, s.id)
        assert mine is not None
        theirs = other.get(SleepSession, s.id)
        other.delete(theirs)
        other.commit()
        with pytest.raises(SleepError, match=r"^Sleep entry not found$"):
            lock_again(db, mine)


def test_rows_invalid_is_a_422_listing_every_problem() -> None:
    problems = [
        SleepBulkProblem(loc=["body", "rows", 0, "end"], type="naive_time", msg="No timezone"),
        SleepBulkProblem(
            loc=["body", "rows", 2], type="overlaps_row", msg="Overlaps row 1", ctx={"other_row": 1}
        ),
    ]
    e = rows_invalid(sleep_bulk.BulkRowsInvalid(problems))
    assert e.status_code == 422
    # Starlette types ``detail`` as text, but FastAPI sends any JSON value: here a list.
    detail: object = e.detail
    assert detail == [p.model_dump() for p in problems]
