"""Export a baby's sleep log to Excel (.xlsx) or CSV, and the empty template to upload.

The Excel file has three sheets:
* **Sleep log**: one row per sleep, times in the baby's timezone, with its sleep day and
  whether it is night or a nap, and where and how the baby fell asleep when the parents said
  (#21), and how the sleep ended: "button" (WAKE UP), "automatic" (the app set the wake-up
  time, stopping a forgotten sleep at its time limit; it stays so after a parent's "Right")
  or "typed" (#174; empty only while it is running).
  New columns are added last, so the older columns keep their places. "How logged" says how
  the sleep was started (button or manual), "Ended" how it ended.
* **Daily totals**: per sleep day (SLEEP_METRICS §1, #14: the naps of D + the night that
  starts on the evening of D, so a 02:30 sleep counts for the day before): number of
  sleeps, naps, night, total, longest stretch. Minutes here are rounded per sleep to
  whole minutes, as in the daily stats, so they match the dashboard; the "Sleep log"
  sheet keeps each sleep's minutes to 0.1.
* **Comments**: everything parents and the consultant wrote.

Values are written as real numbers/dates (not formulas), so the file shows correctly
in previews (Gmail, WhatsApp, phone viewers) as well as in Excel and Google Sheets.

The **CSV** file is the "Sleep log" sheet alone, the same columns and rows as text (#38,
Yotam 5 Dec), built from the same rows (``_sleep_log_rows``). The **template** for uploading
sleeps (#38, slice 2) has the same columns too, so an exported file can be edited and
uploaded back (``services.sleep_import`` reads it).

**Text typed by people is never a formula** (#47): a spreadsheet runs a cell that starts with
"=" (and, in a CSV, "+", "-" or "@"), so a note or a comment could become a working link that
sends the file's data out. In the Excel file such text is stored as text (``_append``); in the
CSV it gets an apostrophe in front, as OWASP suggests (``_csv_text``).
"""

import csv
import enum
import io
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.models import Baby, BabyMember, Comment, EndReason, SleepSession, User, utcnow
from baby_sleep.services.auto_stop import shown_as_auto_stopped
from baby_sleep.services.sleep import sleep_labels
from baby_sleep.sleepstats.daily import Interval, SleepLabel
from baby_sleep.tuning import BULK_MAX_ROWS, NOTES_MAX

HEADER_FILL = PatternFill("solid", fgColor="2A2640")
HEADER_FONT = Font(bold=True, color="FFFFFF")
DT_FMT = "yyyy-mm-dd hh:mm"
DATE_FMT = "yyyy-mm-dd"
DUR_FMT = "[h]:mm"

# The "Sleep log" sheet's columns and widths, in order: shared by the Excel file, the CSV
# file and the upload template. New columns go last, so the older ones keep their places
# (#21); ``services.sleep_import`` finds the columns it reads by their names.
SLEEP_LOG_COLUMNS: tuple[tuple[str, int], ...] = (
    ("Sleep day", 12),
    ("Night or nap", 12),
    ("Fell asleep", 17),
    ("Woke up", 17),
    ("Duration", 10),
    ("Minutes", 9),
    ("How logged", 13),
    ("Notes", 40),
    ("Logged by", 14),
    ("Comments", 10),
    ("Fell asleep where", 17),
    ("Fell asleep how", 16),
    ("Ended", 11),
)
SLEEP_LOG_HEADERS = tuple(name for name, _ in SLEEP_LOG_COLUMNS)
STILL_ASLEEP = "still asleep"  # "Woke up" of the sleep still running; the upload reads it too

# The "Ended" column (#174): how each sleep ended, in the words Yotam chose. The upload
# ignores this column: a sleep added from a file is always typed in.
ENDED_TEXT: dict[EndReason, str] = {
    EndReason.BUTTON: "button",
    EndReason.AUTO_LIMIT: "automatic",
    EndReason.MANUAL: "typed",
}


