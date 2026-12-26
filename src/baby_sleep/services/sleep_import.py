"""Upload sleeps from a CSV or Excel file (#38, slice 2): read, preview, save.

The file has the columns of the export's "Sleep log" sheet (``export.SLEEP_LOG_COLUMNS``), so
the template, an exported file and a hand-made sheet all work. Columns are found by their
header, in any order, without minding case or spaces:

* **Fell asleep** and **Woke up** (needed): a date and time each, ``2026-11-01 20:15`` (with
  or without seconds, a ``T`` instead of the space also fine), or a real date cell in Excel.
  They are times **on the baby's clock**, the way the export writes them; a time that carries
  its own offset (``2026-11-01T18:15:00+00:00``) keeps it.
* **Notes**, **Fell asleep where**, **Fell asleep how** (optional): the where/how words as the
  export writes them ("on their own").
* Anything else (sleep day, minutes, how logged, ended, ...) is the app's own and ignored, so
  an export from before a column was added (such as "Ended", #174) uploads back the same.

Then the rows go through the same checks as the "Add several" form (``services.sleep_bulk``):
all or nothing, duplicates (to the minute) skipped, and the long-sleep flag. A file may have
up to ``tuning.IMPORT_MAX_FILE_ROWS`` sleeps, but add at most ``BULK_MAX_ROWS`` new ones:
duplicates don't count, so a whole export can be uploaded back (Yotam's decision on #182).
``import_file(..., save=False)`` is the preview: each line's status and problems, nothing
written.

A problem with the whole file (not a CSV or .xlsx file, too big, a quotation mark in the
wrong place, no "Fell asleep" column, too many rows, too many new sleeps) raises
``ImportFileError``. Problems of single lines are listed per line, with
``loc = ["file", "rows", <index>, <field>]`` where ``<index>`` counts the file's non-blank
lines from 0 (the app shows the line number the file itself has,
``SleepImportRow.line``).
"""

import csv
import io
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from openpyxl import load_workbook
from sqlalchemy.orm import Session

from baby_sleep import tuning
from baby_sleep.models import Baby, FellAsleepHow, FellAsleepWhere, User
from baby_sleep.schemas import (
    BULK_MAX_ROWS,
    TOO_EARLY,
    SleepBulkProblem,
    SleepBulkRow,
    SleepImportFileProblem,
    SleepImportOut,
    SleepImportRow,
    is_too_early,
)
from baby_sleep.services import sleep_bulk
from baby_sleep.services.export import FORMULA_START, STILL_ASLEEP
from baby_sleep.services.sleep import get_open_session, lock_baby_sleeps

# The columns read, by their header in lower case → the field they fill.
COLUMNS = {
    "fell asleep": "start_at",
    "woke up": "end_at",
    "notes": "notes",
    "fell asleep where": "fell_asleep_where",
    "fell asleep how": "fell_asleep_how",
}
REQUIRED = ("fell asleep", "woke up")
NOTES_MAX = tuning.NOTES_MAX  # the same for every way of writing a note (#152)
TEXT_SHOWN_MAX = 40  # a cell that couldn't be read is shown back, cut to this many characters

# Fixed English texts; the app shows its own translation of each ``type``.
MISSING_VALUE = "This cell is empty"
BAD_TIME = "Not a date and time; write it like 2026-11-01 20:15"
CLOCK_GAP = "This time doesn't exist on the baby's clock (the clocks moved forward)"
BAD_TAG = "Not one of the words this column takes"
NOTE_TOO_LONG = f"The note is longer than {NOTES_MAX} characters"
STILL_ASLEEP_MSG = "Only finished sleeps can be added: fill in the wake-up time"
OVERLAPS_LINE = "Overlaps line {line} of this file"
TOO_BIG = "The file is too big"
UNREADABLE_CSV = "Save the file as CSV UTF-8 and try again"
BAD_QUOTE = "A quotation mark (\") isn't closed or is in the wrong place"

ZIP_MAGIC = b"PK\x03\x04"  # every .xlsx file is a zip
OLE_MAGIC = b"\xd0\xcf\x11\xe0"  # the old .xls format, which openpyxl can't read


