"""Fixed values Yotam may want to change, in one place.

Each value here is a plain constant (no environment variable, no settings model), with a
comment saying what it does, its unit, and what is safe to change. To change one, edit it
in a normal PR (the tests and review run as usual); the change goes live with the next
deploy.

What belongs here: numbers that tune how the app behaves and that someone may reasonably
want to adjust, but that are the same on every server. Secrets and anything that differs
between staging and production stay in ``config.py`` (environment variables).
"""

# ---------- sign-in ----------

# How many seconds a sign-in token's "issued at" / "not before" time may be in the future
# and still be accepted (#104). Our server's clock may run a little behind Supabase's, so a
# brand-new token can look a few seconds ahead of us. Unit: seconds.
# Safe range: about 10 to 60. Lower risks signing people out when the clocks drift; higher
# accepts tokens stamped further ahead. It never affects expiry: an expired token is
# always refused at once.
TOKEN_CLOCK_LEEWAY_SECONDS = 30

# ---------- sleep times ----------

# The earliest year a sleep time may have (#156). The app's pickers never send an older date,
# so an older one is a typo or a hand-made request; refusing it with a clear 422 also keeps
# the sleep-day maths away from year 1, where going back a day overflows Python's dates (a
# 500). The year is read from the time as sent (its own offset), before any conversion.
# Safe to change: any year from about 1900 up to the oldest real sleep anyone may log; then
# also change the year in "when.err.tooEarly" in static/locales/en.json and he.json.
EARLIEST_SLEEP_YEAR = 2000

# ---------- automatic stop for a forgotten sleep (#29) ----------

# The longest a sleep may stay open. Someone taps SLEEP and forgets WAKE UP; the next time
# the status or the log is read, a sleep still open past its limit is ended at
# start + limit and marked "stopped automatically" (end_reason = auto_limit). The limit
# depends on the baby's age band and on whether the sleep is a nap or the night, decided by
# the sleep-day rules of docs/SLEEP_METRICS.md §2 (services/auto_stop.py).
#
# Values chosen by Yotam on PR #157 (round 3, 7 Dec 2026): the reviewer's "err long"
# limits, so a real sleep is never cut short (a stop that comes a bit late only costs a
# late end, which the night clock cap below also bounds).
#
# Each row: from this age in completed months, the nap limit and the night limit, in
# minutes. A baby is in the last row whose age it has reached, so the rows go from youngest
# to oldest and the first starts at 0. Age is counted on the day the sleep started, in the
# baby's time zone (a baby born on 10 Mar is 4 months old from 10 Jul).
# Safe to change: any value, and rows may be added or removed (keep the first at 0), e.g.
# to give 7-11 months a shorter nap again. Too low ends real sleeps early (the parent can
# fix the end in the log); too high leaves a forgotten sleep running longer before the log
# is corrected.
AUTO_STOP_LIMITS: tuple[tuple[int, int, int], ...] = (
    # (from months, nap max min, night max min)
    (0, 3 * 60 + 30, 8 * 60),  # 0-3 months: newborns wake to feed, so 8 h is a long stretch
    (4, 3 * 60, 13 * 60),  # 4 months and older
)

# Limits for a baby with no birth date (the age band is unknown): the longest nap and the
# longest night in the table above, so a real sleep is never cut short. Minutes.
AUTO_STOP_NO_AGE = (3 * 60 + 30, 13 * 60)

# A sleep judged as night (a night, or a resettle in the early morning) is also stopped at
# this local clock time in the baby's time zone, if that comes before start + night limit
# (Yotam on PR #157, 7 Dec 2026): a resettle forgotten at 05:30 stops at 09:00, not at 18:30.
# It is the cap of the morning that ends the sleep's sleep day (SLEEP_METRICS §2): 09:00 on
# the same date for a sleep started before 07:00, 09:00 the next day for one started later.
# "HH:MM". Safe range: about 08:00 to 11:00. Earlier cuts real late mornings (the parent can
# fix the end); later lets a forgotten resettle run on into the day.
AUTO_STOP_NIGHT_CLOCK_CAP = "09:00"

# ---------- adding several sleeps at once, and uploading a file of them (#38) ----------

