"""Fixed values Yotam may want to change, in one place.

Each value here is a plain constant (no environment variable, no settings model), with a
comment saying what it does, its unit, and what is safe to change. To change one, edit it
in a normal PR (the tests and review run as usual); the change goes live with the next
deploy.

What belongs here: numbers that tune how the app behaves and that someone may reasonably
want to adjust, but that are the same on every server. Secrets and anything that differs
between staging and production stay in ``config.py`` (environment variables).

Some values are also importable under their old names from the module that uses them
(``services/usage.py``, ``sleepstats/rules.py``, ``schemas.py``, ``services/sleep_import.py``),
so code and tests that import them from there keep working (#152). They are defined only here.

The phone app's own values (its timeouts, retry waits, how long a toast stays...) live in
``static/tuning.js``, with the same kind of comments: the app can't import Python (#152).
"""

from datetime import time

# ---------- sign-in ----------

# How many seconds a sign-in token's "issued at" / "not before" time may be in the future
# and still be accepted (#104). Our server's clock may run a little behind Supabase's, so a
# brand-new token can look a few seconds ahead of us. Unit: seconds.
# Safe range: about 10 to 60. Lower risks signing people out when the clocks drift; higher
# accepts tokens stamped further ahead. It never affects expiry: an expired token is
# always refused at once.
TOKEN_CLOCK_LEEWAY_SECONDS = 30

# ---------- database connection (#484) ----------

# How long the app waits to open a connection to Postgres before giving up with
# "connection timeout expired" (psycopg's ``connect_timeout``, used in ``db.make_engine``).
# The limit is per address: psycopg tries each address the host name resolves to in turn,
# each with the full wait. Without it psycopg uses its own default of 130 s per address.
# It covers the start of a deploy too: the container runs ``alembic upgrade head`` before
# the app, so a connect that hangs there now fails sooner, with the error in the log, and
# Render shows the deploy as Failed. It applies only to opening a connection, never to a
# running query. SQLite (local and tests) doesn't use it. psycopg raises anything below 2
# to 2. Unit: seconds.
# Safe range: about 5 to 30. Lower may fail a normal connect while the free database wakes
# up or the network is slow; higher means a longer wait before a hung start shows an error.
DB_CONNECT_TIMEOUT_SECONDS = 10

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

# ---------- notes on a sleep ----------

# The longest note a sleep may have, however it is written: the SLEEP button, the "Add a
# sleep" form, editing a sleep, "Add several" and an uploaded file (a longer note in a file
# is cut to this length, with a warning). Unit: characters. Safe range: 500 to 5,000. Lower
# refuses notes parents already wrote (an edit of such a sleep would fail until the note is
# shortened); higher makes the log, the export and the weekly summary longer. The app has its
# own copies that must change with it: maxlength="2000" in static/index.html and in
# static/app.js (otherwise a parent can type a note the server then refuses with a 422), and
# the "up to 2000 characters" text of the Excel template in services/export.py.
NOTES_MAX = 2000

# ---------- baby details (#455) ----------

# The longest "Anything else we should know?" note about a baby, counted after trimming the
# spaces and line breaks around it. Unit: characters. Safe range: 200 to 2,000. It is also
# the size of the database column (babies.details_note, VARCHAR(500)): a higher value needs
# a migration that widens it. The app's own copy is maxlength in static/app.js
# (BABY_DETAILS_NOTE_MAX; tests/test_baby_details.py keeps the two equal). The chatbot will
# read the note (#456), so a short limit keeps its prompt small.
BABY_DETAILS_NOTE_MAX = 500

# ---------- adding several sleeps at once, and uploading a file of them (#38) ----------

# The most rows one "Add several" request may carry, and the most new sleeps one uploaded
# file may add. Enough for a month of a paper log at 6 sleeps a day (about 180 rows), the
# largest gap the feature is meant to fill; the whole batch is still checked and saved in
# one transaction in well under a second, and the answer stays short enough to read row by
# row. The app's "+ Add row" stops at the same number (BULK_MAX_ROWS in static/app.js;
# tests/test_bulk_screen.py keeps them equal), so change both. Unit: rows (sleeps).
# Safe range: 50 to 500; keep it below IMPORT_MAX_FILE_ROWS. Higher means longer saves.
BULK_MAX_ROWS = 200

# A sleep longer than this is flagged "Is this right?" before it is saved: on the "Add
# several" form, in the preview of an uploaded file, and on the Add / Edit sheet (#236). It
# catches a typo such as 14:30 → 14:15 (meant 15:15), which the form's next-morning rule would
# read as a 23 h 45 min sleep, and a wrong day or year in the sheet's picker (a 34 h or a
# year-long sleep). A warning, not a block: the parent can save it as it is, and the server
# has no maximum. The app's forms use the same number (BULK_LONG_MIN in static/app.js;
# tests/test_import_screen.py keeps them equal).
# Unit: minutes. Safe range: about 14 to 20 hours. Lower flags real long nights; higher
# misses more typos.
BULK_LONG_SLEEP_MIN = 16 * 60