class ImportFileError(Exception):
    """The whole file can't be used; ``problem`` says why (the answer is 422)."""

    def __init__(
        self, kind: str, msg: str, ctx: dict[str, int] | None = None
    ) -> None:  # kind: SleepImportFileProblem.type
        super().__init__(msg)
        self.problem = SleepImportFileProblem.model_validate(
            {"loc": ["file"], "type": kind, "msg": msg, "ctx": ctx}
        )


# ---------- reading the file into a table ----------


def _check_unpacked_size(data: bytes) -> None:
    """Refuse an .xlsx file whose contents unpack to more than the limit (a "zip bomb"). The
    sizes come from the zip's own directory; a file that lies about them fails to unpack
    later, which openpyxl reports as an error."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            unpacked = sum(info.file_size for info in z.infolist())
    except (zipfile.BadZipFile, ValueError) as e:
        raise ImportFileError("unreadable", "This Excel file can't be opened") from e
    if unpacked > tuning.IMPORT_MAX_UNPACKED_BYTES:
        raise ImportFileError("too_big", "This Excel file is too big")


@dataclass(frozen=True)
class Table:
    """A file's non-blank rows, each with its line (spreadsheet row) number in the file, and
    how many non-blank rows the file has. ``rows`` may stop early (an Excel sheet keeps only
    the header and one row more than the limit), ``count`` never does, so "the file has 540
    sleeps" gives the real number."""

    rows: list[tuple[int, list[object]]]
    count: int


def _xlsx_table(data: bytes) -> Table:
    """The non-blank rows of the "Sleep log" sheet of an Excel file (or of its first sheet).

    Limits, because a tiny file can otherwise use hours of CPU or more memory than the
    server has (reviews of #182):

    * at most ``tuning.IMPORT_MAX_SHEET_ROWS`` rows are read, blank ones included (openpyxl
      hands over every empty row before a far-away cell);
    * only the first ``tuning.IMPORT_MAX_COLUMNS`` columns (openpyxl pads every row to the
      sheet's widest column, so one cell in column 16,384 would make each row 16,384 cells);
    * blank rows aren't kept, and after the header and one row more than
      ``tuning.IMPORT_MAX_FILE_ROWS`` the rest are only counted, not kept.
    """
    _check_unpacked_size(data)
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # openpyxl raises many kinds for a broken file
        raise ImportFileError("unreadable", "This Excel file can't be opened") from e
    try:
        ws = wb["Sleep log"] if "Sleep log" in wb.sheetnames else wb.worksheets[0]
        rows: list[tuple[int, list[object]]] = []
        count = 0
        cells = ws.iter_rows(values_only=True, max_col=tuning.IMPORT_MAX_COLUMNS)
        for n, values in enumerate(cells, start=1):
            if n > tuning.IMPORT_MAX_SHEET_ROWS:
                raise ImportFileError(
                    "too_big", f"The sheet has more than {tuning.IMPORT_MAX_SHEET_ROWS} rows"
                )
            row = list(values)
            if _blank(row):
                continue
            count += 1
            if count <= tuning.IMPORT_MAX_FILE_ROWS + 2:  # the header, the limit, one more
                rows.append((n, row))
        return Table(rows, count)
    except ImportFileError:
        raise
    except Exception as e:
        raise ImportFileError("unreadable", "This Excel file can't be opened") from e
    finally:
        wb.close()


