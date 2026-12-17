# 0002: "Quiet night" redesign

- **Issue:** #306 · **Milestone:** Milestone 1, our family and a few friends use it ([ROADMAP](../product/ROADMAP.md))
- **Status:** approved (17 Dec 2026) by the reviewer and spec agents, whom Yotam asked to review this PRD in his place so that the slices could be built at once. He can still change anything here.
- **Flagged areas** (DEVELOPMENT.md §2): none. Screens only: no change to the API, the database, access or the sleep rules.
- **Reference screens:** [docs/design/quiet-night/](../design/quiet-night/README.md)

## Problem
Parents use the app one-handed and tired, often in a dark room. A review of every screen with Yotam found: the big button shows the next action but not whether the baby is asleep; the timer counts seconds ("49:50:26"); there is no fixed way to move between screens (each has its own Back and its own row of small buttons); the log, the notes, the weekly summary, the family list and the account are hard to find; naps and nights look the same in the log; icons are emoji; many buttons are smaller than a thumb. Yotam chose a new design, "Quiet night": a black background, one violet colour for actions, light large numbers, a wide button, and five fixed tabs.

## User stories
- As a **parent at night**, I want to see at a glance whether the baby is asleep and for how long, and one large button for the next step.
- As a **parent**, I want to see today's and yesterday's sleep as two small bars on the first screen, so I know how the day is going without opening the log.
- As a **parent**, I want the same five tabs at the bottom of every main screen, so I always know how to get to the log, the trends and the assistant. As a **consultant** looking at a family, I want the same tabs for what I may open (no Ask: the assistant is for parents).
- As a **parent**, I want one "More" screen where family, notes, the weekly summary, downloads and my account are listed by name.
- As a **parent or consultant**, I want the log to show a week as bars (nights grey, naps violet) and to step back to earlier weeks.
- As a **Hebrew reader**, I want all of this mirrored right to left.

