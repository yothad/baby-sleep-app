"""Database schema (SQLAlchemy ORM).

Access model
------------
users ──< baby_members >── babies ──< sleep_sessions

* A user sees a baby ONLY if a row in ``baby_members`` links them.
* ``role`` decides what they may do: ``parent`` = read + write, ``consultant`` = read only.
* The number of members per baby is capped (default 3) in the service layer.

Change the schema here, then create a migration:
    uv run alembic revision --autogenerate -m "describe change"
    uv run alembic upgrade head
"""

import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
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


class SleepSource(enum.StrEnum):
    BUTTON = "button"  # started/stopped with the big red button
    MANUAL = "manual"  # typed in after the fact


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(default=True)

    memberships: Mapped[list["BabyMember"]] = relationship(back_populates="user")


class Baby(TimestampMixin, Base):
    __tablename__ = "babies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100))
    birth_date: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Used to show times / build day boundaries in the baby's local time.
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Jerusalem")

    members: Mapped[list["BabyMember"]] = relationship(
        back_populates="baby", cascade="all, delete-orphan"
    )
    sleep_sessions: Mapped[list["SleepSession"]] = relationship(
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

    baby: Mapped[Baby] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")


class SleepSession(TimestampMixin, Base):
    """One sleep: from ``start_at`` to ``end_at`` (``end_at`` is NULL while asleep)."""

    __tablename__ = "sleep_sessions"
    __table_args__ = (
        CheckConstraint("end_at IS NULL OR end_at > start_at", name="end_after_start"),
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
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    ended_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    baby: Mapped[Baby] = relationship(back_populates="sleep_sessions")

    @property
    def duration_minutes(self) -> float | None:
        if self.end_at is None:
            return None
        return round((self.end_at - self.start_at).total_seconds() / 60, 1)
