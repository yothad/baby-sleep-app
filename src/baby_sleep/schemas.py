"""API request/response models (Pydantic v2).

Kept separate from the DB models so the API contract can evolve independently of the schema.
"""

import enum
import unicodedata
import uuid
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal, Self

from pydantic import (
    UUID4,
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)
from pydantic_core import PydanticCustomError

from baby_sleep import tuning
from baby_sleep.models import (
    AccountType,
    BabyFeeding,
    BabyMilk,
    BabySex,
    EndReason,
    FellAsleepHow,
    FellAsleepWhere,
    PromptKind,
    Role,
    SleepSource,
)
from baby_sleep.services.sleep import (
    END_IN_FUTURE,
    WAKE_BEFORE_START,
    AnyRefusalCode,
    SleepRefusalCode,
)
from baby_sleep.sleepstats.compare import Comparison, WeekComparison
from baby_sleep.sleepstats.daily import DailyStats
from baby_sleep.sleepstats.windows import WindowSummary
from baby_sleep.timezones import canonical_timezone

NAIVE_TIME = "datetime must include a timezone offset, e.g. 2026-11-02T21:30:00+02:00"


def require_tz(dt: datetime) -> datetime:
    """Reject naive datetimes (ambiguous across phones/timezones); store as UTC.

    ``services.sleep_bulk`` asks the same offset question (``_is_aware``) and reports a naive
    time as a problem of its row instead of refusing the whole request.
    """
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(NAIVE_TIME)
    return _to_utc(dt)


OUT_OF_RANGE = "datetime is out of range"


def _to_utc(dt: datetime) -> datetime:
    """``dt`` (with an offset) in UTC; a ``ValueError`` (422) when UTC can't hold it.

    E.g. 0001-01-01T00:30:00+02:00 is before year 1 in UTC, and 9999-12-31T22:00:00-05:00 after
    year 9999 (#156). Pydantic turns a ValueError into a 422; an OverflowError would be a 500.
    """
    try:
        return dt.astimezone(UTC)
    except OverflowError:
        raise ValueError(OUT_OF_RANGE) from None


def fits_utc(dt: datetime) -> datetime:
    """``dt`` unchanged, if it has no offset or its offset converts to UTC without overflow.

    For ``SleepBulkRow``, whose times may come without an offset (the service lists those as
    a problem of their row), but must not overflow when the service converts them.
    """
    if dt.tzinfo is not None and dt.utcoffset() is not None:
        _to_utc(dt)
    return dt


AwareDatetime = Annotated[datetime, AfterValidator(require_tz)]

TOO_EARLY = f"a sleep time must be in the year {tuning.EARLIEST_SLEEP_YEAR} or later"


def is_too_early(dt: datetime) -> bool:
    """Whether a sleep time is before ``tuning.EARLIEST_SLEEP_YEAR`` (#156).

    Reads the year as sent, before any conversion to UTC, so it also works for a time without
    an offset and never overflows near year 1. Shared by the API and the file upload.
    """
    return dt.year < tuning.EARLIEST_SLEEP_YEAR


def not_too_early(dt: datetime) -> datetime:
    """Refuse a sleep time before ``tuning.EARLIEST_SLEEP_YEAR`` with a 422 of type
    ``too_early``: a stable code the app translates (``when.err.tooEarly``), as it does for the
    upload's line problem of the same name."""
    if is_too_early(dt):
        raise PydanticCustomError("too_early", TOO_EARLY, {"year": tuning.EARLIEST_SLEEP_YEAR})
    return dt


# The start or end of a sleep: with an offset, stored as UTC, and not before the earliest
# year. The year check runs first, so a year-1 time is refused before ``require_tz`` converts it.
SleepTime = Annotated[datetime, AfterValidator(not_too_early), AfterValidator(require_tz)]

HAS_NUL = "must not contain the NUL character (\\u0000)"
NOT_UNICODE = "must be valid text (it contains a lone UTF-16 surrogate)"


def check_text(text: str) -> str:
    """Refuse text the database can't store, with a 422 instead of a 500.

    * NUL (U+0000, #144): Postgres text columns can't store it (a 500 in production), while
      SQLite saved it.
    * A lone UTF-16 surrogate such as U+D800 (#145): it has no UTF-8 form, so the database
      write failed. Pydantic refuses it in some fields but lets it through in others
      (``str | None``), so it is checked here too.

    No keyboard types either; only a hand-made request sends them.
    """
    if "\x00" in text:
        raise ValueError(HAS_NUL)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(NOT_UNICODE) from None
    return text


# Every free-text field a client sends uses this type (or adds ``check_text``), so bad text
# is refused in one place; tests/test_crafted_input.py checks that no request field misses it.
Text = Annotated[str, AfterValidator(check_text)]

# Unicode categories that show nothing on screen: separators (Zs spaces, Zl/Zp line and
# paragraph separators), control characters (Cc: tab, newline, NUL, ...) and format characters
# (Cf: zero-width space U+200B, word joiner U+2060, byte-order mark U+FEFF, soft hyphen,
# RTL/LTR marks, zero-width joiner, ...). Together they include every character str.strip()
# removes. The phone uses the same rule in app.js (`hasVisibleText`, #119).
_INVISIBLE_CATEGORIES = frozenset({"Zs", "Zl", "Zp", "Cc", "Cf"})


