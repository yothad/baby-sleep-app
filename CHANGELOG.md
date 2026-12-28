# Changelog

What changed in each release of the live app, newest first. The release agent adds a section in every release PR (`dev` → `main`), copied from that PR's "What's in it". Numbers like #210 are pull requests in this repo.

Versions follow `MAJOR.MINOR.PATCH`: a release with features raises MINOR, a release with only fixes raises PATCH. The version is in `pyproject.toml` and `/api/health`.

## 0.7.0 — 28 Dec 2026 (#550)

**Fixes**
- Invitations: the refusals (your own email, already in the family, a full seat, too many invitations) are shown in the app's language, under the invite form and in "Add a family"'s toast (#541)
- Today with a 200% font, or 150% on a 240 px wide screen: the timer, the big button and the invite card stay inside the screen, in English and Hebrew (#539)
- "Was this right?": a refused answer is shown in the app's words, e.g. "Not saved: the baby is already asleep" (#535)
- The "Earlier…" sheet: a refusal is scrolled into view on a short screen (#526), and after a refused start or stop Today behind it shows what the server has (#523)
- Comments: a late answer meant for another sleep's or baby's sheet is dropped (#524)

**Chatbot**
- One gate for every LLM call: the names the app knows (the family's babies, parents, consultants), also slightly misspelled, become placeholders and are put back in the answer; exact dates become "about 2 weeks ago"; a daily leak check runs on staging (#528)
- A name typed in the other alphabet ("Noa" for "נועה") is recognised too (#530)

**Behind the scenes:** tasks per agent and tokens per task on the Agent tokens dashboard (#520), and log pages read more robustly, also where the nightly thread saves them (#529, #552); docs drift fixed (#542).

**Database:** unchanged. **Dependencies:** unchanged.

## 0.6.0 — 26 Dec 2026 (#471)

0.5.0 was never released: its release PR (#471) grew into 0.6.0, so this section holds both. Changes added after 0.5.0 are marked "since 0.5.0".

**Features**
- Baby details: five optional answers per baby (sex, what milk, how it's given, started solids, a note), asked on "Add a baby" and changed from More → Baby details; an active consultant reads them. Not sent to the chatbot yet (since 0.5.0, #466)
- Log out deletes the rest of the person from the phone (an opened invitation link, the last baby chosen, "Same as last time", the hidden invite card); with two or more babies and none remembered, a "Which baby?" screen asks which to open (since 0.5.0, #476)
- Log out asks first when taps are still waiting to sync, and then deletes them from the phone (#361)
- "Is this right?" before a sleep over 16 hours is saved (#418)
- The "since" line on Today names the day when it isn't recent ("since Monday 21/12/2026 06:00") (#445)
- "Tell us about {baby}": parents of a baby with no details saved are asked the five questions in a pop-up until one of them saves; "Not now" puts it off until 07:00 on the next sleep day, also after signing in again (since 0.5.0, #486, #511)

**Chatbot**
- An emergency message is always answered, also over the daily limit, and doesn't use up a question (#458)
- More emergencies are caught, and there are two new fixed replies: "see a doctor today" and help for a parent in distress. English messages only (#459)
- A message about danger happening now ("we thought she recovered but she is turning blue") always gets the 101 advice, and a possible emergency gets the fixed reply also over the daily limit or when the LLM fails (since 0.5.0, Yotam's fix, #506, closes #473)
- The baby's name and birth date are no longer sent to the LLM provider: only the age in months and "the baby" (#457)
- English only, with Hebrew through translation later ([decision 0023](docs/decisions/0023-chatbot-hebrew-through-translation.md), #460)
- Not in the live chat yet: the first knowledge cards and the paper loader (#453, #517); the general plan, its review and a PRD per module (#454, #450, #516)

**Fixes**
- Since 0.5.0: an invitation is accepted only by the invited email; another email is told why, and the invitation stays for the invited person (#481); when the other parent deleted a sleep, its sheet closes and says so in the app's language (#490); a CSV with a broken quotation mark is refused with its line number, and a too-big upload is refused before it is received (#488); "Was this right?" about a stop older than 7 days says "Too long ago" (#487); the 14-day Trends charts label every 3rd day, so the labels don't touch at 360 px (#489); a failed Save on Baby details scrolls to its message (#486, closes #485); an edit can clear a sleep's note (#474); Today stays usable with the phone's large text (#477); the Trends headline says it compares with last week (#475); a "can't answer" chat reply is shown in the app's language, with Try again (#480); the CLI's `add-member --until` ends on the baby's clock, not UTC (#464)
- Saving: two saves at the same moment no longer fail or leave wrong day totals (#415, #462); a refused Save shows its reason above the Save row (#447); an untouched time keeps its value on the night the clocks go back (#366); refusals are shown in the app's language (#403)
- Today: the big button can't be tapped before the first status is loaded (#449); a tap that was refused is never shown as the baby's state (#400); a late question (#368) or a late answer for another baby (#401) no longer appears
- Comments: a long thread shows its newest comments (#416)
- Import: a sleep shorter than a minute can be uploaded back (#417); an unreadable line reads left to right in Hebrew (#448)
- Baby names can't hold line breaks or control characters (#413)
- Look: clearer "Add several" messages and a faded Send while it is disabled (#362); a duration stays on one line (#369)
- `HEAD /api/health` answers like GET, for uptime monitors (#446)

**Database:** a check that every finished sleep has an end reason (#357), the unused `users.password_hash` column is removed (#372), and six nullable columns on `babies` hold the baby details (since 0.5.0, #466). All run on deploy.

**Behind the scenes:** the project dashboards in Grafana, with their daily collector and read-only logins (#388, #392, #395, #397, #402, #406, #420, #432, #437, #439, #451), and since 0.5.0 agent tokens for each whole day, Yotam's daytime work included, with the use of the Claude plan's limits (#508, #509); the task table (#378, #386, #389, #391, #421, #423); fixed values gathered in one file per side (#371, #469); shared helpers and tests (#364, #365, #367, #399, #461, #467); a CI check on the app's cache version (#440); an Overview tab, every closed task and a Status to change in the task table (since 0.5.0, #494, #512, #514); settings, roadmap, PRDs, chatbot decisions and agent rules (#358, #375, #377, #387, #390, #398, #424, #430, #472, #492, #495, #507).

**Dependencies:** unchanged.

## 0.4.0 — 17 Dec 2026 (#353)

**Features**
- The "Quiet night" redesign ([PRD 0002](docs/prd/0002-306-quiet-night-redesign.md), #306): five tabs (Today, Log, Trends, Ask, More) (#328), day colours and 44 px controls (#321), a More screen with the baby's name and an add-baby row (#331), a new Today with the day's bars (#335), the log as one week of bars (#338) with new rows and day headers (#340), new sheets and Add several (#341), Trends with a this-week headline (#342), start screens (#346), weekly summary and Ask (#347), family, invite and account (#348), the consultant's screens with "days left" (#349), and line icons in place of emoji (#350)
- Night mode: from the baby's 19:00 to 07:00 the whole app turns dim red and amber (#305)

**Fixes**
- A new sign-in with an email already linked to another account gets a clear refusal instead of taking the account over, and an email change that clashes keeps the old email and tells the person (#289)
- Two saves at the same moment no longer leave overlapping sleeps (#300)
- The log's day totals match the dashboard to the minute (#333, closes #92 with #340)
- A family member or invitation with a reserved email domain no longer breaks the family list (500) (#325); a comment on a sleep deleted at the same moment gets 404, not 500 (#327)
- The invite sheet words a refused, empty or malformed email (e.g. a reserved domain like `x@family.test`) and a missing end date in the app's language, not the server's English text (#359)
- `baby_members.comments_seen_at` has a database default, so a rollback to an older version can still add members (#329, a migration that runs on deploy)

**Chatbot:** no chatbot logic changed (a clock fix in its tests, #288).

**Behind the scenes:** read-only Render and Supabase checks from the shell for the agents (#304); browser tests that pass at any hour (#337, #351); the nightly token-use report (#345); model and effort per agent (#323, #343, closes #190); agent rules, roadmap, PRDs, decision records and `APP_LOGIC.md` (#268, #278, #285, #287, #292, #307); setup docs (#290, #298); token-use analysis (#302).

**Dependencies:** unchanged.

## 0.3.0 — 15 Dec 2026 (#267)

**Features**
- "Was this right?" after an automatic stop, and "Did you forget to log a sleep?" / "No night sleep logged" (#179)
- An exact "At the automatic stop time" answer in the late WAKE UP popup (#214)
- Upload sleeps from a CSV or Excel file, and export as CSV (#182, slice 2 of #38)
- Trends screen: charts, a mean/median toggle and typical ranges (#210)
- Data-quality hints on the dashboard ("some days look incomplete") (#212)
- A weekly summary page to print, share or send by email through the phone's own mail app (#227)
- Unread comments for parents and the consultant ("💬 2 new comments", per thread, "Mark all as read") (#229)
- Offline queue: a SLEEP / WAKE UP tap that can't reach the server is kept on the phone and sent later with its own time; refused taps are listed (#231)
- Hebrew screens keep typed text (names, notes, emails) in its own direction (#254)
- The usage report counts rate-limit (429) errors per LLM provider (#185)

**Fixes**
- Invite tokens are masked in the access log and in Sentry (#193); a re-linked account is logged by user id, not email (#206)
- Crafted input gets 422 instead of 500 (#233); Add / Edit refusals are translated (#252)
- Exports: an "Ended" column (#201), a parent's download stops an overdue sleep first (#219), a baby name outside Latin-1 no longer breaks the download (#223)
- Automatic stop: consultants see an overdue sleep end at its automatic stop (#200), the day is named when the stop was on an earlier day (#211), the card says when an automatic stop isn't counted yet (#221), follow-ups (#228)
- "Still asleep: reopen" is offered only where the server accepts it (#230); server-clock times are saved to whole milliseconds (#213)
- UI: the toast shows over an open sheet (#181), "the server is waking up" on a slow start (#184), the card keeps its space while a switched baby loads (#255)

**Chatbot:** no chatbot logic changed.

**Behind the scenes:** browser tests with a fake sign-in and synthetic QA families (#198, #203, #250); clock-sensitive tests at a fixed time (#205); CI minutes cut by about half (#235); the public backup workflow removed, backups by hand before each release (#251); Playwright, Supabase (staging, read-only) and Render (read-only) tools for the agents (#258).

**Dependencies:** production unchanged. Plotly is served from the app's own `static/vendor/`, not a CDN.

## 0.2.1 — 8 Dec 2026 (#188)

**Fixes**
- Invitation emails go through Supabase, and the app says "sent" only when the email really went; otherwise "couldn't be sent" with a **Copy invite link** button (#177). Render's free plan blocks SMTP, so before this invitation emails never left.
- Demo account: the rolling 90-day window is exact on every date (#186)

## 0.2.0 — 7 Dec 2026 (#136, test fix #171)

**Features**
- Dashboard: 7/14/30-day numbers (#60), "last night" and "today so far" (#67), this week vs last week in plain words (#86, #100)
- Log: grouped by sleep day (#82), "Show older" (#91), undo a double tap, confirm before deleting, reopen a sleep (#117)
- The big button sends the time of the tap and retries once if the connection drops (#122)
- Add several sleeps at once, e.g. from a paper log (#153, slice 1 of #38)
- Where and how the baby fell asleep: two optional chips after WAKE UP (#154)
- A forgotten sleep stops automatically at an age-based limit, marked "stopped automatically"; consultants can't change the sleep log (#157)
- A demo account with a log refreshed daily, on staging (#63); orange STAGING icons (#90)
- `baby-sleep usage`: how close each free tier is to its limit (#139)

**Fixes**
- Sleep numbers: night = 19:00–07:00 window, early catnaps linked to the night (#64), windows counted back from the last completed night (#81), a 04:00–07:00 sleep after 60 min awake counts as a nap (#75)
- Log: no future times (#66), pickers use the baby's timezone (#116, #109); API refuses unknown timezones and blank questions with 422 (#115)
- Sign-in: stay signed in until logging out (#103, #143, #141); a "can't connect" screen at boot (#83)
- Layout at 360 px and 320 px, Hebrew plurals (#72, #85, #110, #150)

**Chatbot:** retry a failed send once (#68); a repeated request asks once and returns the same answer (#79, #101, #111); invisible-only questions refused (#140); a late answer is dropped when the chat was reopened (#142)

**Dependencies:** security updates dnspython 2.9.2 and filelock 4.3.3 (#127)

## 5 Dec 2026 (#57, no version number)

- "Fell asleep earlier… / Woke up earlier…": log a sleep that started or ended a few minutes ago, and edit the start of an ongoing sleep (#51)
- Fixes: accepting an invite and the Excel export work again (#46); the app opens in English by default (#7)

## 3 Dec 2026 (#5, no version number)

- The staging app (`dev` branch) is set up; no change to the live app (#4)

## Before 3 Dec 2026

- The first version: sign-in, babies and families, invitations, logging sleep, the dashboard, comments and chatbot v1 (#1).