def _csv_table(data: bytes) -> Table:
    """The non-blank rows of a CSV file, as text. UTF-8 (with or without the byte order mark
    Excel adds); the separator is a comma, or a semicolon or tab when the header uses one
    (Excel in some languages saves CSV with semicolons). Lines may end in CRLF, LF or CR
    alone (Excel for Mac's "CSV (Macintosh)").

    Quotes are read strictly (#247): a ``"`` opened and never closed, or text right after a
    closing ``"``, is a "bad_quote" problem naming the line where that row starts. Without
    it, a stray ``"`` in a hand-typed note quietly took every line after it into the note.
    The CSV way of quoting still works: a quoted note with line breaks (the export writes
    these), doubled quotes inside a quoted cell (``""``), and a ``"`` inside an unquoted cell."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ImportFileError("unreadable", UNREADABLE_CSV) from e
    if "\x00" in text:  # e.g. UTF-16 without a byte order mark, which decodes as UTF-8
        raise ImportFileError("unreadable", UNREADABLE_CSV)
    first = re.split(r"\r\n|\r|\n", text, maxsplit=1)[0]
    delimiter = max((",", ";", "\t"), key=first.count) if first else ","
    # newline="": the csv module then finds the line ends itself, CR alone included.
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    rows: list[list[object]] = []
    try:
        for row in reader:  # one by one, so an error knows the row it is in
            rows.append(list(row))
    except csv.Error as e:
        # The row that failed is the next one; a row's number is as below.
        raise _csv_error(e, text, line=len(rows) + 1) from e
    # A row's number is its record's number, as a spreadsheet numbers it.
    kept = [(n, row) for n, row in enumerate(rows, start=1) if not _blank(row)]
    return Table(kept, len(kept))


def _csv_error(error: csv.Error, text: str, line: int) -> ImportFileError:
    """The ``ImportFileError`` for a CSV the csv module gave up on at row ``line``.

    Besides a quote in the wrong place, the module refuses a cell longer than 128 KB. A
    quote never closed in a long file reaches that size before the end of the file, so in a
    file with a quote it is the same problem; in one without, the file is junk."""
    if "field larger than field limit" in str(error) and '"' not in text:
        return ImportFileError("unreadable", UNREADABLE_CSV)
    return ImportFileError("bad_quote", BAD_QUOTE, {"line": line})


def declared_too_big(content_length: str | None) -> bool:
    """Whether an upload's ``Content-Length`` header already says it is too big (#247).

    The header counts the whole request: the file and its multipart wrapping (field name,
    file name, boundaries), hence ``tuning.IMPORT_MULTIPART_ALLOWANCE_BYTES`` on top of the
    file's limit. A file a little over the limit can pass this check; the check after
    reading (``_table``) still refuses it. No header (a body sent in chunks) or a header
    that isn't a number: False, and the check after reading decides."""
    if content_length is None or not content_length.isdigit():
        return False
    return int(content_length) > tuning.IMPORT_MAX_BYTES + tuning.IMPORT_MULTIPART_ALLOWANCE_BYTES


def _table(data: bytes) -> Table:
    """The file's non-blank rows: an Excel file by its content (phones don't always keep the
    file name), anything else as CSV."""
    if len(data) > tuning.IMPORT_MAX_BYTES:
        raise ImportFileError("too_big", TOO_BIG)
    if data.startswith(OLE_MAGIC):
        raise ImportFileError("unreadable", "Old Excel files (.xls) can't be read: save as .xlsx")
    return _xlsx_table(data) if data.startswith(ZIP_MAGIC) else _csv_table(data)


def _blank(row: list[object]) -> bool:
    return all(v is None or str(v).strip() == "" for v in row)


# ---------- reading the rows ----------


@dataclass
class _Line:
    """One non-blank line of the file, as read (before the checks against the log)."""

    line: int  # the line (spreadsheet row) number in the file, from 1
    start_text: str
    end_text: str
    start: datetime | None = None
    end: datetime | None = None
    # An Excel time with half a second or more (11:00:59.7) also read cut to the second
    # (11:00:59), when that differs from ``start`` / ``end`` (``_cut_reading``, #207).
    start_cut: datetime | None = None
    end_cut: datetime | None = None
    still_asleep: bool = False  # "Woke up" says "still asleep"
    notes: str | None = None
    where: FellAsleepWhere | None = None
    how: FellAsleepHow | None = None
    problems: list[tuple[str, str, str]] = field(default_factory=list)  # (field, type, msg)


def _text(value: object) -> str:
    """A cell as text: stripped, and without the apostrophe the CSV export puts in front of
    text that looks like a formula (``export._csv_text``)."""
    text = "" if value is None else str(value).strip()
    if text.startswith("'") and text[1:].startswith(FORMULA_START):
        text = text[1:]
    return text