def _stripped_text(text: str) -> str:
    """``text`` without surrounding whitespace (``str.strip()``).

    Refused if nothing visible is left: empty, only whitespace (#106), or only invisible
    characters such as a zero-width space (#119). Invisible characters inside real text (an RTL
    mark in Hebrew, the joiner in a ZWJ emoji) are kept as typed.
    """
    text = text.strip()
    if all(unicodedata.category(ch) in _INVISIBLE_CATEGORIES for ch in text):
        raise ValueError("must not be empty or only whitespace or invisible characters")
    return text


HAS_CONTROL_CHARACTER = "must not contain a line break, a tab or another control character"
# The line and paragraph separators aren't control characters to Unicode (category Zl / Zp),
# but they break a line like LF does, so a name refuses them too.
LINE_SEPARATORS = frozenset("\u2028\u2029")
BLANK_NAME = "must have at least one visible character"


def check_baby_name(name: str) -> str:
    """Refuse a baby name with nothing visible, with a 422 of type ``blank_name`` (#442), or
    with a control character, with a 422 of type ``control_character`` (#246): fixed codes
    the app translates (``addBaby.err.blank``, ``addBaby.err.controlChar``), like
    ``too_early``.

    Nothing visible is the rule of ``_stripped_text`` (the chat's and comments' "visible
    text"): empty, spaces, or only invisible characters such as a zero-width space. It is
    checked first, so a name of only a tab or a line break is blank (no name was typed), while
    a real name with a line break in it is ``control_character``. The name is returned as
    sent: ``family.create_baby`` trims it when saving.

    Control characters are Unicode category Cc (U+0000 to U+001F, so tab, CR and LF, and
    U+007F to U+009F), plus the line and paragraph separators. A name is shown on one line in
    lists, headers and exports, where a line break or tab looks broken. Everything else stays
    allowed: quotes, ``;``, ``/``, emoji, and the invisible format marks inside real text (an
    RTL mark in a Hebrew name, the joiner in an emoji: category Cf, not Cc). Names saved
    before this rule are left as they are.
    """
    try:
        _stripped_text(name)
    except ValueError:
        raise PydanticCustomError("blank_name", BLANK_NAME) from None
    if any(unicodedata.category(c) == "Cc" or c in LINE_SEPARATORS for c in name):
        raise PydanticCustomError("control_character", HAS_CONTROL_CHARACTER)
    return name


# A baby's name: free text (``check_text`` first, so NUL and a lone surrogate keep their own
# message), with something visible, on one line (``check_baby_name``).
BabyName = Annotated[str, AfterValidator(check_text), AfterValidator(check_baby_name)]


# A timezone this server can load; old names ("Asia/Calcutta") become their current name
# ("Asia/Kolkata"), which is what gets stored (#13, see ``baby_sleep.timezones``).
TimezoneName = Annotated[str, AfterValidator(check_text), AfterValidator(canonical_timezone)]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- config / me ----------


class PublicConfig(BaseModel):
    """What the phone app needs before anyone is logged in."""

    supabase_url: str
    supabase_publishable_key: str


class BabyOut(BaseModel):
    id: uuid.UUID
    name: str
    birth_date: datetime | None
    timezone: str
    role: Role  # the *current user's* role for this baby
    member_id: uuid.UUID  # the current user's membership (to change/leave it)
    access_until: datetime | None  # consultants: when their access ends
    has_access: bool  # False once a consultant's access has ended
    # The baby's sex as a parent answered it, so the app words Hebrew texts about the baby
    # as a girl or a boy (#549). None when unanswered, and for an ended consultant, who
    # gets none of the baby's details (#455).
    sex: BabySex | None = None


class MeOut(BaseModel):
    id: uuid.UUID
    # Plain ``str``, not ``EmailStr``: output returns the stored email as it is. Re-checking it
    # here turned a reserved-domain address (e.g. ``.test``) into a 500 (#146).
    email: str
    display_name: str
    account_type: AccountType
    babies: list[BabyOut]
    # Set when the person changed their email in Supabase to one another user here already
    # has: they sign in with this new email, but ``email`` stays the old one. The old one is
    # what their family and consultant see in the family list, and what the "already a
    # member" check of an invitation compares. The app tells them (#13, #289).
    email_not_updated: str | None = None


class MeUpdate(BaseModel):
    display_name: Text | None = Field(default=None, min_length=1, max_length=100)
    account_type: AccountType | None = None


# ---------- babies / members ----------


def _not_past(dt: datetime | None) -> datetime | None:
    if dt is not None and dt <= datetime.now(UTC):
        raise ValueError("access_until must be in the future")
    return dt


FutureDatetime = Annotated[AwareDatetime, AfterValidator(_not_past)]


NOTE_TOO_LONG = f"must be at most {tuning.BABY_DETAILS_NOTE_MAX} characters"


def baby_details_note(text: str) -> str | None:
    """The "Anything else we should know?" note as it is stored (#455): trimmed, and None
    (not answered) when nothing but spaces and line breaks was typed. Line breaks inside are
    kept. The length limit counts what is left after trimming, so stray spaces around a full
    note don't make it too long. The message never repeats the text (the 422 has no input).
    """
    text = text.strip()
    if len(text) > tuning.BABY_DETAILS_NOTE_MAX:
        raise ValueError(NOTE_TOO_LONG)
    return text or None