## Acceptance criteria
For the whole feature; each slice's issue lists its own.
- **Given** a baby who is awake, **when** I open the app, **then** Today shows the word "Awake", the time awake as hours and minutes ("5h 46m", no seconds), "since 06:59", and a **filled** violet button "Start sleep".
- **Given** a baby who is asleep, **then** Today shows "Asleep", the time asleep, and an **outlined** button "Wake up" on a darker background.
- **Given** sleeps today and yesterday, **then** Today shows one bar per sleep day (07:00 cut, naps violet, nights grey) and yesterday's line (naps, night, wakings); **given** no sleeps, "no naps" and an empty track; **given** the phone is offline or the request fails, the bars are hidden and the button still works (APP_LOGIC §6).
- **Given** any main screen of a parent with a baby (Today, Log, Trends, Ask, More), **then** the five tabs are at the bottom, the current one is marked, and a tap on another opens it.
- **Given** a consultant looking at a family, **then** the tabs are Today (read-only: the state and the bars, no button and no links), Log, Trends and More; there is no Ask tab (chat needs write access, APP_LOGIC §12). More shows "My families" in place of the babies and Add a baby. The consultant home ("My families") has no tabs.
- **Given** the More screen, **then** it lists: Family and consultant, Notes (with the unread count), Weekly summary, Download the log, the babies (to switch) with Add a baby, and Account; each opens what today's button with that job opens.
- **Given** the log, **then** each sleep day of the chosen week is one bar on a 07:00-to-07:00 scale with nights grey and naps violet, today is the marked day, and "previous week" shows the week before (as far back as the log goes).
- **Given** Hebrew, **then** every screen is mirrored and nothing is wider than a 360 px (and 320 px) phone.
- **Given** night mode (PR #305), **then** every new screen is red and amber only (`tests/test_night_mode.py` and `tests/e2e/test_night_mode.py` still pass).
- **Given** any button, tab or standalone link (not a link inside a sentence), **then** it is at least 44 px tall.
- **Given** the existing tests, **then** they still pass: the element ids the tests use are kept, and a test changes only where the screen it checks really changed.
- No API endpoint changes or is added; Today may call the existing `GET …/sleep` and `…/stats`.

## Not in this feature
- New numbers or rules: "longer than her usual 4h 30m", "second nap today" and similar lines in the drawings are shown only where the app already has the number; otherwise the line is left out.
- The questions the app asks at start ("Did you forget to log a sleep?"): they keep working as today, restyled only.
- Setting the night-mode hours; a light theme; the Rubik font (the system font stays: nothing to download, works offline).
- The chatbot's answers (Track B). Only the Ask screen's look changes.
- The printed weekly summary (black on white) and the emails.
- Anything in the drawings the app can't do today: "Delete my account" (PRD 0001), "Download everything" and "Install on this phone" in Account, "Copy link" on an invitation that was sent, swiping between weeks, the live state, the numbers and the pending invitations per family on the consultant home, "Add a nap I forgot" ("Add a past sleep" does it), the Undo line after every wake-up (Undo stays for sleeps under a minute), a night drawn as one log row (a row stays one sleep), the wakings / longest-stretch tiles and "more than usual" in a sleep's sheet, "3 people" and the week's dates on More, a single chart in Trends (all four stay).

## Screens and wording
The drawings in [docs/design/quiet-night/](../design/quiet-night/README.md), one PNG and one HTML per screen, with the colours, sizes and shapes in its README. New strings go into `en.json` and `he.json` together. Main new strings (English): tabs "Today", "Log", "Trends", "Ask", "More"; states "Awake", "Asleep"; "since {time}"; "Start sleep", "Wake up"; "Fell asleep earlier", "Woke up earlier", "Add a past sleep", "Fix start time"; "Today", "Yesterday", "no naps"; "{n} naps {dur} · night {dur} · {n} wakings"; More: "Family and consultant", "Notes", "Weekly summary", "Download the log", "Switch baby", "Add a baby", "Account".

## Data and privacy
Nothing new is stored or sent. Every screen shows what its role may already see.

## Slices
One PR each; after each one the app works and looks consistent enough to release. Slice 1 starts after night mode (PR #305) is merged: it changes the same CSS variables. Every slice keeps the night-mode tests passing for the screens it changes, bumps the service worker's cache (`sw.js`), adds its strings to both locale files (a shared file: the chatbot check runs), and shows 360 px screenshots in English and Hebrew.
1. **Day colours and shapes:** the day values of the CSS variables (black, violet, grey night bars), 44 px minimum buttons; the trends charts' day colours. No layout or id change.
2. **Tabs:** one tab bar shared by Today, Log, Trends and Ask (and More, slice 3); the old rows of small buttons and the Back links on tab screens go. The Log, Trends and Ask tabs keep the ids `log-btn`, `trends-btn`, `chat-btn`. Consultants: as in the acceptance criteria, with a way back to "My families".
3. **More:** the More screen and the top line (baby name, Notes with the unread count). Its rows keep `weekly-btn`, `family-btn`, `export-btn`, `export-csv-btn`; the baby list replaces the two baby pickers.
4. **Today:** state word, hours-and-minutes duration (the seconds timer, `fmtClock`, goes), "since", the wide button (filled / outlined; `#big-btn` and `#big-text` stay), the two text links under it ("Add a past sleep" keeps `manual-btn`), the Today / Yesterday bars with yesterday's line. The "Last night" numbers card moves to the top of Trends for parents and consultants, keeping the id `dash-main`; `#dash-log` (the consultant's copy on the log) is removed; APP_LOGIC §8 and the tests that open the card are updated in the same PR.
5. **Log, the week:** seven sleep days ending today as bars, with previous / next week (in place of "Show older", using the existing `since` / `until` of `GET …/sleep`); a tap on a day shows its sleeps.
6. **Log, rows and header:** one row per sleep, as today (time, "nap" / "night", duration, comment count; a night's wakings on the day's header); Weekly summary and Notes at the top, "+" and a "more" menu (add several, import, download).
7. **Sheets:** fell asleep / woke up earlier, add or edit a sleep, one sleep with comments, notes, add several, delete. Ids, error texts and refusals unchanged.
8. **Trends:** restyled; the four charts, the 7 / 14 / 30 days and mean / median switches stay; a headline sentence from the existing `GET …/stats/compare`, hidden when there isn't enough to compare.
9. **Weekly summary and Ask:** restyled; the printed summary, email and share unchanged; the chat's behaviour unchanged.
10. **Start screens:** sign in, sign up, invited, add a baby, first day, offline.
11. **People:** family, invite, account.
12. **Consultant:** the consultant home ("My families": name, access until, days left) and add a family.
13. **Icons:** every emoji left in the screens and the locale files replaced by a line icon, checked by a test. (Each earlier slice already uses line icons for what it adds.)

## Open questions
Decided by the option recommended here unless Yotam says otherwise.
1. **Where do the "Last night / Today so far / This week" numbers go?** Recommended: the card moves, unchanged, to the top of Trends (slice 2), so Today fits one screen without scrolling. Alternative: keep it under the button on Today.
2. **Font:** recommended: the system font. Alternative: ship Rubik inside the app (about 100 KB more to download).
3. **Consultants:** recommended: a consultant looking at a family gets Today (read-only), Log, Trends and More, and no Ask tab, as their access is today. Alternative: no Today tab for consultants (they land on the log, as now).
4. **"added manually" on log rows:** recommended: shown in the sleep's own sheet only, not on every row.

## How we'll know it worked
Yotam's family logs for a week on staging and then on the live app without asking "where is…"; no new S1/S2 bug from QA on the changed screens; the first screen is readable in a dark room (night mode on) without waking anyone.

## Change log
- 17 Dec 2026: review round 1 applied (night mode first, consultants without Ask, the bars' criterion, what the drawings show but the app can't do, the card's move, the ids that stay, weeks and paging) and the spec check (tabs before Today, thirteen slices, one log row per sleep, four trend charts, where each number comes from).
- 17 Dec 2026: draft, from the design session with Yotam (review of all screens, three directions, direction B chosen, violet with grey night bars, Today / Yesterday bars, More tab).