# A sleep longer than this is flagged "Is this right?" before it is saved, on the "Add
# several" form and in the preview of an uploaded file. It catches a typo such as 14:30 →
# 14:15 (meant 15:15), which the form's next-morning rule would read as a 23 h 45 min sleep.
# A warning, not a block: the parent can save it as it is. The app's form uses the same
# number (BULK_LONG_MIN in static/app.js; tests/test_import_screen.py keeps them equal).
# Unit: minutes. Safe range: about 14 to 20 hours. Lower flags real long nights; higher
# misses more typos.
BULK_LONG_SLEEP_MIN = 16 * 60

# The most sleeps one uploaded file may have, duplicates included. Only the new ones count
# toward the 200 a file may add (BULK_MAX_ROWS in schemas.py), so a whole export can be
# uploaded back, while a file of junk still can't keep the server busy (Yotam's decision on
# #182). About a year of sleeps. Unit: rows (sleeps, the header not counted). Safe range:
# 500 to 3,000; keep IMPORT_MAX_SHEET_ROWS above it. Higher means longer checks and more
# memory per upload.
IMPORT_MAX_FILE_ROWS = 2_000

# The largest file the upload accepts. A full 2,000-row file (IMPORT_MAX_FILE_ROWS) is about
# 300 KB as CSV and 150 KB as Excel; an exported Excel file with many comments is bigger,
# but still under this. Unit: bytes. Safe range: 200 KB to 5 MB.
# Higher only lets bigger junk through before it is refused.
IMPORT_MAX_BYTES = 1_000_000

# The most an uploaded Excel file may unpack to. An .xlsx file is a zip, and a tiny zip can
# unpack to gigabytes (a "zip bomb"), so the sizes inside are checked before the file is
# read. A 2,000-row sheet unpacks to a few MB. Unit: bytes. Safe range: 5 MB to 50 MB.
IMPORT_MAX_UNPACKED_BYTES = 20_000_000

# The most rows read from an uploaded Excel sheet, empty rows included. Reading stops there
# and the file is refused as too big: openpyxl hands over every empty row before a far-away
# cell, so without a cap a 5 KB file with one cell at row 1,000,000 would keep the server
# busy for hours (review of #182). Keep it above IMPORT_MAX_FILE_ROWS, so a sheet a few rows
# over that limit is counted for the "too many sleeps" message. Unit: rows. Safe range: 1,000 to
# 50,000. Higher lets an odd file take longer before it is refused.
IMPORT_MAX_SHEET_ROWS = 5_000

# The most columns read from an uploaded Excel sheet. openpyxl pads every row to the sheet's
# widest column, so one stray cell in the last column (16,384) would make every row 16,384
# cells and a 30 KB file use about 700 MB of memory (review of #182; the free server has
# 512 MB). The export, and so the template, has 13 columns. Columns beyond this are ignored.
# Unit: columns. Safe range: 20 to 200.
IMPORT_MAX_COLUMNS = 50

# ---------- questions about the log: "Was this right?" and "Did you forget?" (#30) ----------

# "She's still asleep" after an automatic stop reopens the sleep, and the automatic stop then
# counts again from the moment of that answer: the sleep is stopped this long after it,
# unless WAKE UP comes first, and the parent is asked again. (The usual limit has already
# run out by then, so without this the next read would stop it again at once.) Minutes.
# Safe range: about 30 to 240. Shorter asks again sooner; longer leaves a sleep forgotten a
# second time running longer.
STILL_ASLEEP_EXTRA_MIN = 2 * 60

# "Still asleep" is offered (and accepted) only this long after the automatic stop (review of
# PR #179). Answered later, the baby has surely woken up in between, and reopening would make
# one sleep of hours or days from its original start; the parent sets the wake-up time
# instead. Minutes. Safe range: about 30 to 240. Longer allows longer mistaken sleeps.
STILL_ASLEEP_WINDOW_MIN = 2 * 60

# The late WAKE UP popup's "At the automatic stop time" (#157) sends at_limit (#189) with the
# sleep's automatic stop time; the server saves it as an automatic stop (auto_limit), so it
# gets "Was this right?" too (Yotam on PR #179), if the time sent is still this close to the
# limit. The app sends that time to the millisecond and a sleep saved before #192 may hold
# microseconds, hence not an exact match. Seconds. Keep it small (1-5): the limit only moves
# if the start was edited while the popup was open, and then the time sent is a plain one.
AT_AUTO_STOP_TOLERANCE_S = 1