def _on_baby_clock(wall: datetime, tz: ZoneInfo) -> datetime | None:
    """A wall-clock time on the baby's clock as an instant, or None for a time the clocks
    skipped (02:30 on the night they move forward). A time the clocks go through twice
    (the night they move back) is the first of the two, as everywhere in Python; the
    duplicate check also tries the second (``_second_reading``)."""
    aware = wall.replace(tzinfo=tz)
    if aware.astimezone(UTC).astimezone(tz).replace(tzinfo=None) != wall:
        return None
    return aware


def _second_reading(aware: datetime) -> datetime | None:
    """The other instant of a wall-clock time the clocks go through twice (01:30 on the night
    they move back: the second 01:30, an hour later), else None. Only for a time read on the
    baby's clock, not one the file gave with its own offset."""
    if not isinstance(aware.tzinfo, ZoneInfo):
        return None
    second = aware.replace(fold=1)
    return second if second.utcoffset() != aware.utcoffset() else None


def _readings(aware: datetime, cut: datetime | None = None) -> list[datetime]:
    """Every way a time of the file can be read, the usual one first: ``aware`` and, for a
    time the clocks go through twice, its second reading; then the same for ``cut``, the time
    cut to the second (``_cut_reading``), when there is one."""
    out = []
    for t in (aware, cut):
        if t is not None:
            second = _second_reading(t)
            out += [t] if second is None else [t, second]
    return out


def _cut_reading(value: object, tz: ZoneInfo, rounded: datetime | None) -> datetime | None:
    """An Excel time with half a second or more past the second, cut to the second instead
    of rounded, or None when the two are the same (or the cell isn't a time).

    ``_read_time`` rounds an Excel time to the second. For a button sleep the export wrote
    with its seconds, that can move it into the next minute (11:00:59.7 -> 11:01:00), so the
    line no longer matches the logged sleep (to the minute, ``sleep_bulk.minute_key``) and
    overlaps it instead (#207). Cut, it is 11:00:59: the minute the app and Excel show. The
    duplicate check tries both readings; a line that matches nothing keeps the rounded one.
    """
    if rounded is None or not isinstance(value, datetime) or value.microsecond < 500_000:
        return None
    cut = _on_baby_clock(value.replace(tzinfo=None, microsecond=0), tz)
    # None also when ``_read_time`` already took the cut time (rounded into the spring gap).
    return None if cut == rounded else cut


def _read_time(value: object, tz: ZoneInfo, line: _Line, name: str) -> datetime | None:
    """A "Fell asleep" / "Woke up" cell as an instant, or None with the problem noted."""
    try:
        return _parse_time(value, tz, line, name)
    except OverflowError:  # past year 9999 in UTC, e.g. 9999-12-31 23:00 in New York (#156)
        line.problems.append((name, "bad_time", BAD_TIME))
        return None


def _parse_time(value: object, tz: ZoneInfo, line: _Line, name: str) -> datetime | None:
    """``_read_time`` itself; may raise ``OverflowError`` at the far end of the calendar."""
    if isinstance(value, datetime):  # a real date cell in Excel: a wall-clock time
        # Excel keeps times as fractions of a day, so 20:00 can come back a hair early.
        wall = (value + timedelta(microseconds=500_000)).replace(tzinfo=None, microsecond=0)
        cut = value.replace(tzinfo=None, microsecond=0)
        if _on_baby_clock(wall, tz) is None and _on_baby_clock(cut, tz) is not None:
            # 01:59:59.7 on the spring night rounds into the hour the clocks skip (02:00);
            # cut, it is a real time, the one the app shows (#207).
            wall = cut
    else:
        text = _text(value)
        if not text:
            line.problems.append((name, "missing_value", MISSING_VALUE))
            return None
        try:
            # "2026-11-01 20:15", with seconds, with a "T", or with an offset. A date alone
            # isn't a time: it would silently mean midnight.
            if ":" not in text:
                raise ValueError(text)
            parsed = datetime.fromisoformat(text)
        except ValueError:
            line.problems.append((name, "bad_time", BAD_TIME))
            return None
        # A time with its own offset is kept as written; one without is on the baby's clock.
        wall = parsed if parsed.tzinfo is not None else parsed.replace(microsecond=0)
    # The same rule as the API's (``schemas.not_too_early``), on the time as the file gives it,
    # before any conversion: year 1 would overflow when converted to UTC (#156).
    if is_too_early(wall):
        line.problems.append((name, "too_early", TOO_EARLY))
        return None
    aware = wall if wall.tzinfo is not None else _on_baby_clock(wall, tz)
    if aware is not None:
        aware.astimezone(UTC)  # every later step works in UTC: overflow here, not later
    if aware is None:
        line.problems.append((name, "clock_gap", CLOCK_GAP))
    return aware


