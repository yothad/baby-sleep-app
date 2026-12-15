"""Reading comments: the query and the API shape, shared by the comments screen and the
weekly summary (#23), so both name authors the same way ("Former member" once an
author's account is gone) and show the same role."""

import uuid

from sqlalchemy import Select, select

from baby_sleep.models import BabyMember, Comment, Role, User
from baby_sleep.schemas import CommentOut


def comments_query(baby_id: uuid.UUID) -> Select[Comment, User, Role]:
    """A baby's comments with each author and the author's role on this baby (either may
    be missing: a deleted account, a member who left). Callers add filters and order."""
    return (
        select(Comment, User, BabyMember.role)
        .outerjoin(User, User.id == Comment.author_id)
        .outerjoin(
            BabyMember,
            (BabyMember.user_id == Comment.author_id) & (BabyMember.baby_id == Comment.baby_id),
        )
        .where(Comment.baby_id == baby_id)
    )


def comment_out(c: Comment, author: User | None, role: Role | None, me: uuid.UUID) -> CommentOut:
    """One comment as the API shows it to the member ``me``."""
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