def _ended_text(s: SleepSession) -> str | None:
    """The "Ended" cell (#174): empty only while the sleep is running (no end time). A
    finished sleep always has a reason (every path of the app sets one, and since #158 the
    database refuses a finished row without one); the column's type still allows None, so
    that case shows "typed", as the database's own default for a finished row does
    (``models._end_reason_on_insert``), never a blank that reads as "still running"."""
    if s.end_at is None:
        return None
    return ENDED_TEXT[s.end_reason or EndReason.MANUAL]


# What a cell of the sleep sheet may hold before it is written to Excel or to CSV.
Cell = str | int | float | date | datetime | timedelta | None

# A text cell starting with one of these is run as a formula by some spreadsheet (#47):
# "=" always, "+", "-" and "@" when a CSV is opened, tab and carriage return in some
# programs that drop them first.
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _local(dt: datetime | None, tz: ZoneInfo) -> datetime | None:
    """Excel has no timezones: write the baby's local wall-clock time, without tzinfo."""
    return dt.astimezone(tz).replace(tzinfo=None) if dt else None


def _tag_text(tag: enum.StrEnum | None) -> str | None:
    """A where/how tag as plain words ("on_their_own" → "on their own"); empty when not said."""
    return tag.value.replace("_", " ") if tag else None


def _append(ws: Worksheet, values: Sequence[Cell]) -> None:
    """Add a row. Text that starts with "=" is stored as text, not as a formula (#47):
    openpyxl makes any such string a formula, which Excel would then run."""
    ws.append(list(values))
    for cell in ws[ws.max_row]:
        if isinstance(cell.value, str) and cell.value.startswith("="):
            cell.data_type = "s"


def _sheet(ws: Worksheet, headers: Sequence[str], widths: Sequence[int]) -> None:
    ws.append(list(headers))
    for i, w in enumerate(widths, start=1):
        cell = ws.cell(row=1, column=i)
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"


def _finish(ws: Worksheet) -> None:
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions


@dataclass(frozen=True)
class _LogData:
    """Everything the export reads from the database, read once for any file format."""

    tz: ZoneInfo
    sessions: list[SleepSession]
    names: dict[uuid.UUID, str]  # member id → display name, former members included
    comments: list[Comment]
    comment_count: dict[uuid.UUID, int]  # sleep id → comments about it
    now: datetime


def _load(db: Session, baby: Baby, auto_stop_shown: bool = False) -> _LogData:
    """Read the baby's sleeps (oldest first), comments and the names of who wrote them.
    ``auto_stop_shown``: an overdue open sleep ends at its automatic stop, unsaved, as the
    parents will see it (a consultant's file, #176)."""
    tz = ZoneInfo(baby.timezone)
    now = utcnow()
    sessions = list(
        db.scalars(
            select(SleepSession)
            .where(SleepSession.baby_id == baby.id)
            .order_by(SleepSession.start_at)
        )
    )
    if auto_stop_shown:
        sessions = shown_as_auto_stopped(db, baby, sessions, now)
    names: dict[uuid.UUID, str] = {
        u.id: u.display_name
        for u in db.scalars(
            select(User)
            .join(BabyMember, BabyMember.user_id == User.id)
            .where(BabyMember.baby_id == baby.id)
        )
    }
    comments = list(
        db.scalars(select(Comment).where(Comment.baby_id == baby.id).order_by(Comment.created_at))
    )
    # Authors who have since left the family
    for c in comments:
        if c.author_id and c.author_id not in names and c.author:
            names[c.author_id] = c.author.display_name
    comment_count: dict[uuid.UUID, int] = defaultdict(int)
    for c in comments:
        if c.sleep_session_id:
            comment_count[c.sleep_session_id] += 1
    return _LogData(tz, sessions, names, comments, comment_count, now)