def _read_tag[T: (FellAsleepWhere, FellAsleepHow)](
    value: object, kind: type[T], line: _Line, name: str
) -> T | None:
    """A where/how cell ("on their own", "Crib") as its value, None when empty."""
    text = _text(value).casefold().replace(" ", "_")
    if not text:
        return None
    try:
        return kind(text)
    except ValueError:
        line.problems.append((name, "bad_tag", BAD_TAG))
        return None


def _cell_text(value: object) -> str:
    """A time cell as written, to show back next to its problem."""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return _text(value)[:TEXT_SHOWN_MAX]


def _read_lines(table: Table, tz: ZoneInfo) -> list[_Line]:
    """The file's non-blank lines after the header, read into ``_Line``s."""
    numbered = table.rows
    if not numbered:
        raise ImportFileError("no_rows", "The file is empty")
    header = numbered[0][1]
    columns: dict[str, int] = {}
    for i, name in enumerate(header):
        key = " ".join(_text(name).casefold().split())
        if key in COLUMNS and key not in columns:
            columns[key] = i
    if any(name not in columns for name in REQUIRED):
        raise ImportFileError(
            "missing_columns", 'The file needs the columns "Fell asleep" and "Woke up"'
        )
    data = numbered[1:]
    if not data:
        raise ImportFileError("no_rows", "The file has no sleeps under its header")
    if table.count - 1 > tuning.IMPORT_MAX_FILE_ROWS:  # the header doesn't count
        raise ImportFileError(
            "too_many_rows",
            f"At most {tuning.IMPORT_MAX_FILE_ROWS} sleeps per file",
            {"max": tuning.IMPORT_MAX_FILE_ROWS, "rows": table.count - 1},
        )

    def cell(row: list[object], name: str) -> object:
        i = columns.get(name)
        return row[i] if i is not None and i < len(row) else None

    lines = []
    for n, row in data:
        start_v, end_v = cell(row, "fell asleep"), cell(row, "woke up")
        line = _Line(n, _cell_text(start_v), _cell_text(end_v))
        line.start = _read_time(start_v, tz, line, "start_at")
        line.start_cut = _cut_reading(start_v, tz, line.start)
        if _text(end_v).casefold() == STILL_ASLEEP:
            line.still_asleep = True
        else:
            line.end = _read_time(end_v, tz, line, "end_at")
            line.end_cut = _cut_reading(end_v, tz, line.end)
        notes = _text(cell(row, "notes"))
        if len(notes) > NOTES_MAX:
            line.problems.append(("notes", "note_too_long", NOTE_TOO_LONG))
        line.notes = notes[:NOTES_MAX] or None
        line.where = _read_tag(
            cell(row, "fell asleep where"), FellAsleepWhere, line, "fell_asleep_where"
        )
        line.how = _read_tag(cell(row, "fell asleep how"), FellAsleepHow, line, "fell_asleep_how")
        lines.append(line)
    return lines


# ---------- checking and saving ----------


def _file_problem(
    index: int, name: str, kind: str, msg: str, other: int | None = None
) -> SleepBulkProblem:
    """A problem of the file's line ``index`` (from 0), in the shape of the bulk problems."""
    return SleepBulkProblem.model_validate(
        {
            "loc": ["file", "rows", index, name],
            "type": kind,
            "msg": msg,
            "ctx": None if other is None else {"other_row": other},
        }
    )