# The most sleeps one uploaded file may have, duplicates included. Only the new ones count
# toward the 200 a file may add (BULK_MAX_ROWS above), so a whole export can be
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

# What an upload's multipart wrapping may add to the file (the field and file names, the
# boundaries; about 200 bytes plus the file name). An upload whose Content-Length is over
# IMPORT_MAX_BYTES plus this is refused "too big" before its body is read (#247); a file a
# little over the limit still passes here and is refused once read. Unit: bytes. Safe range:
# 2,000 to 50,000. Lower risks refusing a file of the limit with a long name early; higher
# only lets a request a little bigger be received before it is refused.
IMPORT_MULTIPART_ALLOWANCE_BYTES = 10_000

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

# ---------- sleep numbers: what counts as night, nap or waking (docs/SLEEP_METRICS.md) ----------

# These are the defaults of ``DayNightRules`` in sleepstats/rules.py (the rules themselves
# live there). They are modelling decisions, each explained with its alternatives in
# docs/SLEEP_METRICS.md §1-§2 (the "Setting" column names the field). Clock times are local
# times in the baby's time zone. After changing any of them, rebuild the stored numbers:
# `uv run baby-sleep recompute-stats` (on staging and production too, after the deploy),
# and update the table in SLEEP_METRICS.md §2.

# Rule 1: the night window, 19:00-07:00 (Yotam, 5 Dec 2026, #10). Any sleep that touches it
# counts entirely as night. NIGHT_END is also the sleep-day cut (SLEEP_METRICS §1): a sleep
# starting before it belongs to the previous evening's night. The app's own copies must
# change with them: NIGHT_START_H / NIGHT_END_H in static/nightmode.js and DAY_START_HOUR in
# static/todaybars.js (no test checks that DAY_START_HOUR matches).
# Safe range: start 18:00-21:00, end 05:00-08:00.
NIGHT_START = time(19, 0)
NIGHT_END = time(7, 0)

# Rule 3: a late catnap (starting between NAP_IF_STARTS_BEFORE and NIGHT_START) is night
# only if it lasts past this time, or if the night's next sleep starts within
# CATNAP_LINK_GAP_MIN minutes of it ending (Yotam, 6 Dec). Otherwise it is the day's last
# nap. Safe range: a time between NIGHT_START and about 20:30; gap 0-60 minutes.
CATNAP_NIGHT_IF_ENDS_AFTER = time(19, 30)
CATNAP_LINK_GAP_MIN = 30

# Rule 4a: a sleep starting between EARLY_NAP_FROM and NIGHT_END is an early-morning nap,
# not "back to sleep", if the baby had been awake at least EARLY_NAP_MIN_AWAKE_MIN minutes,
# counted from the later of the night's last sleep ending and EARLY_NAP_FROM (Yotam, 6 Dec).
# Safe range: 03:00-06:00; 30-120 minutes.
EARLY_NAP_FROM = time(4, 0)
EARLY_NAP_MIN_AWAKE_MIN = 60

# Rule 5: a sleep starting before this time is a nap, even if it runs past NIGHT_START.
# Safe range: 15:00-18:00, before NIGHT_START.
NAP_IF_STARTS_BEFORE = time(17, 0)

# Rule 7: a night whose last sleep ends before this time (next morning) is flagged
# "unusual" (e.g. asleep 19:00-23:00, then awake until morning). Safe range: 02:00-05:00.
UNUSUAL_IF_NIGHT_ENDS_BEFORE = time(4, 0)

# The windows summarised for the chatbot and the dashboard, in sleep days, each ending with
# the last completed night (SLEEP_METRICS §7). Windows up to PER_DAY_MAX_WINDOW days are
# shown day by day; longer ones as medians and means. Safe to change: add or remove
# windows (keep 7 and 30: the week comparison and the trends screen read them, and the
# chatbot's questions name them); PER_DAY_MAX_WINDOW 1-7. The longest window also sets how
# far back the last completed night is looked for (LAST_NIGHT_SEARCH_DAYS in rules.py).
WINDOWS: tuple[int, ...] = (1, 2, 3, 7, 14, 30)
PER_DAY_MAX_WINDOW = 3

# ---------- week comparison: "about the same" or a real change (#34, SLEEP_METRICS §10) ----------

# The defaults of ``StableThresholds`` in sleepstats/rules.py. A change is reported when it
# reaches the threshold ("at least"), so exactly 30 min of night sleep is reported, 29 min
# is "about the same". Defaults from Yotam (5 and 6 Dec 2026) until the analysis in #37
# gives real ones; update the table in SLEEP_METRICS.md §10 with them.