# NUL and broken Unicode are refused first (``check_text``), like every free text (§14).
BabyDetailsNote = Annotated[str, AfterValidator(check_text), AfterValidator(baby_details_note)]


class BabyDetailsIn(BaseModel):
    """The five optional answers about a baby (#455), as the form sends them.

    Every field must be sent (``null`` = not answered), so a body that forgets one is a
    422 rather than a silent "clear it": saving replaces all five. ``note`` is left out of
    the model's repr, so it never shows in a Sentry event's local variables.
    """

    model_config = ConfigDict(extra="forbid")

    sex: BabySex | None
    milk: BabyMilk | None  # what milk: breast milk / formula / both
    feeding: BabyFeeding | None  # how it is given: breast / bottle / both
    # Strict: true / false / null only, not Pydantic's lax "yes", 1 or "off".
    solids: StrictBool | None  # started solids
    note: BabyDetailsNote | None = Field(repr=False)


class BabyDetailsOut(BaseModel):
    """A baby's answers. ``saved_at``: when a parent last saved them, None if never."""

    sex: BabySex | None
    milk: BabyMilk | None
    feeding: BabyFeeding | None
    solids: bool | None
    note: str | None = Field(repr=False)
    saved_at: datetime | None


class BabyCreate(BaseModel):
    # No min_length: an empty name gets check_baby_name's ``blank_name``, as spaces do (#442).
    name: BabyName = Field(max_length=100)
    birth_date: date | None = None
    timezone: TimezoneName = Field(default="Asia/Jerusalem", max_length=64)
    # Required when a consultant creates the family: when their access ends.
    access_until: FutureDatetime | None = None
    # The parent's "Add a baby" form sends the five answers (#455), even all blank, which
    # marks them as answered. Parents only: a consultant sending them gets 403. Left out
    # (older app versions, a consultant's "Add a family"): nothing is saved.
    details: BabyDetailsIn | None = None

    @model_validator(mode="after")
    def _check_birth_date(self) -> Self:
        if self.birth_date and self.birth_date > datetime.now(UTC).date():
            raise ValueError("birth_date cannot be in the future")
        return self


class MemberOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    display_name: str
    email: str  # stored data, not re-checked (see MeOut, #146)
    role: Role
    access_until: datetime | None
    has_access: bool
    is_me: bool


class MemberUpdate(BaseModel):
    """Change a consultant's end date. A past/now value would end access: use DELETE or
    ``end_now`` for that."""

    access_until: FutureDatetime | None = None
    end_now: bool = False

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.access_until is None) == (not self.end_now):
            raise ValueError("Give either access_until or end_now=true")
        return self


# ---------- invitations ----------


class InvitationCreate(BaseModel):
    email: EmailStr  # input stays checked: nothing new that the checker refuses (#146)
    role: Role
    access_until: FutureDatetime | None = None  # required for consultant invites

    @model_validator(mode="after")
    def _consultant_needs_date(self) -> Self:
        if self.role == Role.CONSULTANT and self.access_until is None:
            raise ValueError("access_until is required when inviting a consultant")
        if self.role == Role.PARENT and self.access_until is not None:
            raise ValueError("access_until only applies to consultants")
        return self


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str  # stored data, not re-checked (see MeOut, #146)
    role: Role
    access_until: datetime | None
    expires_at: datetime
    invited_by: str | None
    email_sent: bool | None = None  # only in the create response
    link: str | None = None  # only in the create response, to the inviter


class InvitationPublic(BaseModel):
    """What the invite landing page shows (to whoever holds the link)."""

    baby_name: str
    invited_by: str | None
    role: Role
    email: str  # stored data, not re-checked (see MeOut, #146)
    access_until: datetime | None
    status: Literal["pending", "accepted", "expired", "revoked"]


class MembersOut(BaseModel):
    members: list[MemberOut]
    invitations: list[InvitationOut]  # pending ones
    can_invite_parent: bool
    can_invite_consultant: bool


# ---------- comments ----------


class CommentCreate(BaseModel):
    body: Text = Field(min_length=1, max_length=4000)
    sleep_session_id: uuid.UUID | None = None


class CommentOut(BaseModel):
    id: uuid.UUID
    sleep_session_id: uuid.UUID | None
    author_id: uuid.UUID | None
    author_name: str
    author_role: Role | None
    body: str
    created_at: datetime
    is_mine: bool


class CommentsSeen(BaseModel):
    """Body of POST /comments/seen (#20): the thread just opened. No sleep = the general
    notes. ``up_to``: the ``created_at`` of the newest comment shown, so a comment that
    arrives between loading the thread and this call stays unread; the server never stores
    a time later than its own now. Without it: everything up to now."""

    model_config = ConfigDict(extra="forbid")

    sleep_session_id: uuid.UUID | None = None
    up_to: AwareDatetime | None = None


class UnreadAuthor(BaseModel):
    """Who wrote unread comments in a thread, as the comments screen names them."""

    name: str
    role: Role | None  # None: no longer a member of this baby (or the account is gone)


class UnreadThreadOut(BaseModel):
    """One thread with comments the member hasn't seen: a sleep's, or the general notes."""

    sleep_session_id: uuid.UUID | None  # None = the general notes
    sleep_start_at: datetime | None  # for "on the 14:05 sleep"; None for the general notes
    count: int = Field(ge=1)
    authors: list[UnreadAuthor]  # each author once, the one who wrote last first
    latest_at: datetime


