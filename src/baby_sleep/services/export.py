"""Export a baby's sleep log to Excel (.xlsx).

Three sheets:
* **Sleep log**: one row per sleep, times in the baby's timezone, with its sleep day and
  whether it is night or a nap, and where and how the baby fell asleep when the parents said
  (#21; the last two columns, so the older columns keep their places).
* **Daily totals**: per sleep day (SLEEP_METRICS §1, #14: the naps of D + the night that
  starts on the evening of D, so a 02:30 sleep counts for the day before): number of
  sleeps, naps, night, total, longest stretch. Minutes here are rounded per sleep to
  whole minutes, as in the daily stats, so they match the dashboard; the "Sleep log"
  sheet keeps each sleep's minutes to 0.1.
* **Comments**: everything parents and the consultant wrote.

Values are written as real numbers/dates (not formulas), so the file shows correctly
in previews (Gmail, WhatsApp, phone viewers) as well as in Excel and Google Sheets.
"""

import enum
import io
import uuid
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.models import Baby, BabyMember, Comment, SleepSession, User, utcnow
from baby_sleep.services.sleep import sleep_labels
from baby_sleep.sleepstats.daily import Interval

HEADER_FILL = PatternFill("solid", fgColor="2A2640")
HEADER_FONT = Font(bold=True, color="FFFFFF")
DT_FMT = "yyyy-mm-dd hh:mm"
DATE_FMT = "yyyy-mm-dd"
DUR_FMT = "[h]:mm"


def _local(dt: datetime | None, tz: ZoneInfo) -> datetime | None:
    """Excel has no timezones: write the baby's local wall-clock time, without tzinfo."""
    return dt.astimezone(tz).replace(tzinfo=None) if dt else None


def _tag_text(tag: enum.StrEnum | None) -> str | None:
    """A where/how tag as plain words ("on_their_own" → "on their own"); empty when not said."""
    return tag.value.replace("_", " ") if tag else None


def _sheet(ws: Worksheet, headers: list[str], widths: list[int]) -> None:
    ws.append(headers)
    for i, w in enumerate(widths, start=1):
        cell = ws.cell(row=1, column=i)
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"


def _finish(ws: Worksheet) -> None:
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions


def build_workbook(db: Session, baby: Baby) -> bytes:
    tz = ZoneInfo(baby.timezone)
    sessions = list(
        db.scalars(
            select(SleepSession)
            .where(SleepSession.baby_id == baby.id)
            .order_by(SleepSession.start_at)
        )
    )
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

    now = utcnow()
    # Sleep day and night/nap from sleepstats (#14), the same as the log screen.
    labels = sleep_labels(db, baby, sessions, now)

    wb = Workbook()

    # ---- Sleep log ----
    ws = wb.create_sheet("Sleep log")
    if wb.active is not None and wb.active.title == "Sheet":
        wb.remove(wb.active)
    _sheet(
        ws,
        [
            "Sleep day",
            "Night or nap",
            "Fell asleep",
            "Woke up",
            "Duration",
            "Minutes",
            "How logged",
            "Notes",
            "Logged by",
            "Comments",
            "Fell asleep where",
            "Fell asleep how",
        ],
        [12, 12, 17, 17, 10, 9, 13, 40, 14, 10, 17, 16],
    )
    for s in sessions:
        start = s.start_at.astimezone(tz).replace(tzinfo=None)
        minutes = s.duration_minutes
        ws.append(
            [
                labels[s.id].sleep_day,
                "night" if labels[s.id].night else "nap",
                start,
                _local(s.end_at, tz) if s.end_at else "still asleep",
                (minutes / 1440) if minutes is not None else None,
                minutes,
                "button" if s.source.value == "button" else "manual",
                s.notes or "",
                names.get(s.created_by_id, "") if s.created_by_id else "",
                comment_count.get(s.id, 0) or None,
                _tag_text(s.fell_asleep_where),
                _tag_text(s.fell_asleep_how),
            ]
        )
        r = ws.max_row
        ws.cell(r, 1).number_format = DATE_FMT
        ws.cell(r, 3).number_format = DT_FMT
        ws.cell(r, 4).number_format = DT_FMT
        ws.cell(r, 5).number_format = DUR_FMT
    _finish(ws)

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
        wd.append(
            [
                day,
                len(mins),
                sum(mins) - night,
                night,
                sum(mins) / 1440,
                sum(mins),
                max(mins) / 1440,
            ]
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
        wc.append(
            [
                _local(c.created_at, tz),
                names.get(c.author_id, "Former member") if c.author_id else "Former member",
                starts.get(c.sleep_session_id) if c.sleep_session_id else "general note",
                c.body,
            ]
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