def _match_running(db: Session, baby_id: uuid.UUID, line: _Line) -> uuid.UUID | None:
    """For a "still asleep" line: the running sleep's id when the line is that sleep (an
    exported file uploaded back while the baby sleeps), else None with the problem noted."""
    running = get_open_session(db, baby_id)
    if running is not None and line.start is not None:
        logged = sleep_bulk.to_the_minute(running.start_at)
        # either reading of a repeated hour, rounded or cut to the second
        for start in _readings(line.start, line.start_cut):
            if logged == sleep_bulk.to_the_minute(start):
                line.start = start.astimezone(UTC)
                return running.id
    line.problems.append(("end_at", "still_asleep", STILL_ASLEEP_MSG))
    return None


def _prefer_logged_readings(db: Session, baby_id: uuid.UUID, lines: list[_Line]) -> None:
    """For lines with a time that can be read more than one way: if another reading makes
    the line a sleep already in the log, to the minute, it is read that way. Otherwise the
    line keeps the first reading. One query for all such lines. The other readings are:

    * a time in the hour the clocks go through twice (the night they move back): the second
      01:xx. So an exported file uploaded back, with a sleep in the second 01:xx, is a
      duplicate, not an overlap with itself (Yotam's decision on #182);
    * an Excel time with half a second or more: cut to the second instead of rounded
      (``_cut_reading``), so a button sleep that woke at 11:00:59.7 is still the 11:00 one
      (#207).

    A chosen time is stored as a UTC instant: two times on one ZoneInfo compare as wall
    clocks, whichever reading they are, so 01:50 (first) to 01:10 (second) would look like a
    wake-up before the start."""
    both: list[tuple[_Line, list[datetime], list[datetime]]] = []
    for line in lines:
        if line.start is None or line.end is None or line.still_asleep:
            continue
        starts = _readings(line.start, line.start_cut)
        ends = _readings(line.end, line.end_cut)
        if len(starts) > 1 or len(ends) > 1:
            both.append((line, starts, ends))
    if not both:
        return
    # One query per stretch of such lines (a file a year long has two autumn nights: the
    # sleeps between them aren't needed).
    windows = sorted(
        (min(t.astimezone(UTC) for t in s), max(t.astimezone(UTC) for t in e)) for _, s, e in both
    )
    merged: list[list[datetime]] = []
    for lo, hi in windows:
        # A difference, not ``end + 1 day``: that sum overflows for a line ending in 9999.
        if merged and lo - merged[-1][1] <= timedelta(days=1):
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    by_minute: dict[tuple[datetime, datetime], uuid.UUID] = {}
    for lo, hi in merged:
        # The whole minute at both ends, as in ``sleep_bulk._logged_sleeps``: a 20 s sleep in
        # the second 01:30 is read 01:30 - 01:30 and must still be found (#237).
        found = sleep_bulk.logged_between(
            db, baby_id, sleep_bulk.to_the_minute(lo), sleep_bulk.a_minute_after(hi)
        )
        by_minute |= sleep_bulk.logged_by_minute(found)
    for line, starts, ends in both:
        line.start, line.end = starts[0].astimezone(UTC), ends[0].astimezone(UTC)
        match = next(
            ((s, e) for s in starts for e in ends if sleep_bulk.minute_key(s, e) in by_minute),
            None,
        )
        if match is not None:
            line.start, line.end = match[0].astimezone(UTC), match[1].astimezone(UTC)