class UnreadCommentsOut(BaseModel):
    """GET /comments/unread (#20): comments by others the member hasn't seen yet, newest
    thread first. Never the member's own comments, and never those of a consultant whose
    access has ended."""

    count: int = Field(ge=0)
    threads: list[UnreadThreadOut]


# ---------- sleep ----------


class SleepStart(BaseModel):
    """Body for the big red button. ``at`` defaults to now (server time)."""

    at: SleepTime | None = None
    notes: Text | None = Field(default=None, max_length=tuning.NOTES_MAX)


class SleepTags(BaseModel):
    """Where and how the baby fell asleep (#21): optional, on any sleep.

    Shared by stop, manual add and edit. ``None`` (or leaving the field out) means "not
    said". On an edit, a field left out keeps the stored tag and an explicit ``null`` clears
    it (see :meth:`tag_changes`). Unknown values are refused with 422 by the enums.
    """

    model_config = ConfigDict(extra="forbid")

    fell_asleep_where: FellAsleepWhere | None = None
    fell_asleep_how: FellAsleepHow | None = None

    def tag_changes(self) -> dict[str, FellAsleepWhere | FellAsleepHow | None]:
        """Only the tags this request actually sent, so an edit that leaves one out keeps it.

        ``model_fields_set`` tells "not sent" apart from an explicit ``null`` (= clear).
        """
        return {
            name: getattr(self, name)
            for name in SleepTags.model_fields
            if name in self.model_fields_set
        }


class SleepStop(SleepTags):
    """WAKE UP. ``at``: when the baby woke (now if left out). ``at_limit``: sent only by the
    late WAKE UP popup's "At the automatic stop time" (#157, #189), which sends the sleep's
    automatic stop time as ``at``. That end is the app's guess, so it is saved as an automatic
    stop and gets "Was this right?" (#30); the server still checks ``at`` against the limit.
    ``sleep_id``: the sleep the parent saw running, sent only by a WAKE UP that waited on the
    phone (#26); another sleep open now is refused with ``different_sleep_open``."""

    at: SleepTime | None = None
    at_limit: bool = False
    sleep_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _limit_needs_a_time(self) -> Self:
        if self.at_limit and self.at is None:
            raise ValueError("at_limit needs at (the automatic stop time)")
        return self


class SleepManualCreate(SleepTags):
    start_at: SleepTime
    end_at: SleepTime
    notes: Text | None = Field(default=None, max_length=tuning.NOTES_MAX)

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        # A fixed code as the problem's ``type`` and the same words as Edit's 409 (#112), so
        # the Add sheet shows its own translation, never "end_at ..." in English.
        if self.end_at <= self.start_at:
            raise PydanticCustomError("end_before_start", WAKE_BEFORE_START)
        if self.end_at > datetime.now(UTC):
            raise PydanticCustomError("end_in_future", END_IN_FUTURE)
        return self


class SleepUpdate(SleepTags):
    """Body of an edit (``PATCH …/sleep/{id}``): only the fields sent change.

    ``notes`` works like the tags (#271): left out keeps the note; ``null``, ``""`` or only
    spaces clear it; text replaces it. The edit sheet sends ``null`` for an emptied field,
    and leaves ``notes`` out when the field still shows its prefill (another parent's note stays).
    """

    start_at: SleepTime | None = None
    end_at: SleepTime | None = None
    notes: Text | None = Field(default=None, max_length=tuning.NOTES_MAX)

    def note_change(self) -> str | None:
        """The note as ``update_session`` takes it: None = not sent (keep), ``""`` = clear.

        ``model_fields_set`` tells "not sent" apart from an explicit ``null``, which the edit
        sheet sends when the parent empties the field: that ``null`` becomes ``""`` (clear).
        """
        if "notes" not in self.model_fields_set:
            return None
        return self.notes or ""


# The 409 for a new Supabase account whose email is on a row linked to another one (#289).
AccountRefusalCode = Literal["email_linked_elsewhere"]

# Refused invitations. Accepting: signed in with another email than the invited one (403, #478);
# already used, cancelled ("revoked") or expired (410), the family filled up meanwhile, or
# another accept saved at the same moment, so try again (409) (#555).
# Inviting (#360): your own email (422), already a member (409), no parent / consultant seat
# left (409), over the hourly limit (429).
InviteRefusalCode = Literal[
    "invite_other_email",
    "invite_accepted",
    "invite_revoked",
    "invite_expired",
    "invite_family_full",
    "invite_accept_retry",
    "invite_own_email",
    "invite_already_member",
    "invite_parents_full",
    "invite_consultant_full",
    "invite_rate_limited",
]


class RefusalOut(BaseModel):
    """Body of a refused request: the English ``detail`` as before, and the fixed ``code`` the
    app translates: a sleep change (#112), a sign-in (#289), accepting an invitation (#478,
    #555) or sending one (#360). A refusal with no code yet leaves ``code`` out.

    ``retry_after_minutes`` is only on the invite rate limit (``invite_rate_limited``): the
    same number as in its English text, so the app never reads it out of the sentence."""

    detail: str
    code: AnyRefusalCode | AccountRefusalCode | InviteRefusalCode | None = None
    retry_after_minutes: int | None = Field(default=None, ge=1)


