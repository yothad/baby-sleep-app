# 0002: "Quiet night" redesign

- **Issue:** #306 · **Milestone:** Milestone 1, our family and a few friends use it ([ROADMAP](../product/ROADMAP.md))
- **Status:** draft. Yotam asked for the review agents to review this PRD in his place (17 Dec 2026), so that the slices can be built at once.
- **Flagged areas** (DEVELOPMENT.md §2): none. Screens only: no change to the API, the database, access or the sleep rules.
- **Reference screens:** [docs/design/quiet-night/](../design/quiet-night/README.md)

## Problem
Parents use the app one-handed and tired, often in a dark room. A review of every screen with Yotam found: the big button shows the next action but not whether the baby is asleep; the timer counts seconds ("49:50:26"); there is no fixed way to move between screens (each has its own Back and its own row of small buttons); the log, the notes, the weekly summary, the family list and the account are hard to find; naps and nights look the same in the log; icons are emoji; many buttons are smaller than a thumb. Yotam chose a new design, "Quiet night": a black background, one violet colour for actions, light large numbers, a wide button, and five fixed tabs.

## User stories
- As a **parent at night**, I want to see at a glance whether the baby is asleep and for how long, and one large button for the next step.
- As a **parent**, I want to see today's and yesterday's sleep as two small bars on the first screen, so I know how the day is going without opening the log.
- As a **parent or consultant**, I want the same five tabs at the bottom of every main screen, so I always know how to get to the log, the trends and the assistant.
- As a **parent**, I want one "More" screen where family, notes, the weekly summary, downloads and my account are listed by name.
- As a **parent or consultant**, I want the log to show a week as bars (nights grey, naps violet) and to step back to earlier weeks.
- As a **Hebrew reader**, I want all of this mirrored right to left.

## Acceptance criteria
For the whole feature; each slice's issue lists its own.
- **Given** a baby who is awake, **when** I open the app, **then** Today shows the word "Awake", the time awake as hours and minutes ("5h 46m", no seconds), "since 06:59", and a **filled** violet button "Start sleep".
- **Given** a baby who is asleep, **then** Today shows "Asleep", the time asleep, and an **outlined** button "Wake up" on a darker background.
- **Given** any main screen of a signed-in person with a baby (Today, Log, Trends, Ask, More), **then** the five tabs are at the bottom, the current one is marked, and a tap on another opens it.
- **Given** the More screen, **then** it lists: Family and consultant, Notes (with the unread count), Weekly summary, Download the log, the babies (to switch) with Add a baby, and Account; each opens what today's button with that job opens.
- **Given** the log, **then** each sleep day of the chosen week is one bar on a 07:00-to-07:00 scale with nights grey and naps violet, today is the marked day, and "previous week" shows the week before (as far back as the log goes).
- **Given** Hebrew, **then** every screen is mirrored and nothing is wider than a 360 px (and 320 px) phone.
- **Given** night mode (PR #305), **then** every new screen is red and amber only (`tests/test_night_mode.py` and `tests/e2e/test_night_mode.py` still pass).
- **Given** any button or link, **then** it is at least 44 px tall.
- **Given** the existing tests, **then** they still pass: the element ids the tests use are kept, and a test changes only where the screen it checks really changed.
- No request to the API changes, and no new one is added, unless a slice's issue says so.

## Not in this feature
- New numbers or rules: "longer than her usual 4h 30m", "second nap today" and similar lines in the drawings are shown only where the app already has the number; otherwise the line is left out.
- The questions the app asks at start ("Did you forget to log a sleep?"): they keep working as today, restyled only.
- Setting the night-mode hours; a light theme; the Rubik font (the system font stays: nothing to download, works offline).
- The chatbot's answers (Track B). Only the Ask screen's look changes.
- The printed weekly summary (black on white) and the emails.

## Screens and wording
The drawings in [docs/design/quiet-night/](../design/quiet-night/README.md), one PNG and one HTML per screen, with the colours, sizes and shapes in its README. New strings go into `en.json` and `he.json` together. Main new strings (English): tabs "Today", "Log", "Trends", "Ask", "More"; states "Awake", "Asleep"; "since {time}"; "Start sleep", "Wake up"; "Fell asleep earlier", "Woke up earlier", "Add a past sleep", "Fix start time"; "Today", "Yesterday", "no naps"; "{n} naps {dur} · night {dur} · {n} wakings"; More: "Family and consultant", "Notes", "Weekly summary", "Download the log", "Switch baby", "Add a baby", "Account".

## Data and privacy
Nothing new is stored or sent. Every screen shows what its role may already see.

## Slices
One PR each; after each one the app works and looks consistent enough to release.
1. **Day colours and shapes:** the day values of the CSS variables (black, violet, grey night bars), corner sizes, hairline lists, 44 px minimum buttons; the trends charts' day colours. No layout change.
2. **Today:** state word, hours-and-minutes duration, "since", the wide button (filled / outlined), the two text links under it, the Today / Yesterday bars with yesterday's line. The "Last night" numbers card moves to the top of Trends unchanged.
3. **Tabs and More:** the five tabs, the More screen, the top line (baby name, Notes with count); the old rows of small buttons and the Back links on tab screens go.
4. **Log:** week bars with previous / next week, the chosen day's sleeps as rows (time, "nap" / "night", duration, comment count), Weekly summary and Notes at the top, "+" and a "more" menu (add several, import, download).
5. **Sheets:** fell asleep / woke up earlier, add or edit a sleep, one sleep with comments, notes, add several.
6. **Insights:** Trends, the weekly summary, Ask.
7. **Start and people:** sign in, sign up, invited, add a baby, first day, offline, family, invite, account, consultant home, add a family.
8. **Icons and night colours:** every emoji replaced by a line icon; the night-mode values checked on all new screens.

## Open questions
Decided by the option recommended here unless Yotam says otherwise.
1. **Where do the "Last night / Today so far / This week" numbers go?** Recommended: the card moves, unchanged, to the top of Trends (slice 2), so Today fits one screen without scrolling. Alternative: keep it under the button on Today.
2. **Font:** recommended: the system font. Alternative: ship Rubik inside the app (about 100 KB more to download).
3. **Consultants:** recommended: a consultant looking at a family gets the same tabs, with Today read-only (state and bars, no button), as their access is today. Alternative: no Today tab for consultants.
4. **"added manually" on log rows:** recommended: shown in the sleep's own sheet only, not on every row.

## How we'll know it worked
Yotam's family logs for a week on staging and then on the live app without asking "where is…"; no new S1/S2 bug from QA on the changed screens; the first screen is readable in a dark room (night mode on) without waking anyone.

## Change log
- 17 Dec 2026: draft, from the design session with Yotam (review of all screens, three directions, direction B chosen, violet with grey night bars, Today / Yesterday bars, More tab).
