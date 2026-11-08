"""Comments by parents and the consultant: on a sleep, or general notes about the baby."""

import uuid

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from baby_sleep.deps import DB, ReadAccess
from baby_sleep.models import BabyMember, Comment, Role, SleepSession, User
from baby_sleep.schemas import CommentCreate, CommentOut

router = APIRouter(prefix="/api/babies/{baby_id}/comments", tags=["comments"])


def _out(c: Comment, author: User | None, role: Role | None, me: uuid.UUID) -> CommentOut:
    return CommentOut(
        id=c.id,
        sleep_session_id=c.sleep_session_id,
        author_id=c.author_id,
        author_name=author.display_name if author else "Former member",
        author_role=role,
        body=c.body,
        created_at=c.created_at,
        is_mine=c.author_id == me,
    )


@router.get("")
def list_comments(
    db: DB,
    access: ReadAccess,
    sleep_session_id: uuid.UUID | None = Query(default=None),
    general: bool = Query(default=False, description="Only comments not tied to a sleep"),
    limit: int = Query(default=200, ge=1, le=500),
) -> list[CommentOut]:
    q = (
        select(Comment, User, BabyMember.role)
        .outerjoin(User, User.id == Comment.author_id)
        .outerjoin(
            BabyMember,
            (BabyMember.user_id == Comment.author_id) & (BabyMember.baby_id == Comment.baby_id),
        )
        .where(Comment.baby_id == access.baby.id)
    )
    if sleep_session_id is not None:
        q = q.where(Comment.sleep_session_id == sleep_session_id)
    elif general:
        q = q.where(Comment.sleep_session_id.is_(None))
    rows = db.execute(q.order_by(Comment.created_at).limit(limit)).all()
    return [_out(c, u, r, access.user.id) for c, u, r in rows]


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
    db.commit()
    return _out(c, access.user, access.role, access.user.id)


@router.delete("/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_comment(db: DB, access: ReadAccess, comment_id: uuid.UUID) -> None:
    c = db.get(Comment, comment_id)
    if c is None or c.baby_id != access.baby.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Comment not found")
    if c.author_id != access.user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only delete your own comments")
    db.delete(c)
    db.commit()
