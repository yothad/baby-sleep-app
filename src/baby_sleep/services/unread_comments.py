"""Unread comments for parents and the consultant (#20).

Comments are how the consultant and the parents talk about sleeps; this tells each member
what is new for them. The rule, for one member of one baby:

    a comment is **unread** when someone else wrote it after the member's
    ``baby_members.comments_seen_at`` and after they last opened its thread
    (``comment_reads.seen_at``, if they ever did).

* A thread is one sleep's comments, or the general notes (``sleep_session_id`` NULL).
* Never one's own comments.
* Never the comments of a consultant whose access has ended: their old comments don't
  trigger anything (the issue's "done when"); the rule is ``BabyMember.has_access_sql``,
  the SQL twin of ``has_access``. A consultant who is still active, a parent, and a comment
  whose author's account is gone ("Former member") all count.
* ``comments_seen_at`` starts when the member joins and moves with "Mark all as read". It is
  kept when an ended consultant is let back in, so the comments written while they were
  away show as new to them (Yotam, 15 Dec: the consultant should see everything shared).

Access is checked by the router (``read_access``): a consultant whose access has ended
reaches none of this.
"""

import uuid
from datetime import datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from baby_sleep.models import (
    BabyMember,
    Comment,
    CommentRead,
    SleepSession,
    User,
    utcnow,
)
from baby_sleep.schemas import UnreadAuthor, UnreadCommentsOut, UnreadThreadOut

# The name the comments screen shows for an author whose account is gone (routers/comments.py).
FORMER_MEMBER = "Former member"


class UnreadComments:
    """What one member of one baby hasn't seen yet, and marking it seen.

    ``member``: the caller's ``BabyMember`` row (from ``read_access``), which says who they
    are (``user_id``), which baby (``baby_id``) and their ``comments_seen_at``.
    """

    def __init__(self, db: Session, member: BabyMember) -> None:
        self.db = db
        self.member = member

    def summary(self, now: datetime | None = None) -> UnreadCommentsOut:
        """The unread comments, grouped by thread, newest thread first. ``now`` (UTC)
        decides whose consultant access has ended; the current time by default."""
        now = now or utcnow()
        author = aliased(BabyMember)
        read = aliased(CommentRead)
        rows = self.db.execute(
            select(Comment, User, author.role, SleepSession.start_at)
            .outerjoin(User, User.id == Comment.author_id)
            .outerjoin(
                author, and_(author.user_id == Comment.author_id, author.baby_id == Comment.baby_id)
            )
            .outerjoin(SleepSession, SleepSession.id == Comment.sleep_session_id)
            # This member's marker for the comment's thread (IS NOT DISTINCT FROM, so the
            # general notes' NULL matches the general-notes marker).
            .outerjoin(
                read,
                and_(
                    read.member_id == self.member.id,
                    read.sleep_session_id.is_not_distinct_from(Comment.sleep_session_id),
                ),
            )
            .where(
                Comment.baby_id == self.member.baby_id,
                or_(Comment.author_id.is_(None), Comment.author_id != self.member.user_id),
                Comment.created_at > self.member.comments_seen_at,
                or_(read.seen_at.is_(None), Comment.created_at > read.seen_at),
                # Not by a consultant whose access has ended. No membership (a former
                # member, a deleted account) still counts.
                or_(author.id.is_(None), BabyMember.has_access_sql(author, now)),
            )
            .order_by(Comment.created_at.desc())
        ).all()

        threads: dict[uuid.UUID | None, UnreadThreadOut] = {}
        for c, user, role, sleep_start in rows:  # newest first
            thread = threads.get(c.sleep_session_id)
            if thread is None:
                thread = threads[c.sleep_session_id] = UnreadThreadOut(
                    sleep_session_id=c.sleep_session_id,
                    sleep_start_at=sleep_start,
                    count=1,
                    authors=[],
                    latest_at=c.created_at,
                )
            else:
                thread.count += 1
            who = UnreadAuthor(name=user.display_name if user else FORMER_MEMBER, role=role)
            if who not in thread.authors:
                thread.authors.append(who)
        return UnreadCommentsOut(count=len(rows), threads=list(threads.values()))

    def mark_thread_seen(
        self, sleep_session_id: uuid.UUID | None, up_to: datetime | None = None
    ) -> None:
        """The member opened this thread (None = the general notes): everything in it up to
        ``up_to`` (the newest comment the phone showed) is read, never later than now; up to
        now without it. A marker never moves back (``_update_marker``). The caller checks
        the sleep belongs to the member's baby."""
        now = utcnow() if up_to is None else min(up_to, utcnow())
        if self._update_marker(sleep_session_id, now):
            return
        self.db.add(
            CommentRead(member_id=self.member.id, sleep_session_id=sleep_session_id, seen_at=now)
        )
        try:
            self.db.commit()
        except IntegrityError:
            # The same member opened the thread on two phones at once and the other request
            # made the row first (the unique index): update that one instead.
            self.db.rollback()
            self._update_marker(sleep_session_id, now)

    def mark_all_seen(self) -> None:
        """ "Mark all as read": every comment up to now is read for this member."""
        self.member.comments_seen_at = utcnow()
        self.db.commit()

    def _update_marker(self, sleep_session_id: uuid.UUID | None, now: datetime) -> bool:
        """Move the member's existing marker for the thread to ``now``; False if none yet."""
        row = self.db.scalar(
            select(CommentRead).where(
                CommentRead.member_id == self.member.id,
                CommentRead.sleep_session_id.is_not_distinct_from(sleep_session_id),
            )
        )
        if row is None:
            return False
        row.seen_at = max(row.seen_at, now)
        self.db.commit()
        return True