class SleepOut(ORMModel):
    id: uuid.UUID
    baby_id: uuid.UUID
    start_at: datetime
    end_at: datetime | None
    duration_minutes: float | None
    source: SleepSource
    # How it ended (#29): button (WAKE UP), manual (typed in) or auto_limit (stopped by
    # the app at the age limit). None while the sleep is open.
    end_reason: EndReason | None = None
    notes: str | None
    fell_asleep_where: FellAsleepWhere | None = None  # #21
    fell_asleep_how: FellAsleepHow | None = None  # #21
    created_by_id: uuid.UUID | None
    comment_count: int = 0


class SleepLogOut(SleepOut):
    """One row of the log screen: a sleep plus where it belongs (#14).

    ``sleep_day`` and ``night`` come from ``sleepstats.label_sleeps``, so the log groups
    sleeps into the same sleep days as the dashboard and the chatbot (SLEEP_METRICS §1).
    ``can_reopen`` tells the sleep sheet whether to offer "Still asleep: reopen" (#175).
    """

    sleep_day: date  # local date of the sleep day; a 02:30 sleep belongs to the day before
    night: bool  # True = part of that day's night, False = a nap
    # Whether "Still asleep: reopen" would be accepted for this sleep now (#175): the reopen
    # endpoint's own rule (``services.sleep.reopen_refusal``), so the app never copies it.
    # True on at most one row, the newest, and only for a parent.
    can_reopen: bool = False
    # The sleep's length in whole minutes, rounded per sleep like the daily stats (#92), so
    # a sleep day's rows add up to its /stats totals. None while the sleep is open.
    whole_minutes: int | None = None


# ---------- add several sleeps at once (#38) ----------

# The most rows one "Add several" request may carry: tuning.BULK_MAX_ROWS (why 200, and what
# is safe to change, is said there; #152). Kept under this name, so
# ``from baby_sleep.schemas import BULK_MAX_ROWS`` keeps working.
BULK_MAX_ROWS = tuning.BULK_MAX_ROWS


class SleepBulkRow(SleepTags):
    """One row of ``POST /sleep/bulk``: a finished sleep, typed in after the fact.

    The times are plain ``datetime`` here, not ``AwareDatetime``: a time without an offset
    is reported as a problem of its row by ``services.sleep_bulk``, next to the other rows'
    problems, instead of refusing the whole request with a bare 422 that hides them. The
    service also checks the order, the future and overlaps, for the same reason.

    Where and how the baby fell asleep (#21) are optional, as everywhere: the form doesn't
    ask, an uploaded file may say (slice 2).
    """

    model_config = ConfigDict(extra="forbid")

    # The year and the UTC range are still checked here (#156): a time from year 1 (or one
    # past year 9999 in UTC) overflows when the service converts it to UTC.
    start_at: Annotated[datetime, AfterValidator(not_too_early), AfterValidator(fits_utc)]
    end_at: Annotated[datetime, AfterValidator(not_too_early), AfterValidator(fits_utc)]
    notes: Text | None = Field(default=None, max_length=tuning.NOTES_MAX)


class SleepBulkCreate(BaseModel):
    """Body of ``POST /sleep/bulk``: 1 to ``BULK_MAX_ROWS`` rows, saved all or nothing."""

    model_config = ConfigDict(extra="forbid")

    rows: list[SleepBulkRow] = Field(min_length=1, max_length=BULK_MAX_ROWS)


class SleepBulkRowResult(BaseModel):
    """What happened to one row of a saved batch. ``sleep_id`` is the new sleep, or for a
    duplicate the sleep already in the log that it matched."""

    index: int  # the row's position in the request, from 0
    status: Literal["added", "duplicate"]
    sleep_id: uuid.UUID


class SleepBulkOut(BaseModel):
    """Answer to a saved batch (201): how many were added, how many skipped as duplicates."""

    added: int
    skipped: int
    rows: list[SleepBulkRowResult]


class SleepBulkProblem(BaseModel):
    """One problem of one row in a refused batch (422, ``detail`` is a list of these).

    The same shape as FastAPI's own validation errors (``loc``, ``msg``, ``type``), so a
    client reads both the same way: ``loc`` is ``["body", "rows", <index>, <field>]``.
    ``type`` is a fixed code the app translates; ``msg`` is the English text. ``ctx`` names
    the other row for an overlap inside the batch: ``{"other_row": <index>}``.
    """

    loc: list[str | int]
    type: Literal[
        # The four codes Add / Edit also answer with (#112), from one list, so the two
        # screens can't drift apart.
        SleepRefusalCode,
        "naive_time",
        "overlaps_row",
        # Only from an uploaded file (``services.sleep_import``), where ``loc`` is
        # ``["file", "rows", <index>, <field>]``: a cell left empty, a cell that isn't a date
        # and time, a time the clocks skipped on the baby's clock, a where/how word not on the
        # list, a note longer than 2000 characters, "still asleep" for a sleep not running.
        "missing_value",
        "bad_time",
        "clock_gap",
        "bad_tag",
        "note_too_long",
        "still_asleep",
        # A time before ``tuning.EARLIEST_SLEEP_YEAR`` (#156).
        "too_early",
    ]
    msg: str
    ctx: dict[str, int] | None = None


# ---------- upload a file of sleeps (#38, slice 2) ----------


