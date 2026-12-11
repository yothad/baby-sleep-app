"""Unread comments (#20): what each parent and the consultant hasn't seen yet, and marking
it seen. Under /api/babies/{baby_id}/comments/..., next to the comments themselves.

Everything goes through ``read_access``: parents, and a consultant until their access ends
(then 404, like every other read). So a consultant, who otherwise only reads, writes here:
only their own read markers, never the baby's data (listed under "Needs your OK", area 2).
The logic is in ``services/unread_comments.py``.
"""

from fastapi import APIRouter, HTTPException, status

from baby_sleep.deps import DB, ReadAccess
from baby_sleep.models import SleepSession
from baby_sleep.schemas import CommentsSeen, UnreadCommentsOut
from baby_sleep.services.unread_comments import UnreadComments

router = APIRouter(prefix="/api/babies/{baby_id}/comments", tags=["comments"])


@router.get("/unread")
def unread_comments(db: DB, access: ReadAccess) -> UnreadCommentsOut:
    """Comments by others that the caller hasn't seen, newest thread first, for the main
    screen's and the log's "n new comments"."""
    return UnreadComments(db, access.member).summary()


@router.post("/seen", status_code=status.HTTP_204_NO_CONTENT)
def mark_thread_seen(db: DB, access: ReadAccess, body: CommentsSeen) -> None:
    """The caller opened a thread: one sleep's comments, or the general notes (no sleep)."""
    if body.sleep_session_id is not None:
        s = db.get(SleepSession, body.sleep_session_id)
        if s is None or s.baby_id != access.baby.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Sleep entry not found")
    UnreadComments(db, access.member).mark_thread_seen(body.sleep_session_id, body.up_to)


@router.post("/seen-all", status_code=status.HTTP_204_NO_CONTENT)
def mark_all_seen(db: DB, access: ReadAccess) -> None:
    """ "Mark all as read": every comment so far is read for the caller."""
    UnreadComments(db, access.member).mark_all_seen()
