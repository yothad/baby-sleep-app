"""Database schema (SQLAlchemy ORM).

Access model
------------
users ──< baby_members >── babies ──< sleep_sessions
                              ├──< sleep_daily_stats  (derived from sleep_sessions)
                              ├──< invitations
                              ├──< comments
                              │     (comment_reads: per member, which threads were opened, #20)
                              ├──< prompt_dismissals  ("don't ask this again", #30)
                              └──< chat_messages ──< chat_traces
chat_requests: one row per chat request id the phone sent (#71), so a question sent twice
    (automatic retry, "Try again") is asked once
llm_calls: one row per chatbot answer (cost tracking, no question text)
chat_traces: everything the LLM saw and said, for accuracy analysis (has text)

* Identity comes from Supabase Auth: ``users.auth_id`` is the Supabase user id.
* A user sees a baby ONLY if a row in ``baby_members`` links them.
* ``role`` decides what they may do: ``parent`` = read + write, ``consultant`` = read
  (+ comments), and only until ``access_until``.
* Limits per baby (2 parents, 1 active consultant) are enforced in the service layer.

Change the schema here, then create a migration:
    uv run alembic revision --autogenerate -m "describe change"
    uv run alembic upgrade head
"""

import datetime as dt
import enum
import uuid
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    Time,
    UniqueConstraint,
    Uuid,
    false,
    func,
    or_,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.types import TypeDecorator

# Stable constraint names => clean, predictable Alembic migrations.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Timezone-aware datetime that is always stored and returned as UTC.

    Postgres keeps the offset natively; SQLite drops it, so without this the API would
    send naive datetimes and phones would read UTC as local time.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetime given; use an aware (UTC) datetime")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class Role(enum.StrEnum):
    PARENT = "parent"
    CONSULTANT = "consultant"


class AccountType(enum.StrEnum):
    """Chosen at sign-up; decides the home screen. Permissions come from memberships."""

    PARENT = "parent"
    CONSULTANT = "consultant"


class SleepSource(enum.StrEnum):
    BUTTON = "button"  # started/stopped with the big red button
    MANUAL = "manual"  # typed in after the fact


class FellAsleepWhere(enum.StrEnum):
    """Where the baby fell asleep (#21). Optional on every sleep."""

    CRIB = "crib"
    CONTACT = "contact"  # on a parent: held, in a carrier, in bed next to them
    STROLLER = "stroller"
    CAR = "car"
    OTHER = "other"


class FellAsleepHow(enum.StrEnum):
    """How the baby fell asleep (#21). Optional on every sleep.

    The list is Yotam's answer of 7 Dec on PR #154: "fed" became breast and bottle.
    Keep it in step with HOW in migration 78a46aac8a81 and SLEEP_TAGS in static/app.js.
    """

    ON_THEIR_OWN = "on_their_own"
    BREAST = "breast"  # breastfed to sleep
    BOTTLE = "bottle"
    ROCKED = "rocked"
    OTHER = "other"


def _tag_column_type(enum_cls: type[enum.StrEnum], name: str, length: int = 16) -> Enum:
    """A short text column limited to ``enum_cls``'s values by a CHECK constraint.

    Not a native Postgres enum type (unlike ``sleep_source``): the categories are new and
    may still change (on 7 Dec "fed" already became breast / bottle), and swapping a CHECK
    constraint is one simple step on both databases, while a value can't be removed from a
    Postgres enum type. SQLite enforces the CHECK too.
    """
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=length,
        values_callable=lambda e: [m.value for m in e],
    )


class BabySex(enum.StrEnum):
    """A baby's sex, as a parent answered it (#455). NULL = not answered."""

    GIRL = "girl"
    BOY = "boy"


class BabyMilk(enum.StrEnum):
    """What milk a baby drinks, as a parent answered it (#455). NULL = not answered.

    One of two milk questions: Yotam split "breast / bottle / both" into what milk and how
    it is given (24 Dec on #466); this one is what milk."""

    BREAST_MILK = "breast_milk"
    FORMULA = "formula"
    BOTH = "both"


class BabyFeeding(enum.StrEnum):
    """How a baby is given milk, as a parent answered it (#455). NULL = not answered."""

    BREAST = "breast"
    BOTTLE = "bottle"
    BOTH = "both"