class SleepImportFileProblem(BaseModel):
    """Why a whole uploaded file can't be read (422, ``detail`` is a list of one of these).

    The same shape as ``SleepBulkProblem``, with ``loc`` = ``["file"]``. ``ctx`` gives the
    numbers for "too many rows" (sleeps in the file, duplicates included) and "too many new"
    (sleeps not yet in the log): ``{"max": 200, "rows": 250}``; and for "bad_quote" (a CSV
    quotation mark never closed or in the wrong place, #247) the line where that row starts,
    numbered as ``SleepImportRow.line``: ``{"line": 2}``.
    """

    loc: list[str]
    type: Literal[
        "too_big",
        "unreadable",
        "bad_quote",
        "missing_columns",
        "no_rows",
        "too_many_rows",
        "too_many_new",
    ]
    msg: str
    ctx: dict[str, int] | None = None


class SleepImportRow(BaseModel):
    """One line of an uploaded file, as read and checked.

    ``status``: "new" (would be added; the preview), "added" (saved), "duplicate" (the same
    start and end, to the minute, as a sleep already in the log: skipped) or "problem" (see
    ``problems``; nothing in the file is saved until every line is fine). ``start_text`` and
    ``end_text`` are the cells as written, to show a time that couldn't be read. ``long``:
    longer than ``tuning.BULK_LONG_SLEEP_MIN``, worth a second look (a warning, not a block).
    """

    line: int  # the line (spreadsheet row) in the file; the header is line 1
    start_at: datetime | None
    end_at: datetime | None
    start_text: str
    end_text: str
    notes: str | None
    fell_asleep_where: FellAsleepWhere | None = None
    fell_asleep_how: FellAsleepHow | None = None
    status: Literal["new", "added", "duplicate", "problem"]
    problems: list[SleepBulkProblem] = Field(default_factory=list)
    long: bool = False
    sleep_id: uuid.UUID | None = None  # the new sleep, or the logged one a duplicate matched


class SleepImportOut(BaseModel):
    """Answer to an upload: the preview (``saved`` false) or what was saved (201).

    ``added`` is the number of lines that would be added (preview) or were added, ``skipped``
    the duplicates, ``problems`` the lines with a problem (always 0 once saved).
    """

    saved: bool
    added: int
    skipped: int
    problems: int
    rows: list[SleepImportRow]


class SleepStatus(BaseModel):
    """What the main screen needs: is the baby asleep right now, and since when."""

    is_sleeping: bool
    current: SleepOut | None
    last_woke_at: datetime | None
    # When the current sleep would be stopped automatically (start + the age limit, #29),
    # so WAKE UP after that time can ask "end it now, or at the automatic stop time?". None when
    # the baby is awake.
    auto_stop_at: datetime | None = None


# ---------- questions about the log (#30) ----------


class SleepPromptOut(BaseModel):
    """One question for a parent about the log, shown when the app opens (#30).

    Which fields are filled depends on ``kind``:

    * ``review_auto_stop`` ("Was this right?"): ``sleep`` (the automatically stopped sleep),
      ``night`` (night or nap, from sleepstats) and ``can_still_asleep`` (whether "Still
      asleep" can reopen it: only the newest sleep, with nothing running), and
      ``stopped_on`` / ``started_on``: the baby's local date of the stop / the start, given
      only when the question should name the day (not today's date nor the current sleep
      day, #196), so "at 13:00" beside a running sleep doesn't read as today.
    * ``missing_night``: ``night_date``, the sleep day whose night has no sleep logged (or
      only from 04:00 on).
    * ``forgot_sleep``: ``awake_since`` (UTC), when the last logged sleep ended.

    ``gap_key`` names the question; the answer sends it back, so an answer to a question
    that has meanwhile been answered by the other parent (or no longer applies) is refused
    with 409. ``suggested_start`` / ``suggested_end`` (UTC) prefill "Add it" for the two
    questions that add a sleep.
    """

    kind: PromptKind
    gap_key: str
    sleep: SleepOut | None = None
    night: bool | None = None
    can_still_asleep: bool = False
    stopped_on: date | None = None
    started_on: date | None = None
    night_date: date | None = None
    awake_since: datetime | None = None
    suggested_start: datetime | None = None
    suggested_end: datetime | None = None


class SleepPromptAnswer(BaseModel):
    """What ``GET /sleep/prompt`` returns: the one question to ask now, or null."""

    prompt: SleepPromptOut | None


class ReviewAnswer(BaseModel):
    """The answer to "Was this right?" after an automatic stop (#30).

    * ``right``: the automatic end stays;
    * ``woke_at``: the baby woke up at ``woke_at`` (the end is edited, as in the log);
    * ``still_asleep``: the sleep is reopened, and stopped again later if nobody taps
      WAKE UP (``tuning.STILL_ASLEEP_EXTRA_MIN``).
    """

    model_config = ConfigDict(extra="forbid")

    sleep_id: uuid.UUID
    answer: Literal["right", "woke_at", "still_asleep"]
    woke_at: SleepTime | None = None

    @model_validator(mode="after")
    def _woke_at_only_with_its_answer(self) -> Self:
        if (self.answer == "woke_at") != (self.woke_at is not None):
            raise ValueError("woke_at is required with answer 'woke_at', and only then")
        return self