def _sleep_log_rows(data: _LogData, labels: dict[uuid.UUID, SleepLabel]) -> list[list[Cell]]:
    """One row per sleep, in the order of ``SLEEP_LOG_COLUMNS``: times on the baby's clock,
    the duration as a ``timedelta``, empty cells as None. Shared by Excel and CSV."""
    rows: list[list[Cell]] = []
    for s in data.sessions:
        minutes = s.duration_minutes
        rows.append(
            [
                labels[s.id].sleep_day,
                "night" if labels[s.id].night else "nap",
                _local(s.start_at, data.tz),
                _local(s.end_at, data.tz) if s.end_at else STILL_ASLEEP,
                timedelta(minutes=minutes) if minutes is not None else None,
                minutes,
                "button" if s.source.value == "button" else "manual",
                s.notes or "",
                data.names.get(s.created_by_id, "") if s.created_by_id else "",
                data.comment_count.get(s.id, 0) or None,
                _tag_text(s.fell_asleep_where),
                _tag_text(s.fell_asleep_how),
                _ended_text(s),
            ]
        )
    return rows


def _sleep_log_sheet(wb: Workbook, rows: list[list[Cell]]) -> None:
    """The "Sleep log" sheet: the headers, then ``rows`` with dates and durations formatted."""
    ws = wb.create_sheet("Sleep log")
    if wb.active is not None and wb.active.title == "Sheet":
        wb.remove(wb.active)
    _sheet(ws, SLEEP_LOG_HEADERS, [w for _, w in SLEEP_LOG_COLUMNS])
    for row in rows:
        _append(ws, row)
        r = ws.max_row
        ws.cell(r, 1).number_format = DATE_FMT
        ws.cell(r, 3).number_format = DT_FMT
        ws.cell(r, 4).number_format = DT_FMT
        ws.cell(r, 5).number_format = DUR_FMT
    _finish(ws)


def build_workbook(db: Session, baby: Baby, auto_stop_shown: bool = False) -> bytes:
    """The whole log as an Excel file: "Sleep log", "Daily totals" and "Comments".
    ``auto_stop_shown``: as in ``_load`` (a consultant's file, #176)."""
    data = _load(db, baby, auto_stop_shown)
    tz, sessions, names, comments, now = data.tz, data.sessions, data.names, data.comments, data.now
    # Sleep day and night/nap from sleepstats (#14), the same as the log screen.
    labels = sleep_labels(db, baby, sessions, now)

    wb = Workbook()
    _sleep_log_sheet(wb, _sleep_log_rows(data, labels))

    # ---- Daily totals ----
    # Finished sleeps only, as before: (whole minutes, is night) per sleep day. Rounded
    # per sleep like DailyStats (Interval.minutes), so the totals match the dashboard.
    days: dict[date, list[tuple[int, bool]]] = defaultdict(list)
    for s in sessions:
        if s.end_at is None or s.duration_minutes is None:
            continue
        minutes = Interval(s.start_at, s.end_at).minutes
        days[labels[s.id].sleep_day].append((minutes, labels[s.id].night))
    wd = wb.create_sheet("Daily totals")
    _sheet(
        wd,
        [
            "Sleep day",
            "Sleeps",
            "Naps (minutes)",
            "Night (minutes)",
            "Total sleep",
            "Total minutes",
            "Longest stretch",
        ],
        [12, 8, 15, 16, 12, 13, 15],
    )
    for day in sorted(days):
        mins = [m for m, _ in days[day]]
        night = sum(m for m, is_night in days[day] if is_night)
        _append(
            wd,
            [
                day,
                len(mins),
                sum(mins) - night,
                night,
                sum(mins) / 1440,
                sum(mins),
                max(mins) / 1440,
            ],
        )
        r = wd.max_row
        wd.cell(r, 1).number_format = DATE_FMT
        wd.cell(r, 5).number_format = DUR_FMT
        wd.cell(r, 7).number_format = DUR_FMT
    _finish(wd)

    # ---- Comments ----
    wc = wb.create_sheet("Comments")
    _sheet(wc, ["Written", "By", "About sleep starting", "Comment"], [17, 14, 20, 70])
    starts = {s.id: _local(s.start_at, tz) for s in sessions}
    for c in comments:
        _append(
            wc,
            [
                _local(c.created_at, tz),
                names.get(c.author_id, "Former member") if c.author_id else "Former member",
                starts.get(c.sleep_session_id) if c.sleep_session_id else "general note",
                c.body,
            ],
        )
        r = wc.max_row
        wc.cell(r, 1).number_format = DT_FMT
        wc.cell(r, 3).number_format = DT_FMT
        wc.cell(r, 4).alignment = Alignment(wrap_text=True, vertical="top")
    _finish(wc)

    wb.properties.title = f"{baby.name} sleep log"
    wb.properties.creator = "Baby Sleep Log"
    wb.properties.created = now.replace(tzinfo=None)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- CSV ----------