class EndReason(enum.StrEnum):
    """How a sleep ended (#29). NULL while the sleep is still open."""

    BUTTON = "button"  # WAKE UP (the big button or "Woke up earlier…")
    MANUAL = "manual"  # typed in: added by hand, or its end time set or changed in an edit
    AUTO_LIMIT = "auto_limit"  # stopped by the app at start + the age limit (tuning.py)


def _end_reason_on_insert(context: Any) -> EndReason | None:
    """Default ``end_reason`` for a row inserted without one: a sleep saved already
    finished was typed in, so ``manual``; an open sleep has none.

    The app sets the reason itself on every path (services/sleep.py, sleep_bulk.py); this
    covers rows written directly, such as the synthetic data of devtools and the chatbot
    scenarios. The database check ``ck_sleep_sessions_end_reason_iff_ended`` (#158)
    refuses a row that breaks the rule "finished <=> has a reason".
    """
    end_at = context.get_current_parameters().get("end_at")
    return EndReason.MANUAL if end_at is not None else None


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Supabase Auth user id (the JWT "sub"). NULL until the person first logs in.
    auth_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, unique=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(100))
    account_type: Mapped[AccountType] = mapped_column(
        Enum(AccountType, name="account_type", values_callable=lambda e: [m.value for m in e]),
        default=AccountType.PARENT,
        server_default=AccountType.PARENT.value,
    )
    is_active: Mapped[bool] = mapped_column(default=True)

    memberships: Mapped[list["BabyMember"]] = relationship(
        back_populates="user", foreign_keys="BabyMember.user_id"
    )


