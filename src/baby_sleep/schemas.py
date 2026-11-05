"""API request/response models (Pydantic v2).

Kept separate from the DB models so the API contract can evolve independently of the schema.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, model_validator

from baby_sleep.models import Role, SleepSource


def _require_tz(dt: datetime) -> datetime:
    """Reject naive datetimes (ambiguous across phones/timezones); store as UTC."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("datetime must include a timezone offset, e.g. 2026-11-02T21:30:00+02:00")
    return dt.astimezone(UTC)


AwareDatetime = Annotated[datetime, AfterValidator(_require_tz)]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- auth ----------


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - not a password


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=200)

    @model_validator(mode="after")
    def _differs(self) -> Self:
        if self.new_password == self.current_password:
            raise ValueError("New password must be different from the current one")
        return self


class UserOut(ORMModel):
    id: uuid.UUID
    email: EmailStr
    display_name: str


# ---------- babies ----------


class BabyOut(ORMModel):
    id: uuid.UUID
    name: str
    birth_date: datetime | None
    timezone: str
    role: Role  # the *current user's* role for this baby


class MeOut(UserOut):
    babies: list[BabyOut]


# ---------- sleep ----------


class SleepStart(BaseModel):
    """Body for the big red button. ``at`` defaults to now (server time)."""

    at: AwareDatetime | None = None
    notes: str | None = Field(default=None, max_length=2000)


class SleepStop(BaseModel):
    at: AwareDatetime | None = None


class SleepManualCreate(BaseModel):
    start_at: AwareDatetime
    end_at: AwareDatetime
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.end_at <= self.start_at:
            raise ValueError("end_at must be after start_at")
        if self.end_at > datetime.now(UTC):
            raise ValueError("end_at cannot be in the future")
        return self


class SleepUpdate(BaseModel):
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    notes: str | None = Field(default=None, max_length=2000)


class SleepOut(ORMModel):
    id: uuid.UUID
    baby_id: uuid.UUID
    start_at: datetime
    end_at: datetime | None
    duration_minutes: float | None
    source: SleepSource
    notes: str | None
    created_by_id: uuid.UUID | None


class SleepStatus(BaseModel):
    """What the main screen needs: is the baby asleep right now, and since when."""

    is_sleeping: bool
    current: SleepOut | None
    last_woke_at: datetime | None