def import_file(
    db: Session,
    baby: Baby,
    user: User,
    data: bytes,
    *,
    save: bool,
    now: datetime | None = None,
) -> SleepImportOut:
    """Read ``data`` (a CSV or .xlsx file) and check every line against the log.

    ``save`` False: the preview, nothing written. ``save`` True: the new lines are saved in
    one transaction if no line has a problem; otherwise ``sleep_bulk.BulkRowsInvalid`` lists
    every problem and nothing is saved. Raises ``ImportFileError`` for a file that can't be
    used at all.

    When saving, the baby's sleep lock is taken before the log is read, after the file has
    been read (so a slow file doesn't hold up the other parent): the lines are checked and
    saved against a log no one else can change meanwhile (#155). A preview takes no lock.
    """
    now = now or datetime.now(UTC)
    lines = _read_lines(_table(data), ZoneInfo(baby.timezone))
    if save:
        lock_baby_sleeps(db, baby.id)

    problems: dict[int, list[SleepBulkProblem]] = {i: [] for i in range(len(lines))}
    running_match: dict[int, uuid.UUID] = {}
    for i, line in enumerate(lines):
        if line.still_asleep and not line.problems:
            sid = _match_running(db, baby.id, line)
            if sid is not None:
                running_match[i] = sid
        problems[i] += [_file_problem(i, f, k, m) for f, k, m in line.problems]

    # Every line whose two times could be read goes through the bulk checks, also one with a
    # bad tag or a long note, so its overlaps are told now too, not after the tag is fixed.
    # ``kept[j]`` is the file line of bulk row j.
    _prefer_logged_readings(db, baby.id, lines)
    kept: list[int] = []
    rows: list[SleepBulkRow] = []
    for i, line in enumerate(lines):
        if line.start is None or line.end is None or line.still_asleep:
            continue
        kept.append(i)
        rows.append(
            SleepBulkRow(
                start_at=line.start,
                end_at=line.end,
                notes=line.notes,
                fell_asleep_where=line.where,
                fell_asleep_how=line.how,
            )
        )
    match = sleep_bulk.match_rows(db, baby.id, rows, now)
    # Only new sleeps count toward the limit of one batch: every line that isn't a sleep
    # already in the log (also one with a problem, which is new once it is fixed). Checked
    # before the overlaps, so a file of 2,000 new lines is refused at once.
    logged = {kept[j] for j in match.duplicates} | running_match.keys()
    new_count = len(lines) - len(logged)
    if new_count > BULK_MAX_ROWS:
        raise ImportFileError(
            "too_many_new",
            f"At most {BULK_MAX_ROWS} new sleeps per file",
            {"max": BULK_MAX_ROWS, "rows": new_count},
        )
    check = sleep_bulk.check_overlaps(match)
    for p in check.problems:
        i = kept[int(p.loc[2])]
        other = p.ctx["other_row"] if p.ctx else None
        if other is None:
            problems[i].append(_file_problem(i, str(p.loc[3]), p.type, p.msg))
        else:  # an overlap with another line: name that line, as the file numbers it
            o = kept[other]
            msg = OVERLAPS_LINE.format(line=lines[o].line)
            problems[i].append(_file_problem(i, str(p.loc[3]), p.type, msg, o))
    # A line with a problem of its own isn't a duplicate: it is a problem until it is fixed.
    duplicates = {
        kept[j]: sid for j, sid in check.duplicates.items() if not problems[kept[j]]
    } | running_match

    all_problems = [p for i in range(len(lines)) for p in problems[i]]
    added: dict[int, uuid.UUID] = {}
    if save:
        if all_problems:
            raise sleep_bulk.BulkRowsInvalid(all_problems)
        saved = sleep_bulk.save_rows(db, baby, user, rows, check)
        added = {kept[j]: s.id for j, s in saved.items()}

    out_rows = []
    for i, line in enumerate(lines):
        if problems[i]:
            status = "problem"
        elif i in duplicates:
            status = "duplicate"
        else:
            status = "added" if save else "new"
        long = (
            line.start is not None
            and line.end is not None
            # In UTC: two times on the same ZoneInfo subtract as wall clocks, which is an
            # hour off across a clock change (the app measures real minutes too).
            and line.end.astimezone(UTC) - line.start.astimezone(UTC)
            > timedelta(minutes=tuning.BULK_LONG_SLEEP_MIN)
        )
        out_rows.append(
            SleepImportRow(
                line=line.line,
                start_at=line.start.astimezone(UTC) if line.start else None,
                end_at=line.end.astimezone(UTC) if line.end else None,
                start_text=line.start_text,
                end_text=line.end_text,
                notes=line.notes,
                fell_asleep_where=line.where,
                fell_asleep_how=line.how,
                status=status,
                problems=problems[i],
                long=long,
                sleep_id=added.get(i) or duplicates.get(i),
            )
        )
    statuses = [r.status for r in out_rows]
    return SleepImportOut(
        saved=save,
        added=statuses.count("added") + statuses.count("new"),
        skipped=statuses.count("duplicate"),
        problems=statuses.count("problem"),
        rows=out_rows,
    )