# Night sleep and total sleep: a fixed number of minutes (#97). Safe range: 10-60.
STABLE_NIGHT_TOTAL_MIN = 30
# Daytime (nap) sleep: reported only when the change reaches *both* these minutes and this
# percentage of the earlier period's value (#34). Safe range: 5-45 minutes, 0-30 %.
STABLE_DAYTIME_MIN = 15
STABLE_DAYTIME_PCT = 10
# Bedtime and wake time, minutes. Safe range: 5-45.
STABLE_CLOCK_MIN = 15
# Wakings per night. Safe range: 0.25-2.
STABLE_WAKINGS_PER_NIGHT = 0.5
# A period is compared only when at least this share of its days is complete, so a week
# with 2 logged nights doesn't read as "bedtime 40 min later": 0.5 means 4 of 7 days, 15 of
# 30. A share from 0 to 1. Safe range: 0.3-0.8. Lower compares sparser weeks; higher hides
# the comparison for families who skip a few days.
STABLE_MIN_COMPLETE_SHARE = 0.5

# ---------- free-tier limits for `baby-sleep usage` (#43, services/usage.py) ----------

# The providers' published free-tier numbers, read December 2026. They change from time to
# time: check the linked page when a number looks off and update it here. Changing them
# changes only the usage report, never the app.

# Supabase free plan: 500 MB database per project.
# https://supabase.com/pricing  (also docs/LLM_LEARNING_PLAN.md, "Supabase free tier limits")
# The page doesn't say whether "MB" means 1,000,000 or 1,048,576 bytes. We use the smaller
# (decimal MB, 500,000,000 bytes), so the warning comes early rather than late; the table
# shows MB in the same decimal unit. Unit: bytes.
DATABASE_LIMIT_BYTES = 500 * 1000 * 1000

# Groq free plan, model openai/gpt-oss-120b (the model in render.yaml): 1,000 requests and
# 200,000 tokens per day (and 30 requests / 8,000 tokens per minute, see
# docs/CHATBOT_NOTES.md §4; per-minute limits aren't checked here).
# https://console.groq.com/docs/rate-limits  (limits differ per model)
GROQ_REQUESTS_PER_DAY = 1_000
GROQ_TOKENS_PER_DAY = 200_000

# Gemini API free tier, Flash models: about 250 requests per day; no daily token limit
# (only per minute), hence None. https://ai.google.dev/gemini-api/docs/rate-limits
# (differs per model)
# UNCERTAIN: Google has cut its free daily quotas more than once, and the limit depends on
# the exact model in LLM_FALLBACK_MODEL. Check the rate-limits page above (or the AI Studio
# usage page) for that model and lower this number if it's smaller.
GEMINI_REQUESTS_PER_DAY = 250
GEMINI_TOKENS_PER_DAY: int | None = None

# Not readable by the report without an API token, so only shown in its reminder line:
# Render free plan: 750 free instance hours per month per workspace (production and
# staging share them; a sleeping service uses none). https://render.com/docs/free
RENDER_FREE_HOURS_PER_MONTH = 750
# GitHub Free, private repository: 2,000 Actions minutes per month.
# https://docs.github.com/en/billing/managing-billing-for-github-actions/about-billing-for-github-actions
GITHUB_ACTIONS_MINUTES_PER_MONTH = 2_000
# Supabase free plan: 5 GB egress per month. https://supabase.com/pricing
SUPABASE_EGRESS_GB_PER_MONTH = 5

# Our own choice, not a provider number: a line is marked "near" its limit from this share
# on, leaving time to decide before a tier runs out. A share from 0 to 1. Safe range:
# 0.5-0.95. Lower warns earlier (and more often); higher leaves less time to act.
NEAR_LIMIT_SHARE = 0.8

# ---------- Project dashboards (#376, docs/PROJECT_METRICS.md) ----------

# How many UTC days each daily collector run recomputes, today included (#380). Each run
# replaces these days, so a missed run is filled by the next one as long as it comes
# within this many days. 35 covers the dashboards' 30 days plus a few days of missed runs.
# Unit: days. Safe range: 31-90 (more days = more GitHub requests per run).
METRICS_RECOMPUTE_DAYS = 35

# How many UTC days of agent tokens each run recomputes, today included (#496). Far more than
# the other sources, so that every usage record on the records issue is counted again in each
# run, the oldest (20 Dec 2026) included, even if the table is made again. Costs one GitHub
# request per 100 comments on that issue.
# Unit: days. Safe range: 90-800 (fewer = older days are kept as they are in the table).
AGENT_TOKENS_RECOMPUTE_DAYS = 400

# How many UTC days of Render's metrics each run recomputes, today included (#382).
# Render answers for the last 30 days at most, so the 35 days of the other sources would be
# refused. 7 days fill a week of missed runs and are what was checked against Render in one
# request at RENDER_SAMPLE_SECONDS (#410); more days mean more points per request.
# Unit: days. Safe range: 2-7 (2 = today and yesterday, which is whole only on the next run).
RENDER_RECOMPUTE_DAYS = 7
# The length of one sample of Render's CPU metric, from which running hours are added up
# (#410): each sample of each instance counts as this long. Longer loses more of the time of
# a service that wakes up often: on a day with 27 instances, 60 s missed about 2% of the
# hours and 300 s about 17%. Shorter = more points per request, and Render refuses a request
# with too many (60 s was checked for RENDER_RECOMPUTE_DAYS days, shorter wasn't).
# Unit: seconds. Safe range: 60-300.
RENDER_SAMPLE_SECONDS = 60
