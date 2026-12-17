"""Comments by parents and the consultant: on a sleep, or general notes about the baby."""

import uuid

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError

from baby_sleep.deps import DB, ReadAccess
from baby_sleep.models import Comment, SleepSession
from baby_sleep.schemas import CommentCreate, CommentOut
from baby_sleep.services.comments import comment_out, comments_query

router = APIRouter(prefix="/api/babies/{baby_id}/comments", tags=["comments"])


@router.get("")
def list_comments(
    db: DB,
    access: ReadAccess,
    sleep_session_id: uuid.UUID | None = Query(default=None),
    general: bool = Query(default=False, description="Only comments not tied to a sleep"),
    limit: int = Query(default=200, ge=1, le=500),
) -> list[CommentOut]:
    q = comments_query(access.baby.id)
    if sleep_session_id is not None:
        q = q.where(Comment.sleep_session_id == sleep_session_id)
    elif general:
        q = q.where(Comment.sleep_session_id.is_(None))
    rows = db.execute(q.order_by(Comment.created_at).limit(limit)).all()
    return [comment_out(c, u, r, access.user.id) for c, u, r in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def add_comment(db: DB, access: ReadAccess, body: CommentCreate) -> CommentOut:
    if body.sleep_session_id is not None:
        s = db.get(SleepSession, body.sleep_session_id)
        if s is None or s.baby_id != access.baby.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Sleep entry not found")
    c = Comment(
        baby_id=access.baby.id,
        sleep_session_id=body.sleep_session_id,
        author_id=access.user.id,
        body=body.body.strip(),
    )
    db.add(c)
    try:
        db.commit()
    except IntegrityError as e:
        # The sleep was deleted (the other parent, or an Undo) after the check above and
        # before this commit, so the insert failed on its foreign key (#121). Same answer
        # as when the sleep is missing from the start.
        db.rollback()
        if body.sleep_session_id is None:
            # A general note has no sleep that could have vanished: a real error, not a 404.
            raise
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sleep entry not found") from e
    return comment_out(c, access.user, access.role, access.user.id)


@router.delete("/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_comment(db: DB, access: ReadAccess, comment_id: uuid.UUID) -> None:
    c = db.get(Comment, comment_id)
    if c is None or c.baby_id != access.baby.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Comment not found")
    if c.author_id != access.user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only delete your own comments")
    db.delete(c)
    db.commit()
