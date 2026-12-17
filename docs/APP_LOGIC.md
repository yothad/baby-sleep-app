# How the app works (APP_LOGIC)

The rules the app follows **as built**: what it does, with the exact numbers, and where each rule lives in the code. Planned work isn't here: it's in the [roadmap](product/ROADMAP.md) and the [PRDs](prd/README.md), and enters this file when its PR merges.

**Keeping it true** (DEVELOPMENT.md §6, definition of done): every PR that changes behaviour updates this file in the same PR; the reviewer doesn't approve one that doesn't. Chatbot logic (§12) is updated by Yotam's chatbot PRs; agents only read it. Detailed definitions stay in their own docs (sleep numbers in [SLEEP_METRICS.md](SLEEP_METRICS.md), the chatbot in [CHATBOT_V1.md](CHATBOT_V1.md), setup in [SETUP.md](SETUP.md)); this file summarises and links.

## 0. Production and staging

| | Branch | App | Version |
|---|---|---|---|
| **Production** (families) | `main` | the live app | **v0.3.0** (15 Dec 2026) |
| **Staging** (Yotam) | `dev` | the staging app | v0.3.0 + 8 PRs |

- **This file on `main` describes production; on `dev`, staging.** Open it on the branch you care about.
- On `dev`, a rule that isn't released yet is marked **🟡 dev only (#PR)**, with the production behaviour next to it ("On production until the next release: …"). The release agent's version-bump PR removes these marks and updates the table above, so the copy on `main` never has them.
- **Each PR that changes behaviour** raises N in the table by one, in the same PR (N counts behaviour-changing PRs since the release), and replaces the line below if it still says they're the same. Two open PRs will clash on this line; the clash is fixed when a branch is updated right before it's marked ready.
- `dev` is ahead of production: the rules marked **🟡 dev only** below are on staging only.

## Contents

0. Production and staging · 1. Accounts and sign-in · 2. Babies, families and access · 3. Invitations · 4. Logging sleep · 5. Automatic stop and questions · 6. Offline use · 7. The sleep day and sleep numbers · 8. Dashboards · 9. Comments and unread badges · 10. Weekly summary · 11. Import and export · 12. Chatbot · 13. Languages and layout · 14. Limits, validation and privacy · 15. Operations

## 1. Accounts and sign-in