def _csv_text(text: str) -> str:
    """Text as a CSV cell that no spreadsheet runs as a formula (#47): an apostrophe goes in
    front of a leading = + - @, tab or carriage return. The upload takes it off again."""
    return "'" + text if text.startswith(FORMULA_START) else text


def _csv_cell(value: Cell) -> str:
    """One cell as CSV text, written the way the upload reads it back: dates as 2026-11-01,
    times as 2026-11-01 07:00 (whole minutes, as the Excel sheet shows them), durations as
    5:30, minutes to 0.1."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, timedelta):
        minutes = int(value.total_seconds() // 60)  # as Excel's [h]:mm shows it
        return f"{minutes // 60}:{minutes % 60:02d}"
    if isinstance(value, float):
        return f"{value:.1f}".removesuffix(".0")
    if isinstance(value, int):
        return str(value)
    return _csv_text(value)


def _csv_bytes(rows: list[Sequence[Cell]]) -> bytes:
    """Rows as a CSV file in UTF-8 with a byte order mark, so Excel shows Hebrew notes right."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    for row in rows:
        writer.writerow([_csv_cell(v) for v in row])
    return buf.getvalue().encode("utf-8-sig")


def build_csv(db: Session, baby: Baby, auto_stop_shown: bool = False) -> bytes:
    """The "Sleep log" sheet as a CSV file: the same columns and rows as the Excel file."""
    data = _load(db, baby, auto_stop_shown)
    labels = sleep_labels(db, baby, data.sessions, data.now)
    return _csv_bytes([SLEEP_LOG_HEADERS, *_sleep_log_rows(data, labels)])


# ---------- the template to upload sleeps (#38, slice 2) ----------

# The Excel template's second sheet: how to fill it in. English, like the export. The limits it
# states come from tuning.py, so the text follows them when they change (#152).
TEMPLATE_HELP = (
    "How to fill in the Sleep log sheet",
    "",
    "One sleep per row. Only two columns are needed:",
    "  Fell asleep: the date and time the sleep started, e.g. 2026-11-01 20:15",
    "  Woke up: the date and time the baby woke up, e.g. 2026-11-02 06:30",
    "Times are on the baby's clock (the time zone set for the baby in the app).",
    "",
    "You may also fill in:",
    f"  Notes: anything, up to {NOTES_MAX} characters",
    "  Fell asleep where: crib, contact, stroller, car or other",
    "  Fell asleep how: on their own, breast, bottle, rocked or other",
    "",
    "Leave the other columns empty: the app fills them in.",
    f"At most {BULK_MAX_ROWS} sleeps per file. Nothing is saved until every row is fine;",
    "a sleep already in the log is skipped, so uploading a file twice is harmless.",
    "An exported file (CSV or Excel) can be edited and uploaded back the same way.",
)


def build_template_csv() -> bytes:
    """The empty CSV template: the header row of the "Sleep log" sheet."""
    return _csv_bytes([SLEEP_LOG_HEADERS])


def build_template_xlsx() -> bytes:
    """The empty Excel template: an empty "Sleep log" sheet and a "How to fill in" sheet."""
    wb = Workbook()
    _sleep_log_sheet(wb, [])
    help_ws = wb.create_sheet("How to fill in")
    help_ws.column_dimensions["A"].width = 90
    for line in TEMPLATE_HELP:
        help_ws.append([line])
    help_ws["A1"].font = Font(bold=True)
    wb.properties.title = "Sleep log template"
    wb.properties.creator = "Baby Sleep Log"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