class GapAnswer(BaseModel):
    """The answer to "No night sleep logged…" or "Did you forget to log a sleep?" (#30).

    ``add``: log the sleep in ``sleep`` (checked like any sleep added by hand); ``no``: the
    log is right as it is. Either way the question isn't asked again, for either parent.
    """

    model_config = ConfigDict(extra="forbid")

    gap_key: Text = Field(min_length=1, max_length=64)
    answer: Literal["add", "no"]
    sleep: SleepManualCreate | None = None

    @model_validator(mode="after")
    def _sleep_only_when_adding(self) -> Self:
        if (self.answer == "add") != (self.sleep is not None):
            raise ValueError("sleep is required with answer 'add', and only then")
        return self


# ---------- stats (dashboards) ----------


class StatsDays(enum.IntEnum):
    """The dashboard windows, in sleep days: a week, two weeks or a month (#31).

    1/2/3-day windows exist in sleepstats too, but they're for the chatbot. An IntEnum
    (not ``Literal``) because query strings arrive as text and ``"7"`` must still match.
    """

    WEEK = 7
    TWO_WEEKS = 14
    MONTH = 30


class StatsDayOut(DailyStats):
    """One sleep day, exactly as ``sleepstats`` computed it (``sleep_daily_stats`` row).

    Same fields as :class:`~baby_sleep.sleepstats.daily.DailyStats`, so the dashboard and
    the chatbot always read the same numbers; definitions in docs/SLEEP_METRICS.md.
    Durations are minutes, clock times are the baby's local time, ``*_at`` are UTC.
    """


class StatsSummaryOut(WindowSummary):
    """The window summary from ``sleepstats.summarize()``: medians for clock times, means
    for durations, over complete days only. ``complete_days`` out of ``days`` lets the
    screen say "3 of 7 days complete" instead of showing a misleading average.

    ``per_day`` is left out of the response: the daily rows are in ``StatsOut.daily``.
    """

    per_day: list[DailyStats] = Field(default_factory=list, exclude=True)


class MeanMedian[T](BaseModel):
    """The mean and the median of one number over a window's complete days (null when
    there are none), so the screen can switch between them (#32)."""

    mean: T | None = None
    median: T | None = None


class StatsCentersOut(BaseModel):
    """Mean and median of the numbers on the main-screen card (#32), over the window's
    complete days. Where ``summary`` already has one of them (e.g. ``bedtime_median``,
    ``night_sleep_mean_min``) the value here is the same number.

    Clock times are local and averaged on the circles of docs/SLEEP_METRICS.md §7
    (bedtimes from noon, morning times from midnight); durations are minutes; wakings and
    naps per day have one decimal.
    """

    bedtime: MeanMedian[time]
    wake_time: MeanMedian[time]
    night_sleep_min: MeanMedian[int]
    night_wakings: MeanMedian[float]
    longest_stretch_min: MeanMedian[int]
    naps_count: MeanMedian[float]
    nap_min_total: MeanMedian[int]
    # Night + naps, for the trends screen's sleep-per-day chart (#33).
    total_sleep_min: MeanMedian[int]


class StatsTodayOut(BaseModel):
    """The current sleep day so far, for "today so far" on the main screen (#32).

    * ``date``: the sleep day ``now`` belongs to (``sleepstats.daily.sleep_day_of``).
    * ``day``: its ``sleep_daily_stats`` row so far (finished naps, morning wake), or null.
    * ``night_pending``: a newer night than the window's last one is logged but not over
      yet (docs/SLEEP_METRICS.md §6), so the card is still showing the night before.
    * ``awake_since`` (UTC) and ``current_wake_window_min`` (as of the request): the wake
      window running now. Null while asleep, while the night isn't over, and when the log
      has no row for today (e.g. nothing logged for days).
    """

    date: date
    day: StatsDayOut | None
    night_pending: bool
    awake_since: datetime | None
    current_wake_window_min: int | None


class StatsOut(BaseModel):
    """GET /api/babies/{id}/stats: one window (7, 14 or 30 sleep days).

    ``summary`` and ``centers`` are null and ``daily`` empty until the baby has a
    completed night. ``daily`` holds the sleep days with any data inside the window,
    oldest first. ``today`` is the current sleep day, whatever the window.
    """

    days: StatsDays
    summary: StatsSummaryOut | None
    centers: StatsCentersOut | None
    daily: list[StatsDayOut]
    today: StatsTodayOut


class MinMaxOut[T](BaseModel):
    """A range from ``min`` to ``max`` (both included)."""

    min: T
    max: T


class TypicalRangeOut(BaseModel):
    """The typical ranges for one age band, from ``planning/data/age_bands.json`` (#33).

    Guidelines and convention, never a target: ``total_sleep_evidence`` and
    ``schedule_evidence`` say which ("guideline", "convention", ...), and
    ``needs_review`` is the file's own flag (all bands are still true; validated in #215).
    Bands are shown whatever it says, so the screen still labels them as guidance.

    * ``min_months`` .. ``max_months``: the band's ages in completed months (``max``
      excluded, so 6..9 is "6-8 months").
    * ``total_sleep_min``: night + naps per day, in minutes.
    * ``bedtime_from`` .. ``bedtime_to``: local clock times.
    * ``naps_per_day``: naps per day.
    """

    band_id: str
    min_months: int
    max_months: int
    total_sleep_min: MinMaxOut[int]
    total_sleep_evidence: str
    bedtime_from: time
    bedtime_to: time
    # Whole numbers stay whole (2, not 2.0); a band could still give 1.5.
    naps_per_day: MinMaxOut[int | float]
    schedule_evidence: str
    needs_review: bool


