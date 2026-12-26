"""Questions about the log, shown when a parent opens the app (#30):
/api/babies/{baby_id}/sleep/prompt...

* ``GET  /sleep/prompt``: the one question to ask now, or ``{"prompt": null}``.
* ``POST /sleep/prompt/review``: "Was this right?" after an automatic stop.
* ``POST /sleep/prompt/missing-night``: "No night sleep logged for last night".
* ``POST /sleep/prompt/forgot-sleep``: "Did you forget to log a sleep?".

Parents only. A consultant reading gets no question and changes nothing (a consultant's
read never closes or changes a sleep, Yotam on PR #157); answering needs WriteAccess
(403 for a consultant, 404 for an outsider). The logic is in ``services/prompts.py``.
"""

from fastapi import APIRouter, HTTPException, status

from baby_sleep.deps import DB, ReadAccess, WriteAccess
from baby_sleep.models import PromptKind, Role
from baby_sleep.routers.sleep import SleepConflict
from baby_sleep.routers.stats import Now
from baby_sleep.schemas import GapAnswer, ReviewAnswer, SleepPromptAnswer
from baby_sleep.services import auto_stop
from baby_sleep.services.prompts import PromptNotFound, PromptService
from baby_sleep.services.sleep import SleepError

router = APIRouter(prefix="/api/babies/{baby_id}/sleep/prompt", tags=["sleep"])


def _conflict(e: SleepError) -> SleepConflict:
    """The same 409 as the sleep endpoints, with the refusal's code (#112): "Add it" saves
    through the Add sheet."""
    return SleepConflict(e)


@router.get("")
def get_prompt(db: DB, access: ReadAccess, now: Now) -> SleepPromptAnswer:
    """The question to ask a parent now. An overdue sleep is stopped first, as by the status
    read (#29), so its "Was this right?" comes at once. A consultant gets none."""
    if access.role != Role.PARENT:
        return SleepPromptAnswer(prompt=None)
    auto_stop.close_overdue(db, access.baby, now)  # one clock for the whole request
    return SleepPromptAnswer(prompt=PromptService(db, access.baby).current(now))


@router.post("/review", status_code=status.HTTP_204_NO_CONTENT)
def answer_review(db: DB, access: WriteAccess, now: Now, body: ReviewAnswer) -> None:
    """Answer "Was this right?": that's right / woke up at ... / still asleep. 409 if it was
    already answered (by either parent), the stop is older than the lookback (code
    ``review_too_old``, #245) or the change is refused (e.g. an overlap)."""
    try:
        PromptService(db, access.baby).answer_review(access.user, body, now)
    except PromptNotFound as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Sleep entry not found") from e
    except SleepError as e:
        raise _conflict(e) from e


def _answer_gap(db: DB, access: WriteAccess, now: Now, kind: PromptKind, body: GapAnswer) -> None:
    try:
        PromptService(db, access.baby).answer_gap(kind, access.user, body, now)
    except SleepError as e:
        raise _conflict(e) from e


@router.post("/missing-night", status_code=status.HTTP_204_NO_CONTENT)
def answer_missing_night(db: DB, access: WriteAccess, now: Now, body: GapAnswer) -> None:
    """Answer "No night sleep logged for last night": add it / no. 409 if already answered
    or no longer true (e.g. the other parent added the night)."""
    _answer_gap(db, access, now, PromptKind.MISSING_NIGHT, body)


@router.post("/forgot-sleep", status_code=status.HTTP_204_NO_CONTENT)
def answer_forgot_sleep(db: DB, access: WriteAccess, now: Now, body: GapAnswer) -> None:
    """Answer "Did you forget to log a sleep?": add it / no, awake. 409 if already answered
    or no longer true (e.g. a sleep was logged meanwhile)."""
    _answer_gap(db, access, now, PromptKind.FORGOT_SLEEP, body)