- **Sign-in is Supabase Auth** (email and password). The server checks the Supabase token on every API call: signature (public keys, cached 1 h), audience, issuer, expiry, an email and a user id. A token up to **30 s** ahead of the server clock is accepted (`tuning.TOKEN_CLOCK_LEEWAY_SECONDS`); expiry has no leeway. Bad token → **401**; Supabase's keys unreachable → **503** "Auth temporarily down".
- **The app's user row** is found on the first API call: by Supabase id; else by email (any letter case), which is how accounts made by the CLI or before Supabase are claimed; else created. The name is the one typed at sign-up, else the part of the email before "@". Two first calls at once make one row. A row already linked to a Supabase id is never linked to a different one: a new Supabase account with that row's email gets **409** "This email belongs to another account here" (with the fixed code `email_linked_elsewhere`; the app shows these words in the chosen language under the log-in form, or under the sign-up form when an invite link opened the app) and a warning with the user id is logged (🟡 dev only (#289); on production until the next release: the row is moved to the new Supabase account, with its babies). Someone whose Supabase login was deleted gets their row back only after a person clears its `auth_id`. An email changed in Supabase is copied to the row on the next call; if another row already has that email (any letter case), the old email is kept and a warning with the two user ids is logged on every call until a person resolves it, so the person still signs in (with the new email); `/api/me` then has `email_not_updated` (the new email), and the app shows the person an "Email not updated" sheet once per session: their email couldn't be changed to the new one here because another account already uses it; they sign in with the new email, but their family and consultant still see the old one (in the family list; the "already a member" check of an invitation also compares the old one); contact us to fix it (the app has no contact address yet) (🟡 dev only (#289); on production until the next release: the same letter case fails with a 500 on every call, a different letter case is saved).
- **Account type** (`parent` / `consultant`) is chosen at sign-up and decides only the home screen and the role a new baby's creator gets. Permissions come from each baby's membership (§2). Accepting a consultant invitation turns a parent account into a consultant account.
- **Home screen:** a waiting invitation first; a consultant → "My families"; a parent with no baby → "Add your baby"; otherwise the last-used baby.
- **Sign-up:** Supabase's email confirmation is on. An email that's already registered shows "already registered". "Forgot password?" uses Supabase's reset email.
- **Profile** (`GET/PATCH /api/me`): name (1–100 characters), account type, and every linked baby with role and access (an ended consultant still sees the family, marked "ended"). The Account screen changes the name and the password (directly with Supabase).
- **Staying signed in:** the session is kept on the phone and refreshed by itself until Log out. A temporary failure (no network, Supabase 5xx or 429) keeps the session; only a rejected refresh token or a deactivated account signs out, with "Please log in again". The app waits at most **10 s** for the token at startup.
- **Deactivated users** (`users.is_active = false`) get 401; nothing in the app sets it.
- **Production refuses to start** unless the database is Postgres and `SUPABASE_URL`, the publishable key and `APP_BASE_URL` are set (both URLs `https://`).
- **Demo account (staging only):** "Demo Parent" and "Demo Consultant" (no end date) with "Demo Baby", about 8 months old, marked `is_demo`. `demo-setup` creates them; `demo-refresh` runs daily at **05:23 UTC** (and on "Run workflow"): it adds fake days up to last night, keeps a **90-day** window, removes sleeps added by hand during demos and recomputes the stats. It refuses any baby not marked demo.
- **Test data:** `create-user` (pre-registers an email), `seed-test-user` (a login plus "Test Baby" with 30 fake days), `qa-seed` (two synthetic families; refuses production and remote databases).

**Code:** `security.py`, `deps.py`, `routers/me.py`, `config.py`, `services/demo.py`, `services/qa_seed.py`, `devtools.py`, `static/app.js` (sign-in screens, `route`, `openAccount`) · **Tests:** `test_auth_and_access.py`, `test_access_edges.py`, `test_session_refresh_js.py`, `test_demo.py`, `test_qa_seed.py`, `test_cli.py` · **More:** [SIGNUP_PLAN.md](SIGNUP_PLAN.md), [SETUP.md](SETUP.md) (accounts, demo)

## 2. Babies, families and access

- **Membership:** a person sees a baby only through a membership (`baby_members`) with the role `parent` or `consultant`, once per baby.
- **Read access** (`read_access`): parents always; a consultant until `access_until` (allowed while now is before it; no date = no end). **Write access** (`write_access`): parents only; a consultant gets **403** "Parents only".
- **Every change to the sleep log needs write access** (start, stop, add, add several, edit, delete, reopen, discard), and so do the "Was this right?" and gap answers and the chatbot.
- **Outsiders, and consultants whose access ended, get 404 "Baby not found"**, never 403, so they can't learn that a baby exists. An id that belongs to another baby gives 404 too.
- **Consultants never change the log.** They read, write comments and delete their own, invite parents, change their own end date and leave.
- **Seats per baby:** **2 parents** and **1 active consultant** (`config.max_parents_per_baby`, `max_consultants_per_baby`). Pending invitations take a seat; ended consultants don't.
- **Adding a baby:** name 1–100 characters, birth date optional and not in the future, the phone's timezone. A parent account becomes its parent. A parent with a baby adds another from More's "Add a baby", whose screen then has "‹ Back" to More; after saving, the new baby is the current one (🟡 dev only (#331); on production until the next release: the add-baby screen is shown only to a parent with no baby). A consultant account becomes its consultant and must give a future end date (422 otherwise). No limit on the number of babies.
- **Consultant "Add family":** baby name, birth date, end date (default **8 weeks**, earliest tomorrow, end of that day) and up to 2 parent emails; the family is created, then the invitations are sent. Until a parent joins, nobody can log sleeps.
- **"My families"** lists each linked baby as "Your baby", "Access until …", "Access ended …" or "No end date"; an ended family opens the Family screen to extend.
- **Changing a consultant's end date:** a future date, or "End access now" (parents only: sets it to now). Parents, or the consultant themself, may change it; an ended consultant may extend their own access if the seat is free.
- **Removing members:** anyone may leave; a parent may remove the consultant; parents can't remove each other (**403**); the only parent can't leave (**409**). Removing deletes the membership only; the data stays. There's no "delete family" or account deletion yet.
- **Invite card:** parents see a dismissable "Invite your partner / consultant" card while a seat is free (dismissal remembered per baby on that phone).

**Code:** `deps.py`, `models.py` (`BabyMember.has_access`), `routers/babies.py`, `services/family.py`, `config.py`, `static/app.js` (`openAddBaby`, `openClients`, `openAddFamily`, `openFamily`, `renderFamily`) · **Tests:** `test_family.py`, `test_auth_and_access.py`, `test_access_edges.py`, `test_consultant_never_writes.py`, `test_invite_races.py` · **More:** [SIGNUP_PLAN.md](SIGNUP_PLAN.md)

## 3. Invitations

- **Who invites whom:** parents invite parents or consultants; consultants invite parents only (**403** otherwise); an ended consultant can't invite.
- **Creating one:** a valid email (not your own; not someone already in the family with access, **409**). A consultant invitation needs a future end date; a parent invitation has none. A new invitation to the same address replaces the pending one. A full seat, counting pending invitations, gives **409**.
- **Limit:** **10 invitations per person per hour** (`config.invites_per_hour`); then **429** "Too many invitations. Try again in N min." Kept in server memory: it resets on restart.
- **Expiry:** **14 days** (`config.invitation_days`, setting `INVITATION_DAYS`, 1–90).
- **The link** `{APP_BASE_URL}/?invite=<token>` carries a random 43-character token. Only its SHA-256 hash is stored; the token is returned once, to the inviter.
- **The email goes through Supabase only** ([decision 0010](decisions/0010-invitations-through-supabase.md)): a new address gets "Invite user", an existing one gets a sign-in link to the same invitation; both answer "sent", so the inviter can't tell whether the address has an account. Timeouts 5 s to connect, 20 s in all (`tuning.SUPABASE_INVITE_*`). If the email can't go (Supabase down, its hourly limit, not set up), the invitation still exists and the inviter sees "The email couldn't be sent" with **Copy invite link**.
- **Opening the link:** the app keeps the token and removes it from the address bar. `GET /api/invitations/{token}` is public (the token is the secret): baby name, inviter, role, invited email, end date and status (pending / accepted / expired / revoked); an unknown token → 404.
- **Signing up from an invitation:** the sign-up form is filled with the email and account type. From Supabase's invite email the person is already signed in and first chooses a password and name.
- **Accepting:** needs sign-in. Whoever is signed in accepts, even with another email (the app warns). Single use; not pending → **410**; seat taken meanwhile → **409**. An ended consultant who accepts gets access back, and comments written while away show as unread.
- **Cancelling:** parents, or the inviter. The app shows Cancel to parents only. Pending invitations are listed to everyone with read access.
- **Tokens never reach logs or Sentry:** masked in the access log, Supabase-call log lines and Sentry breadcrumbs dropped, Sentry events scrubbed. Invited emails are logged masked (`d***@example.com`).

**Code:** `routers/invitations.py`, `routers/babies.py`, `services/family.py`, `services/invite_delivery.py`, `services/invite_redaction.py`, `services/rate_limit.py`, `main.py`, `static/app.js` (`showInvite`, `onAcceptInvite`, `onInvite`) · **Tests:** `test_family.py`, `test_invite_races.py`, `test_invite_delivery.py`, `test_invite_email_js.py`, `test_invite_token_logs.py`, `test_sentry_invite_token.py` · **More:** [SETUP.md](SETUP.md) "Invitation emails through Supabase"

## 4. Logging sleep

- **SLEEP / WAKE UP** (`POST …/sleep/start`, `…/stop`, parents only) take the phone's tap time (`at`); without one, the server's clock is used (whole milliseconds). A started sleep is `source = button`; a WAKE UP ends it with `end_reason = button`.
- **One open sleep per baby**, enforced by the database. SLEEP while sleeping → **409** "Baby is already sleeping" (also for the second of two parents tapping at once); WAKE UP with nothing open → **409** "Baby is not sleeping".
- **No future times, no tolerance:** a time later than the server's clock → **409** (`start_in_future` / `end_in_future`). If the big button gets this (the phone's clock runs fast), it resends once without a time. A wake-up at or before the start → **409** `end_before_start`.
- **No overlaps:** sleeps of one baby may touch (one ends as the next starts) but not overlap; an open sleep runs "forever", so nothing can be added after its start → **409** `overlaps_existing`. Checked on start, manual add and time edits, and on "Add several" and the file upload (§11). 🟡 dev only (#300): **this also holds for saves at the same moment** (both parents, or a request resent by a proxy): every save that checks for an overlap (SLEEP, manual add, a time edit, "Add several", a file upload that saves, "Add it" on a question) first locks the baby's row (`sleep.lock_baby_sleeps`, `SELECT … FOR NO KEY UPDATE` on Postgres), so these saves of one baby run one after the other and the second one sees the first one's sleep (409, or `duplicate` for "Add several" and the upload). Other babies never wait. On the local SQLite database the lock does nothing (SQLite writes one at a time anyway). On production until the next release: two saves within milliseconds of each other could both pass the check and save overlapping copies, counted twice in the numbers (an "Add it" twice was already refused, #179).
- **The tap is never lost** (#16): a try gives up after **15 s**; one retry after **3 s** with the same time (not for a tap older than **60 s**); then a last check after 2 s. A 409 on a retry is matched against the 2 newest sleeps (same start or end time = already saved), so there are no duplicates. A tap that still can't go waits in the offline queue (§6).
- **"Earlier…" sheet:** Now, 5, 10, 15 or 30 min ago, or any earlier minute. A start may touch the last wake-up but not precede it; the same minute as the last wake-up snaps to it exactly.
- **Adding by hand** (`POST …/sleep`): start and end required (prefilled one hour ending now, or the question's suggested times). Saved as `source = manual`, `end_reason = manual`. End before start or in the future → **422** here (not 409); overlap → 409.
- **Every sleep time** needs a timezone offset, must be in the year **2000** or later (`tuning.EARLIEST_SLEEP_YEAR`) and convertible to UTC (422 otherwise).
- **Editing** (`PATCH`): only the fields sent change, and only the times sent are checked against the future. Typing a new end makes `end_reason = manual`. Editing a sleep that ended meanwhile, without sending an end → **409** "This sleep has already ended". Unchanged fields are sent with their exact stored seconds, so a note edit can't move a time across a daylight-saving hour.
- **Delete** asks first and warns when the sleep has a note or comments (they're deleted with it; no undo).
- **Undo after a mistaken double tap** (`…/discard`): only after a WAKE UP that ended a sleep under **1 minute** old (`MISTAP_MAX`), the newest sleep, with no note or comments. The Undo toast stays **8 s** (`UNDO_MS`; plain toasts 3.2 s) and disappears when the app goes to the background.
- **Reopen ("Still asleep: reopen")** clears the end; only the newest sleep, nothing else running, not past its automatic stop time (409 otherwise). The log shows the button on that one row, to parents only.
- **Where and how the baby fell asleep** (#21): where = crib / contact / stroller / car / other; how = on their own / breast / bottle / rocked / other. Optional on any sleep; they change no numbers. After a WAKE UP a card offers the chips (each tap saves); "Same as last time" repeats this phone's last choice for the baby.
- **Notes:** up to 2,000 characters.
- **Timezones:** each baby has one (default `Asia/Jerusalem`, set when the baby is added; no screen changes it later). Every picker, the log and the messages use the baby's clock (#12). A time that happens twice on a DST night means the first; a time that doesn't exist moves forward.
- **Today's screen** (🟡 dev only (#335); on production until the next release: "Asleep since 19:42" / "Awake since …" with a clock that counts seconds ("1:12:05"), a round red SLEEP / blue WAKE UP button with "☾" / "☀", "Fell asleep earlier…" / "Woke up earlier…" and "＋ Add" under it, and the "Last night" card below): slice 4 of [PRD 0002](prd/0002-306-quiet-night-redesign.md), drawings `Home`, `Asleep`, `Empty`. From the top: **"Awake" or "Asleep"**; how long, in hours and minutes rounded down ("5h 46m", "12m"; 12 min 59 s is "12m"), updated every minute, always on one line (smaller in Hebrew, whose units are longer); **"since 19:42"** on the baby's clock. An empty log says "No sleep logged yet"; a status that didn't load says "Couldn't load right now" and the button "Try again" (#96, as before). Then **two bars, Today and Yesterday** (below); then **the big button**, full width, 112 px tall: filled violet **"Start sleep"** with a moon while awake, outlined **"Wake up"** with a sun while asleep, on a slightly darker page (thin line icons drawn in the button's colour). Under it two links: awake, **"Fell asleep earlier"** (the "Earlier" sheet) and **"Add a past sleep"** (the add sheet); asleep, **"Woke up earlier"** and **"Fix start time"** (the start-time sheet of the running sleep). The invite card, "n new comments", taps not saved and the where/how chips stay under the button. With no card shown, Today fits a 360 × 640 phone without scrolling.
- **Today's bars** (🟡 dev only (#335); on production until the next release: no bars): each bar is one **sleep day, 07:00 to 07:00** on the baby's clock (§7), as long as that day really is (23 or 25 hours when the clocks change), with the hours 07, 13, 19, 01, 07 above; time runs left to right in Hebrew too, as on the Trends charts. Sleeps from `GET …/sleep?since=<07:00 at the start of yesterday's sleep day>` are drawn where their clock times fall, cut at the bar's ends (a night that ends at 07:40 shows 07:00–07:40 at the start of Today's bar); naps violet, nights grey, by the server's own night/nap label. A sleep that is still running grows to now, and a mark shows now on Today's bar; both move every minute. When the sleep day turns at 07:00 with the screen open, the bars and yesterday's line load again, so the new yesterday's numbers are fresh. An empty Today says "no naps". **Yesterday's line** under the bars: "3 naps 3h 03m · night 11h 10m · 1 waking", taken as it is from yesterday's row of `GET …/stats?days=7` (the app never adds up the log's durations for it, #92). That row is there once yesterday's night is over (the window ends with the last completed night, §8); until then, and when yesterday had no night logged, the line is left out, or says "no naps" when yesterday's bar is empty too. Parents and consultants see the same bars (`static/todaybars.js`).
- **The log screen** (`GET …/sleep`, newest first): 30 days at a time (`LOG_PAGE_DAYS`); "Show older" adds the 30 days before the next older sleep; a sleep day is never shown half-loaded. Grouped by **sleep day** (§7), with nap and night totals per day; labels such as "part of {day}'s night", "stopped automatically", "added manually". Each row has `whole_minutes`: the sleep rounded to whole minutes by the sleepstats rule (per sleep, half to even, like the dashboard and the Excel "Daily totals"), null while the sleep is open; a consultant shown an automatic stop gets the minutes up to that stop. Adding a sleep day's rows gives exactly its `/stats` `daily` nap and night totals (🟡 dev only (#333), API only: the log's day header still adds the exact minutes and rounds once, so it can be 1–2 min off until #313 switches it to this field; on production until the next release: the rows have no `whole_minutes`).

**Code:** `routers/sleep.py`, `services/sleep.py`, `schemas.py`, `clock.py`, `timezones.py`, `static/app.js`, `static/tapqueue.js` · **Tests:** `test_sleep.py`, `test_sleep_races.py`, `test_sleep_concurrent_saves.py`, `test_sleep_refusal_codes.py`, `test_tap_time_retry.py`, `test_server_clock.py`, `test_undo_reopen.py`, `test_log_can_reopen.py`, `test_log_show_older.py`, `test_log_whole_minutes.py`, `test_manual_sheet.py`, `test_sleep_tags.py`, `test_baby_timezone_inputs.py`, `e2e/test_sleep_log.py`, `e2e/test_earlier_sheet.py` · **More:** [SLEEP_METRICS.md](SLEEP_METRICS.md) §1–2

## 5. Automatic stop and the questions the app asks

**Automatic stop of a forgotten sleep (#29).** There's no background job: an open sleep past its limit is ended at *start + limit* when a **parent** reads the status, the log, the export or the questions, or adds a sleep (start, by hand, several, file). It gets `end_reason = auto_limit`. A consultant's read never saves it (see below).

| Age (completed months at the start) | Nap limit | Night limit |
|---|---|---|
| 0–3 | 3 h 30 | 8 h |
| 4 and older | 3 h | 13 h |
| no birth date | 3 h 30 | 13 h |

- Nap or night is decided by the sleep-day rules (§7). **A night also stops at 09:00 local at the latest** (`AUTO_STOP_NIGHT_CLOCK_CAP`) on the morning that ends its sleep day. Values in `tuning.AUTO_STOP_LIMITS`.
- Two parents reading at once can't both stop it, and an edit made meanwhile isn't lost.
- **A WAKE UP after the limit** asks: "End it now, or at the automatic stop time?" ("at the limit" is saved as `auto_limit` if within 1 s of it). If the sleep was already stopped, the app asks "When did {baby} wake up?" instead, and the typed end makes it `manual`.
- **How a sleep ended** (`end_reason`): `button` (WAKE UP), `manual` (added or end typed), `auto_limit` (stopped by the app), empty while open.
- **Consultants:** past the limit, the status, log, totals and exports show the sleep ended at its automatic stop, marked "stopped automatically", but nothing is saved; their stats card says that sleep isn't counted yet. Consultants get no questions.

**The questions** (`GET …/sleep/prompt`, parents only): at most one at a time, in this order; asked when the main screen opens or the app returns to the front, never over another sheet; once per app run ("Not now" closes it). The first parent to answer answers for both; a late answer → **409**, "Already answered on another phone".

1. **"Was this right?"** about the oldest unanswered automatic stop of the last **7 days**: "That's right"; a wake-up time (the end becomes `manual`); or **"Still asleep"** (within **2 h** of the stop, only if a reopen is allowed), which reopens it and lets it run at least **2 h** more (`STILL_ASLEEP_*`).
2. **"No night sleep logged for last night"**, 07:00–**12:00** local, when last night has no night sleep (or it starts at 04:00 or later), only if a night was logged in the 3 sleep days before. "Add it" is prefilled with the free time inside 19:00–07:00.
3. **"Did you forget to log a sleep?"** when nothing is running and the baby has been awake longer than its age limit (at most 24 h):

| Age (months) | 0–3 | 4–6 | 7–11 | 12–17 | 18+ or no birth date |
|---|---|---|---|---|---|
| Awake longer than | 3 h | 4 h 30 | 5 h 30 | 6 h 30 | 7 h 30 |

"Add it" saves like a manual add (same checks) and records the answer in the same step; "No" just records it. Answers are kept in `prompt_dismissals`, one per baby, question and gap, so two parents can't add the same sleep twice.

**Code:** `services/auto_stop.py`, `services/prompts.py`, `routers/prompts.py`, `routers/sleep.py`, `tuning.py`, `static/app.js` (`askOverdue`, `checkPrompt`, `openReview`, `openGapPrompt`) · **Tests:** `test_auto_stop.py`, `test_prompts.py`, `test_log_prompts.py`, `e2e/test_late_wake_up.py`, `e2e/test_review_prompt.py` · **More:** [SLEEP_METRICS.md](SLEEP_METRICS.md) §2

## 6. Offline use

- **The app itself is saved on the phone** by the service worker (cache `sleep-log-v69`): the page, styles, scripts, translations, icons and the sign-in library. Every change under `static/` bumps the version; the old cache is deleted when the new one takes over.
- **Sleep data is never cached:** anything under `/api/` always goes to the server. Offline, the app opens but can't show the log or stats.
- **Slow server** (Render's free plan waking up): opening the app waits up to **3 s** for the server, then uses the saved copy (`SHELL_WAIT_MS`). Good answers refresh the saved copy; error answers never replace it.
- **The chart library** (about 1 MB) is saved the first time Trends opens, in its own cache, and kept across app updates.
- **Offline taps (#26):** only SLEEP and WAKE UP on the big button are queued (never edits, adds, deletes or comments). A tap is queued when the phone is offline, when other taps are waiting, or when sending and its retry failed (§4). The queue lives on the phone (`localStorage`), per person, with no expiry.
- **Syncing:** when the phone is back online, when the app returns to the front, when the main screen opens, and on a timer from **5 s** doubling to **60 s**. Taps go oldest first, each with its own time; a temporary failure (no answer, 5xx, 401, 429) stops and keeps the order. A tap already saved (same time on one of the 2 newest sleeps) isn't sent twice.
- **Refused taps** (no access, another sleep open, a future time, any other refusal) are dropped and listed on the phone: "1 tap not saved: see the log", at most **5** per person and baby, until dismissed.
- **Today's bars hide** (🟡 dev only (#335); on production until the next release: there are no bars) when the status or the bars' requests fail, and when a tap is kept on the phone (they would miss it); they come back with the next status that loads. The big button keeps working: it queues the tap as above.
- **What the parent sees:** the button follows the last waiting tap; "N changes waiting to sync"; "No connection. Saved on this phone…"; "All changes synced".
- **Another person on the same phone** never sends or sees someone else's taps. Signing out keeps the queue.
- **Opening without a connection** shows "Can't reach the server – Your data is safe…", retrying after 3, 6, 12, 24 and 30 s, and on "Try again".
- **Slow first load:** after **2.5 s** "Waking up the server…"; after **60 s** "This is taking longer than usual…" with Try again.
- **Installing:** a hint bar explains how to install (Chrome, Samsung Internet, iPhone Safari) until it's dismissed or the app is installed. On staging the name gets "(staging)" and the icons an orange band.

**Code:** `static/sw.js`, `static/tapqueue.js`, `static/app.js`, `static/manifest.webmanifest`, `main.py` · **Tests:** `test_offline_queue.py`, `test_offline_boot.py`, `test_loading_notice.py`, `test_session_refresh_js.py`, `test_staging_icons.py`, `tests/js/tap_queue.test.cjs`, `tests/js/sw_slow_server.test.cjs`, `e2e/test_offline_queue.py`

## 7. The sleep day and sleep numbers

Full definitions: [SLEEP_METRICS.md](SLEEP_METRICS.md). The key rules (`sleepstats/rules.py`):

- **A sleep day** = the naps of day D plus the night that starts on the evening of D. A moment **before 07:00** belongs to the previous sleep day. Clock times use the baby's timezone; durations are real minutes (a DST night can last 11 or 13 hours). Never group by calendar date.
- **The night window is 19:00–07:00.** `sleepstats.daily.label_sleeps` is the one place that decides night or nap; the log, exports, stats, chat and demo all use it:
  - a sleep that **starts** inside the window is night, all of it;
  - a sleep starting **07:00–17:00** is a nap, even if it runs past 19:00;
  - a sleep starting **17:00–19:00** is night only if it ends after **19:30**, or the next sleep is night and starts within **30 min**; otherwise it's the last nap;
  - a sleep starting **04:00–07:00** after at least **60 min** awake is an early-morning nap;
  - any gap between night sleeps is a waking; a day with no night sleep has no night.
- **"Unusual" night:** the night's last sleep ended before 04:00. Flagged, still counted.
- **`sleep_daily_stats`**, one row per baby per sleep day: bedtime, wake time, night sleep, awake time, wakings, longest stretch, naps (count, total, lengths), first nap and last nap, wake windows. **A complete day** has this night and the previous night; only complete days enter averages.
- **Recomputed in the same transaction** on every write that changes times: stop, manual add, edit, delete, reopen, automatic stop, add several, file import (the days around the change). Starting a sleep doesn't recompute. Open sleeps are never in the table. A full rebuild: `uv run baby-sleep recompute-stats`.
- **Windows** of 1, 2, 3, 7, 14 and 30 days end at the **last completed night** (searched up to 33 days back). Clock times use medians on a circle (23:50 and 00:10 average to 00:00); durations use means.
- **"Stable" thresholds** for week comparisons: night and total sleep **30 min**; naps **15 min and 10%**; bedtime and wake time **15 min**; wakings **0.5**; at least half the days complete (4 of 7).

**Code:** `sleepstats/` (`rules.py`, `daily.py`, `windows.py`, `store.py`, `compare.py`), `services/sleep.py`, `cli.py` · **Tests:** `test_sleepstats.py`, `test_stats_writes.py`, `test_sleep_day_log.py`, `test_week_compare.py`

## 8. Dashboards

- **Where a consultant lands** (🟡 dev only (#328); on production until the next release: a consultant opening a family lands on the log, with "‹ Families" in its top bar): on **Today**, read-only: the state and the timer from `GET …/sleep/status` (🟡 dev only (#335): with "since", the two bars and yesterday's line, §4), with no big button, no "…earlier" link, no Add, no invite card, no where/how chips and no question, and nothing sent to the server but reads. "‹ Families" in the top bar of Today, Log and Trends goes back to "My families". A consultant's tabs are Today, Log, Trends and More (no Ask, §12). **A consultant's More** (🟡 dev only (#331); on production until the next release: More opens the Account sheet): "My families" (back to the list) in place of the babies and "Add a baby", with Family and consultant, Notes, Weekly summary, both downloads (§11) and Account. A consultant whose access ended never reaches it (their family opens the Family sheet to extend, as before).
- **The "Last night" card:** first on **Trends**, for parents and consultants, refreshed every **60 s** while Trends is shown (🟡 dev only (#335); on production until the next release: parents see it on the main screen, refreshed every 60 s, and consultants at the top of the log). The log has no card. It reads `GET …/stats?days=7` (7, 14 or 30 only), the week comparison and the hints. It shows bedtime, wake time, night sleep, wakings and longest stretch for the last completed night ("Last night", or "Night of …" if older). If the stats fail, the card hides; if only the comparison or hints fail, it shows without them.
- **Averages** under each value need at least **3 complete days** (`DASH_MIN_COMPLETE`); otherwise "not enough for an average yet". "n of 7 days complete" always shows. **Mean or median** (default median) is remembered on the phone and shared with Trends.
- **Today so far:** naps (count and total) and "Awake now" (from the end of the last sleep, when nothing runs). The newest night is added once it's over.
- **This week vs last week** (`…/stats/compare`): the 7 days ending at the last completed night vs the 7 before, and vs the last 30 days. Median bedtime and wake time; mean night sleep, wakings, naps and total sleep. "Up / down" only past the stable thresholds (§7), otherwise "about the same"; needs **4 of 7** complete days (15 of 30), otherwise "not enough to compare yet".
- **Trends** (the Trends tab, 🟡 dev only (#328); on production until the next release: a "📊 Trends" button in the log, and "‹ Back" to the log; 7 / 14 / 30 days, remembered): sleep per day (night and nap bars), bedtime, wake time, wakings per night. Incomplete days are faded; the mean/median line needs 3 complete days.
- **Typical range for age** (`…/stats/typical`), shaded on the sleep and bedtime charts: from `planning/data/age_bands.json` by completed months, up to 36 months. Always on staging; on production while `tuning.TYPICAL_RANGES_IN_PRODUCTION` is on (it is), as the file has them ([decision 0009](decisions/0009-typical-ranges-in-production.md)). None without a birth date.
- **Data-quality hints** (`…/stats/hints`): days with a wake window longer than the age limit of §5 (up to 24 h), and automatic stops nobody has answered. Parents see "fix it" links.
- **Who sees what:** parents and consultants with access see the same numbers (others 404). A consultant's numbers leave out a forgotten sleep that no parent read has saved yet, and the card says so.

**Code:** `routers/stats.py`, `services/stats.py`, `services/typical.py`, `services/data_quality.py`, `sleepstats/`, `static/app.js`, `static/trends.js` · **Tests:** `test_stats_api.py`, `test_stats_card.py`, `test_stats_compare_api.py`, `test_stats_typical.py`, `test_stats_hints.py`, `test_trends_js.py`, `e2e/test_trends.py`, `e2e/test_dashboard_hints.py` · **More:** [SLEEP_METRICS.md](SLEEP_METRICS.md) §5–§7, §10

## 9. Comments and unread badges

- **A comment** belongs to one sleep, or to the baby's "general notes". Parents and consultants with access can read and write them (outsiders and ended consultants get 404). Comments are the one thing a consultant writes.
- **Writing:** 1–4,000 characters. No editing: only add or delete. **Only the author can delete** (403 otherwise). A comment on a sleep of another baby, or one that doesn't exist → 404.
- **Listing:** oldest first (up to 200; the API allows up to 500, the app asks for the default), with the author's name and role; an author whose account is gone shows as "Former member".
- **Deleting a sleep deletes its comments** (the app warns first, §4).
- **Unread** for a member: written by someone else, after the member's starting point (`comments_seen_at`, set when they join), and after they last opened that thread. Comments by a consultant whose access ended never count as unread.
- **Opening a thread** marks it read up to the newest comment the phone showed; markers never move back. **"Mark all as read"** moves the starting point to now.
- **A returning consultant** (access extended, or a new invitation accepted) keeps their markers, so what was written while they were away shows as new.
- **Badges** on the main screen and in the log: up to 3 threads, then "and n more"; consultants are tagged "(consultant)"; tapping opens the thread.
- **The Notes number** (🟡 dev only (#331); on production until the next release: no number, the notes open from the log's "💬 Notes" only): "Notes" on Today's top line and on More shows the unread comments **in the general notes only** (the threads of `GET …/comments/unread` with no sleep), so it matches what the Notes sheet shows; comments on sleeps are counted in the badges above only. No number at 0; it goes while another baby's answer loads, and updates after the Notes sheet marks them read. Both open the Notes sheet. The log keeps its "💬 Notes".

**Code:** `routers/comments.py`, `routers/unread_comments.py`, `services/comments.py`, `services/unread_comments.py`, `static/app.js` · **Tests:** `test_comments.py`, `test_unread_comments.py`, `test_unread_comments_js.py`

## 10. Weekly summary

- **"Weekly summary"** on More, and its "‹ Back" returns to More (🟡 dev only (#331); on production until the next release: on the log screen, with "‹ Back" to the log) (`GET …/stats/weekly`, parents and consultants with access; read-only).
- **Weeks:** the 7 sleep days ending at the last completed night, and the 7 before. No completed night → "no data".
- **Rows:** bedtime and wake time (median), night sleep and wakings (mean), naps (per day and mean total), longest stretch (median), "n of 7 days complete". A week with fewer than **3** complete days shows "–".
- **"vs last week"** uses the same comparison and wording as the card (§8).
- **Comments:** on sleeps of that week, and general notes written in it; newest **50** (`WEEKLY_COMMENTS_MAX`), then "…and n more".
- **Print** opens the phone's print dialog (a light, button-free layout).
- **Send by email** opens the phone's own mail app (`mailto:`), addressed to the other members with access: the table, the comparison, then comments. The app sends no email itself. Long texts are shortened (long comments cut, oldest comments dropped; the table is never cut). **Share** appears where the phone supports it.

**Code:** `services/weekly_summary.py`, `routers/stats.py`, `static/summary.js` · **Tests:** `test_weekly_summary_api.py`, `test_weekly_summary_js.py`, `e2e/test_weekly_summary.py`

## 11. Import and export

- **Who:** export for parents and consultants with access ("Download as Excel" and "Download as CSV" on More, 🟡 dev only (#331); on production until the next release: "⬇ Excel" and "⬇ CSV" on the log); templates, upload and "Add several" for parents only (403 for a consultant). A parent's export or upload first saves the automatic stop of an overdue sleep (§5); a consultant's export only shows it.
- **Excel export, 3 sheets:** "Sleep log" (13 columns: Sleep day, Night or nap, Fell asleep, Woke up, Duration, Minutes, How logged, Notes, Logged by, Comments, Fell asleep where, Fell asleep how, Ended; new columns always go at the end), "Daily totals" (finished sleeps only) and "Comments". Times on the baby's clock.
- **"Ended"** (#174): button / automatic / typed; empty while running.
- **CSV export:** the "Sleep log" sheet only, UTF-8 with a byte-order mark (so Excel shows Hebrew).
- **Spreadsheet formulas can't run** (#47): in CSV, text starting with `=`, `+`, `-`, `@`, tab or CR gets an apostrophe; in Excel, text starting with `=` is stored as text. The upload removes the apostrophe again.
- **File names:** `<baby name>-sleep-log-<date>.<ext>`, safe for any script (Hebrew names work, #61).
- **"Add several"** (`POST …/sleep/bulk`): 1–200 rows, **all or nothing**: any problem → 422 listing every one by row, nothing saved. A row with the same start and end (to the minute) as a logged sleep is skipped as a duplicate. A row over **16 h** gets an "Is this right?" warning (`BULK_LONG_SLEEP_MIN`).
- **Uploading a file** (CSV or Excel, #38): first a preview (each line new / duplicate / problem, nothing saved), then the save, all or nothing. Limits: **1 MB** (20 MB unpacked), 2,000 lines, at most **200 new** sleeps (duplicates don't count, so a whole export can be uploaded back), 5,000 rows and 50 columns read. Columns are found by header in any order; only Fell asleep, Woke up, Notes and the two tag columns are read.
- **Reading times:** on the baby's clock unless the text has its own offset. Excel times are rounded to the second, and a time with 0.5 s or more also tries the cut version (#207). A time that happens twice on the autumn night matches a logged sleep if one fits, so an export uploaded back gives duplicates, not overlaps.

**Code:** `services/export.py`, `services/sleep_import.py`, `services/sleep_bulk.py`, `routers/sleep.py`, `tuning.py` · **Tests:** `test_export.py`, `test_sleep_import.py`, `test_sleep_bulk.py`, `test_import_screen.py`, `test_bulk_screen.py`, `test_download_name_js.py`

## 12. Chatbot

*Track B: kept up to date by Yotam's chatbot PRs; agents only read this section. Details: [CHATBOT_V1.md](CHATBOT_V1.md).*

- **Who:** parents only (consultants 403; a consultant whose access has ended 404). Each parent has their own conversation per baby (the Ask tab, 🟡 dev only (#328); on production until the next release: "💬 Ask" on the main screen; "not medical advice, English only").
- **Off switch:** with no LLM configured (`LLM_BASE_URL`, `LLM_MODEL_SMALL`), asking → **503**.
- **The question:** 1–2,000 characters, not blank. **30 questions per parent per 24 h** across their babies (`CHAT_MESSAGES_PER_DAY`), then **429**.
- **No double answers:** each question carries a request id; a resend returns the saved answer without a new LLM call or a new count; one still being answered → 409 (the phone checks every 3 s for up to 2 min; after 3 min the server lets the same id ask again); the same id with another baby or question → 422. A late answer stays saved and shows the next time the chat opens.
- **Each answer:**
  1. **Emergency check without an LLM:** a strong match gives a fixed "call 101" reply; a weak one adds an emergency notice to a normal answer.
  2. **Context:** age rules, the baby's profile and age band, the sleep numbers of the last 1–30 days (§7), "right now", fitted into about 3,000 tokens.
  3. **History:** the last 6 turns; a 6-hour gap starts a new conversation.
  4. **One LLM call** (temperature 0.2, at most 1,200 output tokens): the main provider (Groq), then the optional fallback (Gemini) on an error or empty answer; 30 s timeout per call.
  5. **Numbers check:** clock times within ±5 min of the data, durations within ±5 min or 5%; one retry, then a fixed "couldn't verify" reply. If every provider fails: "try again in a few minutes".
- **Not live yet:** RAG, the FAQ, the cache and data answers without an LLM exist only in the learning-plan code (`llm/ladder.py`), not in the chat.
- **Stored:** both turns (`chat_messages`), a full trace per answer (`chat_traces`, for evaluation), a text-free cost row per answer (`llm_calls`), request ids with a hash of the question (`chat_requests`). The app can't delete a baby yet; in the database, deleting a baby deletes its chat, traces and request ids, and cost rows stay, unlinked.

**Code:** `routers/chat.py`, `chat/`, `llm/provider.py`, `services/chat_requests.py`, `static/app.js` (chat) · **Tests:** `test_chat.py`, `test_chat_requests.py`, `test_chat_late_answer.py`, `test_llm_ladder.py` · **More:** [CHATBOT_V1.md](CHATBOT_V1.md), [CHATBOT_EVAL.md](CHATBOT_EVAL.md)

## 13. Languages and layout

- **English and Hebrew**; **English is the default** ([decision 0008](decisions/0008-english-and-hebrew-together.md)). The choice is per phone (`localStorage` `lang`), set on the sign-in screen or in Account, and reloads the page.
- **All text** is in `static/locales/en.json` and `he.json`, which have the same keys (a test checks it). A key missing in Hebrew shows English.
- **Hebrew is right to left** (`dir="rtl"`); layouts mirror by themselves.
- **Typed text keeps its own direction** (#44, #254): names, notes and emails inside a translated sentence are isolated (`isolate()`); comments, chat and text boxes use `dir="auto"`.
- **Day colours, "Quiet night"** (🟡 dev only (#321); on production until the next release: a dark violet-blue background, blue night bars and amber nap bars in the trends charts, and some links and chips shorter than 44 px): by day the app is black (`#0b0a0f`) with one violet (`#a999ee`) for actions and nap bars, and grey (`#878491`) night bars; the values are the table in [docs/design/quiet-night/README.md](design/quiet-night/README.md) (slice 1 of [PRD 0002](prd/0002-306-quiet-night-redesign.md)). Only the day values of the colour variables in `styles.css` changed; the trends charts (`COLORS` in `trends.js`), the page's `theme-color` and the web manifest repeat them, and tests compare all of these with the table. The big button is violet too (🟡 dev only (#335), §4; on #321 alone it kept its red SLEEP and blue WAKE UP). **Every button, chip, link used as a button and select is at least 44 px tall**; the one exception is a link inside a sentence ("Try again" in a chat message that wasn't sent).
- **Night mode** (🟡 dev only (#305); on production until the next release: no night mode, the violet look at all hours): at night the whole app is shown in dim red and amber, with no blue, green or white (the light that wakes people in a dark room). "Night" is **the baby's night: 19:00 to 07:00 in the baby's timezone**, the same window the sleep numbers use (§7; `static/nightmode.js`, a test keeps the two equal). Before a baby is chosen (sign-in, the consultant's "My families") it is the phone's clock. The app checks at start, when a baby is chosen, once a minute, and when it comes back to the front, so an open app changes at 19:00 and 07:00 without a reload. Account has the choice **Automatic / Always on / Off**, kept per phone (`localStorage` `nightMode`; nothing saved = Automatic). Every colour of the app is a CSS variable, and `:root[data-theme="night"]` in `styles.css` replaces them all; the trends charts are drawn with the page's colours. Not changed: emoji in button labels, the app icon, the phone's own date and time pickers, and the printed weekly summary (black on white). Tests: `test_night_mode.py`, `tests/js/night_mode.test.cjs`, `tests/e2e/test_night_mode.py`.
- **Tabs** (🟡 dev only (#328); on production until the next release: a row of three buttons on the main screen, "＋ Add", "☰ Log" and "💬 Ask", a "📊 Trends" button in the log, and a "‹ Back" link on the log, Trends and the chat): one tab bar at the bottom of **Today, Log, Trends, Ask and More**: Today, Log, Trends, Ask, More (🟡 dev only (#331): More opens the More screen; on #328 alone it opened Account). The current tab is underlined in violet and marked `aria-current="page"`. The bar is fixed at the bottom, above the phone's home bar (safe area); the screens leave room for it, the chat's send box sits on top of it, a sheet or the keyboard covers it, and the toast (at the top) is never under it. Other screens (weekly summary, Add several, upload, the consultant's "My families") have none. "＋ Add" moved next to "Fell asleep earlier…" under the big button. Consultants get no Ask tab (§8, §12). The Log, Trends and Ask tabs keep the ids `log-btn`, `trends-btn`, `chat-btn`.
- **More** (🟡 dev only (#331); on production until the next release: these were the log's chips "🗓 Weekly summary", "👪 Family", "⬇ Excel", "⬇ CSV", a baby menu on the main screen and on the log, and "Account" in their top bars): the fifth tab ([PRD 0002](prd/0002-306-quiet-night-redesign.md) slice 3, drawing `Menu`). Rows, top to bottom, under the baby's name: **Family and consultant** (the Family sheet), **Notes** with the unread number (§9), **Weekly summary** (§10), **Download as Excel**, **Download as CSV** (§11); under "Switch baby", **the babies** the person has access to, the current one with a tick (and `aria-current`), each with its age when the birth date is known ("7 months"; under a month, weeks), and **Add a baby** (§2); under "You", **Account**. Tapping another baby switches to it and opens its Today. A consultant sees "My families" in place of the babies and Add a baby (§8). Rows are 56 px tall, divided by hairlines; only the existing colour variables, so night mode turns it red and amber. Left out (no data without a new request): the number of people on the Family row and the week's dates on the Weekly summary row.
- **The top line** (🟡 dev only (#331); on production until the next release: a baby menu and "Account"): Today's top bar shows the baby's name (cut with "…" when long) and **Notes** with the unread number (§9); the Log's shows the baby's name. A consultant also has "‹ Families" before the name. Babies are switched on More.
- **Plurals:** exactly 1 is singular; any non-whole count is plural ("0.5 wakings"), in both languages.
- **Numbers and times:** at most one decimal; durations "Xh MMm"; sleep times and days on the **baby's** clock.
- **Small screens (320–360 px):** the tab labels never wrap (at most 7 characters, tested; 🟡 dev only (#328); on production until the next release: the main screen's three buttons, at most 8 characters); long text wraps; toasts sit under the top bar. Reduced-motion settings stop animations.
- **The chatbot answers in English** (§12).

**Code:** `static/i18n.js`, `static/locales/`, `static/app.js`, `static/styles.css` · **Tests:** `test_translations.py`, `test_plural_forms.py`, `test_bidi_isolate_js.py`, `test_small_screen_css.py`, `test_quiet_night_day.py`, `test_tab_bar.py`, `test_more_screen.py`, `e2e/test_rtl.py`, `e2e/test_quiet_night_day.py`, `e2e/test_tabs.py`, `e2e/test_more.py`

## 14. Limits, validation and privacy

- **Rate limits:** invitations **10 per person per hour**; chat questions **30 per person per 24 h** (`config.chat_messages_per_day`), then **429**. Sign-in, sign-up and email limits are Supabase's. The invitation counts live in server memory (reset on restart).
- **Validation on every request body** (Pydantic): bad input → **422**, never 500, and the error doesn't echo the input. Free text refuses the NUL character and broken Unicode.
- **Lengths:** names 1–100 characters; notes 2,000; comments 4,000; chat questions 2,000 (not blank); add several 1–200 rows; file import at most **1 MB** (20 MB unpacked for Excel) and **2,000** sleeps.
- **Unknown fields** are refused (`extra="forbid"`) on the sleep stop, add, edit, add several, "comments seen", "Was this right?" and gap answers; other bodies ignore them.
- **Headers** on every response: `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, a `Permissions-Policy` without camera, microphone or location. **On production only:** HSTS, and the `/docs` pages are off. No CORS (same site only).
- **Never logged or sent:** invitation tokens (§3); emails are logged masked; a refused sign-in token logs only the reason. **Sentry** is on only with `SENTRY_DSN`, errors only, no personal data (`send_default_pii=False`).
- **Secrets** (`SUPABASE_SECRET_KEY`, the LLM keys) come only from environment variables and are never logged.
- **Health:** `/api/health` checks the database and reports the version, or answers 503.
- **No real family data** in tests, logs, issues or screenshots (CLAUDE.md rule 4).

**Code:** `config.py`, `main.py`, `security.py`, `schemas.py`, `services/rate_limit.py`, `services/invite_redaction.py`, `routers/chat.py` · **Tests:** `test_production.py`, `test_crafted_input.py`, `test_input_validation.py`, `test_invite_token_logs.py`, `test_sentry_invite_token.py`

## 15. Operations

- **Two Render services** (`render.yaml`, free plan, Frankfurt): `baby-sleep` (production, `main`) and `baby-sleep-staging` (staging, `dev`, its own Supabase project, "(staging)" name and orange icons). Each deploys after the GitHub checks pass (`checksPass`); health check `/api/health`. The free plan sleeps after 15 minutes idle, so the first request after that waits up to a minute.
- **CI** ([DEVELOPMENT.md](DEVELOPMENT.md) §4, [decision 0007](decisions/0007-ci-minutes.md)): a push to `dev` runs smoke tests; a PR marked ready runs lint, mypy, the Postgres tests, the migration checks and the browser tests; a push to `main` runs everything. Draft PRs and docs-only changes run nothing.
- **Migrations** (Alembic): one head, each tested down and up; applied on every container start. Add only; never edit a merged one.
- **CLI** (`uv run baby-sleep …`): `create-user`, `create-baby`, `add-member`, `remove-member`, `list`, `recompute-stats`, `usage`, `seed-test-user`, `add-fake-days`, `remove-fake-days`, `demo-setup`, `demo-refresh`, `qa-seed`.
- **Demo** (staging only, §1): `demo-setup.yml` by hand, `demo-refresh.yml` daily at 05:23 UTC; they never run at the same time. The refresh is repeatable: the kind of fake day depends only on the date.
- **Usage report** (`baby-sleep usage`, read-only): database size against 500 MB; LLM calls and tokens per provider against their free limits (from `llm_calls`); 429s; "near limit" from 80%. What it can't read (Render hours, GitHub minutes, Supabase egress) it lists as dashboards to check.
- **Health:** `GET /api/health` → `{"status":"ok","database":"ok","version":…}`, or 503.
- **Backups:** none automatic; Yotam backs up production by hand before each release from January 2027 ([decision 0011](decisions/0011-backups-by-hand.md), [SETUP.md](SETUP.md) §4).

**Code:** `render.yaml`, `Dockerfile`, `.github/workflows/`, `migrations/`, `cli.py`, `services/demo.py`, `services/usage.py`, `main.py` · **Tests:** `test_migrations.py`, `test_cli.py`, `test_demo.py`, `test_usage.py`, `test_production.py`, `test_smoke.py` · **More:** [SETUP.md](SETUP.md), [DEVELOPMENT.md](DEVELOPMENT.md) §3–4