# "Was this right?" is asked about automatic stops of the last this many days only (counted
# from the stop). An older one is no longer worth a question; it stays "stopped
# automatically" in the log, where it can still be edited. Days. Safe range: 1 to 30.
REVIEW_AUTO_STOP_LOOKBACK_DAYS = 7

# "Gili has been awake 6 h, longer than usual. Did you forget to log a sleep?" is asked when
# the baby has been awake (since the last logged sleep ended, with no sleep running) longer
# than this, for the baby's age band. Rows as in AUTO_STOP_LIMITS: from this age in
# completed months, the most minutes awake before asking. About twice the longest usual
# wake window for the age, so a long but real wake window doesn't trigger it.
# Safe to change: any value; rows may be added or removed (keep the first at 0). Lower asks
# more often (also on real long wake windows); higher misses more forgotten sleeps.
FORGOT_SLEEP_AWAKE_LIMITS: tuple[tuple[int, int], ...] = (
    # (from months, awake max min)
    (0, 3 * 60),  # 0-3 months: usual wake windows up to about 1.5 h
    (4, 4 * 60 + 30),  # 4-6 months: up to about 2.5 h
    (7, 5 * 60 + 30),  # 7-11 months: up to about 3.5 h
    (12, 6 * 60 + 30),  # 12-17 months: up to about 4.5 h
    (18, 7 * 60 + 30),  # 18 months and older: up to about 6 h
)

# The same for a baby with no birth date: the longest in the table, so a real long wake
# window is never taken for a forgotten sleep. Minutes.
FORGOT_SLEEP_NO_AGE = 7 * 60 + 30

# Time awake longer than this is not asked about: it means nobody logged for a while, not
# a forgotten SLEEP tap. Minutes. Safe range: about 12 to 48 hours.
FORGOT_SLEEP_MAX_GAP_MIN = 24 * 60

# "No night sleep logged for last night. Add it now?" is asked in the morning only: from the
# end of the night window (07:00, the sleep-day cut of docs/SLEEP_METRICS.md §1) until this
# local clock time. Later in the day the question would come too late to remember the
# night. "HH:MM". Safe range: about 09:00 to 14:00.
MISSING_NIGHT_ASK_UNTIL = "12:00"

# "No night sleep logged for last night" is asked only if a night sleep is logged for at least
# one of this many sleep days before last night (review of PR #179). So a family that logs
# naps only, or stopped logging, isn't asked every morning, and neither is a new log. Days.
# Safe range: 1 to 7. Lower stops asking sooner after nights go unlogged; higher keeps asking
# longer.
MISSING_NIGHT_RECENT_NIGHTS_DAYS = 3

# ---------- invitation emails through Supabase (#172) ----------

# How long the server waits for Supabase when it emails an invitation. The inviter waits
# for this answer (the app must know whether the email went), so it must stay short.
# Connect: how long to wait for the connection to open; when Supabase can't be reached,
# this is the whole wait. Total: the limit for each later step (sending, reading the answer).
# Unit: seconds. Safe range: connect 2 to 10, total 10 to 30. Too low reports "couldn't be
# sent" for emails that would have gone; too high keeps the inviter on a busy button.
SUPABASE_INVITE_CONNECT_TIMEOUT_SECONDS = 5
SUPABASE_INVITE_TIMEOUT_SECONDS = 20

# ---------- trends screen (#33) ----------

# Show the "typical range for the baby's age" bands on the trends screen in production (the
# staging app always shows them). The values come from planning/data/age_bands.json, owned by
# the chatbot track, and are shown as the file has them, although every band is still marked
# needs_review: Yotam decided on 10 Dec (#210) to show them now; the values are validated in
# #215. So a chatbot PR that changes the file's values changes what parents see
# (DEVELOPMENT.md §2). This is the off switch: set it to False to hide the bands in production.
# Safe values: True or False.
TYPICAL_RANGES_IN_PRODUCTION = True

# ---------- weekly summary (#23) ----------

# The most comments the weekly summary shows: the newest ones of the week, with "…and n more
# in the log" for the rest, so the page, its print-out and the email stay a reasonable size
# (50 short comments still print on a few A4 pages). Unit: comments. Safe range: 20 to 100.
WEEKLY_COMMENTS_MAX = 50