class Baby(TimestampMixin, Base):
    __tablename__ = "babies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100))
    birth_date: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Used to show times / build day boundaries in the baby's local time.
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Jerusalem")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # The demo account's synthetic baby (#54). Only babies marked here may be refreshed
    # (and their old data deleted) by `baby-sleep demo-refresh`; leave them out of any
    # analysis of real families' data. The server default fills existing rows with false.
    is_demo: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Baby details (#455), all optional, NULL = not answered. Parents set them on "Add a
    # baby" or More → Baby details (services/baby_details.py); consultants only read them.
    # They live on this row so they go with it (no second table holds them). Short text with
    # a CHECK, not native Postgres enums, as for the sleep tags (_tag_column_type).
    sex: Mapped[BabySex | None] = mapped_column(_tag_column_type(BabySex, "baby_sex", 8))
    milk: Mapped[BabyMilk | None] = mapped_column(_tag_column_type(BabyMilk, "baby_milk", 16))
    feeding: Mapped[BabyFeeding | None] = mapped_column(
        _tag_column_type(BabyFeeding, "baby_feeding", 8)
    )
    solids: Mapped[bool | None]  # started solids: True yes, False no
    # Free text, trimmed, at most tuning.BABY_DETAILS_NOTE_MAX characters. Personal data:
    # never logged and kept out of Sentry (services/private_events.py).
    details_note: Mapped[str | None] = mapped_column(String(500))
    # When a parent last saved the answers (even all blank), or NULL if nobody has: slice 2's
    # pop-up asks only about babies where this is NULL. A baby added with the new "Add a baby"
    # form has it set from the start; one added by a consultant, or before #455, doesn't.
    details_saved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    members: Mapped[list["BabyMember"]] = relationship(
        back_populates="baby", cascade="all, delete-orphan"
    )
    sleep_sessions: Mapped[list["SleepSession"]] = relationship(
        back_populates="baby", cascade="all, delete-orphan"
    )
    invitations: Mapped[list["Invitation"]] = relationship(
        back_populates="baby", cascade="all, delete-orphan"
    )


class BabyMember(TimestampMixin, Base):
    """Grants one user access to one baby, with a role."""

    __tablename__ = "baby_members"
    __table_args__ = (UniqueConstraint("baby_id", "user_id", name="uq_baby_members_baby_user"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    baby_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("babies.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[Role] = mapped_column(
        Enum(Role, name="member_role", values_callable=lambda e: [m.value for m in e])
    )
    # Consultants only: after this moment they can no longer see the baby's data.
    access_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Unread comments (#20): every comment written before this moment counts as read for
    # this member. Set when they join, so a new member (a consultant starting with a family)
    # isn't shown the family's whole history as "new"; moved to now by "Mark all as read".
    # Kept as it is when an ended consultant is let back in, so what the family wrote while
    # they were away shows as new (Yotam, 15 Dec, PR #229). Opening one thread is stored per
    # thread, in ``comment_reads``. The database default (now, UTC) is for code that doesn't
    # know this column, e.g. the previous release after a rollback (#266).
    comments_seen_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=func.now()
    )

    baby: Mapped[Baby] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships", foreign_keys=[user_id])

    def has_access(self, now: datetime | None = None) -> bool:
        """Parents always; a consultant until ``access_until``. The same rule in SQL is
        ``has_access_sql``: change both together."""
        if self.role != Role.CONSULTANT or self.access_until is None:
            return True
        return (now or utcnow()) < self.access_until

    @staticmethod
    def has_access_sql(member: "type[BabyMember]", now: datetime) -> ColumnElement[bool]:
        """``has_access`` as a SQL condition on ``member`` (this model or an alias of it), for
        queries that check many members at once (unread comments, #20)."""
        return or_(
            member.role != Role.CONSULTANT,
            member.access_until.is_(None),
            member.access_until > now,
        )


class SleepSession(TimestampMixin, Base):
    """One sleep: from ``start_at`` to ``end_at`` (``end_at`` is NULL while asleep)."""

    __tablename__ = "sleep_sessions"
    __table_args__ = (
        CheckConstraint("end_at IS NULL OR end_at > start_at", name="end_after_start"),
        # Finished <=> has a reason (#158): every writer already keeps this rule (#29);
        # the database holds it too. Added only once no code older than the column (PR
        # #157) could still run, since that code ends sleeps without a reason.
        CheckConstraint("(end_at IS NULL) = (end_reason IS NULL)", name="end_reason_iff_ended"),
        Index("ix_sleep_sessions_baby_start", "baby_id", "start_at"),
        # At most ONE open (ongoing) sleep per baby — protects against both parents
        # pressing "start" at the same time.
        Index(
            "uq_sleep_sessions_one_open_per_baby",
            "baby_id",
            unique=True,
            postgresql_where=text("end_at IS NULL"),
            sqlite_where=text("end_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    baby_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("babies.id", ondelete="CASCADE"))
    start_at: Mapped[datetime] = mapped_column(UTCDateTime())
    end_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    source: Mapped[SleepSource] = mapped_column(
        Enum(SleepSource, name="sleep_source", values_callable=lambda e: [m.value for m in e])
    )
    # How it ended (#29): WAKE UP, typed in, or stopped automatically at the age limit.
    end_reason: Mapped[EndReason | None] = mapped_column(
        Enum(EndReason, name="sleep_end_reason", values_callable=lambda e: [m.value for m in e]),
        default=_end_reason_on_insert,
    )
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    ended_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Where and how the baby fell asleep (#21): optional one-tap tags, NULL = not said.
    fell_asleep_where: Mapped[FellAsleepWhere | None] = mapped_column(
        _tag_column_type(FellAsleepWhere, "fell_asleep_where")
    )
    fell_asleep_how: Mapped[FellAsleepHow | None] = mapped_column(
        _tag_column_type(FellAsleepHow, "fell_asleep_how")
    )
    # When a parent answered "Was this right?" about an automatic stop (#30, approved by
    # Yotam on 7 Dec). NULL = not answered: an auto_limit sleep with NULL here is asked
    # about the next time a parent opens the app. On a sleep reopened with "Still asleep",
    # it is the moment of that answer, and the automatic stop counts again from it
    # (services/auto_stop.py, ``STILL_ASLEEP_EXTRA_MIN``); a new automatic stop, a WAKE UP or
    # an end typed in clears it again. It means something only on those two kinds of row.
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    baby: Mapped[Baby] = relationship(back_populates="sleep_sessions")

    @property
    def duration_minutes(self) -> float | None:
        if self.end_at is None:
            return None
        return round((self.end_at - self.start_at).total_seconds() / 60, 1)


class PromptKind(enum.StrEnum):
    """The questions the main screen asks a parent about the log (#30)."""

    REVIEW_AUTO_STOP = "review_auto_stop"  # "Was this right?" after an automatic stop
    MISSING_NIGHT = "missing_night"  # "No night sleep logged for last night. Add it now?"
    FORGOT_SLEEP = "forgot_sleep"  # "Awake 6 h, longer than usual. Did you forget a sleep?"


class PromptDismissal(Base):
    """A question about the log that has been answered, so nobody is asked it again (#30).

    Approved by Yotam on 7 Dec (baby, kind, which gap, who, when). One row per baby, kind
    and gap, whoever answered first (either parent), whatever the answer ("add it" or
    "no"): the unique constraint makes a second answer to the same question a no-op.

    ``gap_key`` says which gap the question was about:

    * ``missing_night``: the sleep day whose night was missing, as ``YYYY-MM-DD``;
    * ``forgot_sleep``: the id of the sleep the long time awake started after.

    "Was this right?" after an automatic stop is stored on the sleep itself
    (``sleep_sessions.reviewed_at``), not here.
    """

    __tablename__ = "prompt_dismissals"
    __table_args__ = (
        UniqueConstraint("baby_id", "kind", "gap_key", name="uq_prompt_dismissals_baby_kind_gap"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    baby_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("babies.id", ondelete="CASCADE"))
    kind: Mapped[PromptKind] = mapped_column(_tag_column_type(PromptKind, "prompt_kind", 24))
    gap_key: Mapped[str] = mapped_column(String(64))
    dismissed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    dismissed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Invitation(TimestampMixin, Base):
    """A single-use invite link to join a baby as parent or consultant.

    Only a SHA-256 hash of the token is stored; the raw token lives only in the link.
    """

    __tablename__ = "invitations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    baby_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("babies.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[Role] = mapped_column(
        Enum(Role, name="member_role", values_callable=lambda e: [m.value for m in e])
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    access_until: Mapped[datetime | None] = mapped_column(UTCDateTime())  # consultant invites
    invited_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    accepted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    baby: Mapped[Baby] = relationship(back_populates="invitations")
    invited_by: Mapped[User | None] = relationship(foreign_keys=[invited_by_id])

    def is_pending(self, now: datetime | None = None) -> bool:
        now = now or utcnow()
        return self.accepted_at is None and self.revoked_at is None and now < self.expires_at


class Comment(TimestampMixin, Base):
    """A note by a parent or the consultant, on one sleep or on the baby in general."""

    __tablename__ = "comments"
    __table_args__ = (Index("ix_comments_baby_created", "baby_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    baby_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("babies.id", ondelete="CASCADE"))
    sleep_session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sleep_sessions.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text)

    author: Mapped[User | None] = relationship(foreign_keys=[author_id])


class CommentRead(Base):
    """When a member last opened one comment thread (#20): one sleep's comments, or the
    general notes (``sleep_session_id`` NULL).

    A comment by someone else is unread for a member when it was written after both their
    ``baby_members.comments_seen_at`` and this thread's ``seen_at``
    (``services/unread_comments.py``). One row per member and thread, kept by two partial
    unique indexes: a plain unique constraint on (member, sleep) would let any number of
    general-notes rows in, because NULL never equals NULL (on SQLite and Postgres alike).
    The rows go with the membership (a member who leaves, a consultant removed) and with
    the sleep (a deleted sleep takes its comments too).
    """

    __tablename__ = "comment_reads"
    __table_args__ = (
        Index(
            "uq_comment_reads_member_sleep",
            "member_id",
            "sleep_session_id",
            unique=True,
            postgresql_where=text("sleep_session_id IS NOT NULL"),
            sqlite_where=text("sleep_session_id IS NOT NULL"),
        ),
        Index(
            "uq_comment_reads_member_general",
            "member_id",
            unique=True,
            postgresql_where=text("sleep_session_id IS NULL"),
            sqlite_where=text("sleep_session_id IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Indexed on its own: both unique indexes are partial, so they don't serve a lookup (or
    # the cascade from baby_members) by member alone.
    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("baby_members.id", ondelete="CASCADE"), index=True
    )
    sleep_session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sleep_sessions.id", ondelete="CASCADE"), index=True
    )
    seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class LLMCall(Base):
    """One chatbot answer: which ladder step answered it and what it cost.

    No question or answer text is stored, so the table holds no personal content.
    Rows outlive a deleted user or baby (the links are set to NULL) for cost reporting.
    """

    __tablename__ = "llm_calls"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    baby_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("babies.id", ondelete="SET NULL"))
    step: Mapped[str] = mapped_column(String(16))  # data | faq | cache | rag | no_sources
    language: Mapped[str] = mapped_column(String(2))
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(100))
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(default=0)
    similarity: Mapped[float | None] = mapped_column(Float)  # faq / cache match score
    sources: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of source ids


class SleepDailyStats(Base):
    """One row per baby per *sleep day* (the day's naps + the night starting that evening).

    Derived data: rebuilt from ``sleep_sessions`` whenever a sleep is stopped, added,
    edited or deleted (``sleepstats.store``). Rules: docs/SLEEP_METRICS.md.
    """

    __tablename__ = "sleep_daily_stats"
    __table_args__ = (UniqueConstraint("baby_id", "date", name="uq_sleep_daily_stats_baby_date"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    baby_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("babies.id", ondelete="CASCADE"), index=True
    )
    date: Mapped[dt.date] = mapped_column(Date)
    complete: Mapped[bool] = mapped_column(default=False)
    # night
    bedtime: Mapped[time | None] = mapped_column(Time())
    wake_time: Mapped[time | None] = mapped_column(Time())
    bedtime_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    wake_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    night_sleep_min: Mapped[int | None]
    night_awake_min: Mapped[int | None]
    night_wakings: Mapped[int | None]
    longest_stretch_min: Mapped[int | None]
    # Rule 7 (#10): the night ended before 04:00 next day (``daily.night_ended_early``).
    # The server default fills existing rows with false until recompute-stats runs.
    unusual: Mapped[bool] = mapped_column(default=False, server_default=false())
    # day
    morning_wake: Mapped[time | None] = mapped_column(Time())
    naps_count: Mapped[int] = mapped_column(default=0)
    nap_min_total: Mapped[int] = mapped_column(default=0)
    nap_lengths_min: Mapped[list[int]] = mapped_column(JSON, default=list)
    first_nap_start: Mapped[time | None] = mapped_column(Time())
    last_nap_end: Mapped[time | None] = mapped_column(Time())
    wake_windows_min: Mapped[list[int]] = mapped_column(JSON, default=list)
    first_wake_window_min: Mapped[int | None]
    last_wake_window_min: Mapped[int | None]
    total_sleep_min: Mapped[int | None]
    computed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ChatMessage(Base):
    """One turn of the chatbot conversation (parent or assistant)."""

    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_messages_baby_created", "baby_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    baby_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("babies.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    # Assistant only: the hidden one-line summary used as history for older turns.
    summary: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16), default="answer")  # answer|emergency|fallback


class ChatTrace(Base):
    """Everything about one assistant answer, for later accuracy analysis.

    Holds the exact context and messages the LLM saw, its raw output, the checks and the
    cost. Contains parents' text, so it is deleted with the baby (CASCADE).
    """

    __tablename__ = "chat_traces"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    baby_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("babies.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="CASCADE")
    )
    question: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))  # answer | emergency | fallback
    emergency_match: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(100))
    blocks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    dropped_blocks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    rule_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    messages: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    raw_answer: Mapped[str | None] = mapped_column(Text)
    retry_raw_answer: Mapped[str | None] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    check: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    history_turns: Mapped[int] = mapped_column(default=0)
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text)
    # Filled later: a parent's thumbs up/down, and labels from you or an LLM judge.
    feedback: Mapped[int | None]
    label: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class ChatRequestStatus(enum.StrEnum):
    IN_PROGRESS = "in_progress"  # the chatbot is answering it right now
    DONE = "done"  # answered; ``message_id`` is the saved answer
    FAILED = "failed"  # the chatbot crashed; the same id may be sent again


class ChatRequest(Base):
    """One chat request id sent by the phone, so the same question is never asked twice (#71).

    The phone makes a random id for each question (``crypto.randomUUID()``) and sends it
    again on an automatic retry or "Try again". The chat router writes this row before
    calling the chatbot and updates it afterwards; see ``services/chat_requests.py``.

    The id belongs to one question only: the row keeps the baby and a SHA-256 hash of the
    question (never the text), and the same id with another baby or text is refused.
    """

    __tablename__ = "chat_requests"
    __table_args__ = (
        # Ids are per user: another parent's identical id is a different request.
        UniqueConstraint("user_id", "request_id", name="uq_chat_requests_user_request"),
        CheckConstraint("status IN ('in_progress', 'done', 'failed')", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # When the current attempt started (reset when a failed request is sent again). Rows
    # older than a day are ignored.
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    baby_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("babies.id", ondelete="CASCADE"), index=True
    )
    request_id: Mapped[uuid.UUID] = mapped_column(Uuid)  # made on the phone
    question_hash: Mapped[str] = mapped_column(String(64))  # SHA-256 hex of the question
    status: Mapped[str] = mapped_column(String(16), default=ChatRequestStatus.IN_PROGRESS)
    # The saved answer, once done.
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="SET NULL")
    )
    # The parent's saved question, once done (#93), so a replay returns exactly this
    # question/answer pair. Null on rows from before #93: their question is found from
    # the answer by time instead (see the service).
    question_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="SET NULL")
    )