class StatsTypicalOut(BaseModel):
    """GET /api/babies/{id}/stats/typical: the typical ranges for the baby's age (#33).

    ``age_months``: completed months today on the baby's clock (null without a birth
    date). ``range``: null without a birth date, when no band covers the age, or when the
    ranges are switched off in production (``tuning.TYPICAL_RANGES_IN_PRODUCTION``; staging
    always shows them).
    """

    age_months: int | None
    range: TypicalRangeOut | None


class HintLongAwake(BaseModel):
    """A sleep day that probably has a sleep missing from the log (#36): its longest wake
    window (``sleepstats`` ``wake_windows_min``, minutes) is longer than the baby's age
    allows, by the same check as "Did you forget to log a sleep?" (#30).
    ``usual_max_min`` is that age limit (minutes)."""

    date: date
    longest_awake_min: int = Field(ge=0)
    usual_max_min: int = Field(ge=0)


class HintAutoStopped(BaseModel):
    """A sleep the automatic stop (#29) ended at its age limit, not yet confirmed by a
    parent ("Was this right?", #30), so its end time is a guess (#36).

    ``date`` and ``night`` come from ``sleepstats`` (the sleep day it belongs to, night or
    nap). ``running``: the sleep is still open in the log but past its limit, shown as it
    will be once the stop is saved; the consultant's stats card uses it to say that its
    numbers (the saved stats) don't count that sleep yet (#199). Times are UTC, ``minutes``
    its length as stopped."""

    sleep_id: uuid.UUID
    date: date
    night: bool
    start_at: AwareDatetime
    end_at: AwareDatetime
    minutes: int = Field(ge=0)
    running: bool


class StatsHintsOut(BaseModel):
    """GET /api/babies/{id}/stats/hints: gentle data-quality hints (#36), never errors.

    Covers the sleep days ``first`` to ``last``: the ``days`` of the stats window (ending
    with the last completed night, or today when there is none) plus the days since, up to
    today. Both lists are oldest first and empty when nothing looks off.
    """

    days: StatsDays
    first: date
    last: date
    long_awake: list[HintLongAwake]
    auto_stopped: list[HintAutoStopped]


class StatsCompareOut(BaseModel):
    """GET /api/babies/{id}/stats/compare: this week vs the previous week and vs the last
    30 days (#34), exactly as ``sleepstats.compare.compare_week`` gives it.

    ``week`` is null until the baby has a completed night. Each comparison says whether
    there were enough complete days to compare (``enough_data``); when there were, each
    number has its change (``diff``: minutes, or wakings per night) and a ``direction``:
    "up", "down" or "same" ("about the same", below the thresholds in
    ``sleepstats.rules.STABLE``). The screen turns these into plain words.
    """

    week: WeekComparison | None


class WeeklyCommentOut(CommentOut):
    """One of the week's comments on the weekly summary (#23).

    ``sleep_day``: the sleep day it belongs to: its sleep's day (``label_sleeps``, the one
    day rule) or, for a general note, the sleep day it was written on. ``night``: whether
    its sleep is night sleep; null for a general note.
    """

    sleep_day: date
    night: bool | None


class WeeklySummaryOut(BaseModel):
    """GET /api/babies/{id}/stats/weekly: the shareable weekly summary (#23).

    * ``this_week``: the 7 sleep days ending with the last completed night, exactly the
      ``summary`` of ``GET /stats?days=7``.
    * ``previous_week``: ``summarize()`` over the 7 sleep days before it.
    * ``changes``: ``GET /stats/compare``'s "vs last week" comparison, unchanged, for the
      plain-words lines (#34).
    * ``comments``: the comments of this week's sleep days, oldest first: the newest
      ``tuning.WEEKLY_COMMENTS_MAX`` of them; ``more_comments`` counts the ones left out.

    All null (and no comments) until the baby has a completed night.
    """

    this_week: StatsSummaryOut | None
    previous_week: StatsSummaryOut | None
    changes: Comparison | None
    comments: list[WeeklyCommentOut]
    more_comments: int = Field(ge=0)


# ---------- chat ----------


class ChatAsk(BaseModel):
    # Stripped with Python's str.strip() before the length check, so a whitespace-only or
    # invisible-only question is refused (422) like an empty one, before anything is saved or
    # the LLM is asked (#106, #119). str.strip(), not Pydantic's strip_whitespace: they
    # disagree on some characters (e.g. "\x1f"), and the chatbot and the request-id hash use
    # str.strip().
    # NUL is refused last, so a question of only NUL keeps the "invisible" message (#119).
    message: Annotated[
        str,
        StringConstraints(max_length=2000),
        AfterValidator(_stripped_text),
        AfterValidator(check_text),
    ]
    # Made on the phone with crypto.randomUUID() for each question, and sent again with
    # every retry of it, so the question is answered once (#71). Must be a random
    # (version 4) UUID; optional so older app versions keep working.
    request_id: UUID4 | None = None


class ChatMessageOut(ORMModel):
    id: uuid.UUID
    role: str
    content: str
    kind: str
    created_at: datetime


class ChatTurnOut(BaseModel):
    question: ChatMessageOut
    answer: ChatMessageOut
