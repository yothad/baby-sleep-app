# 0005: The app says when the baby is likely to be sleepy next

- **Issue:** #493 · **Milestone:** Milestone 3, the app says what's next ([ROADMAP](../product/ROADMAP.md))
- **Status:** approved (26 Dec 2026) by Yotam, with the recommended answers (1A 2B 3A 4A 5A 6A 7A). The Hebrew wording is still a draft he checks before slice 4. Approving doesn't start the work: Milestones 1 and 2 come first ([decision 0015](../decisions/0015-one-milestone-at-a-time.md)).
- **Flagged areas** (DEVELOPMENT.md §2): database (new tables) · outside services (Supabase Cron, the phones' push services) · settings (new keys). All three only for the reminder.
- **Depends on:** #215 (typical ranges checked). **Related:** #37 (normal day-to-day noise), #24 (per-baby night window).

**Every number marked † is a starting proposal, to be set from the back-test.** None of them is a fact about babies.

## Problem
While a baby is awake, the parent wants to know when to start the next nap or bedtime. Today shows how long the baby has been awake, but the parent has to remember what is usual and do the sum, often tired and one-handed. The log already holds the answer for a baby with a regular rhythm. A confident wrong time would be worse than none, so the method is tested on past sleeps before any screen exists.

## User stories
- As a **parent**, I want to see when my baby is likely to be sleepy next and why the app thinks so, so that I can plan the next hour or two.
- As a **parent of a baby under 4 months**, I want to see time awake against what is typical, so that I follow my baby and not a clock.
- As a **parent**, I want a reminder before the window, so that I don't have to keep checking.
- As **Yotam**, I want the miss in minutes measured against the age table alone, so that I know whether the baby's own log adds anything.

## What is predicted
**The start of the next sleep, given the last wake-up, while the baby is awake for the day.** The answer is a window (from, to), a kind (nap or bedtime) and a reason. "Likely to be sleepy" is the wording, but the log records when a baby *fell asleep*, so that is what is predicted and scored. It isn't the best time to put the baby down, and the app never says so.

| Situation | What the app gives |
|---|---|
| Awake for the day, 4 months or older | a window with its reason |
| Under 4 completed months | the typical time awake for the age; no clock time, no reminder |
| No birth date | nothing: the app can't tell whether the baby is under 4 months. (No screen can add a birth date later; that would be its own issue) |
| Older than the age table (37 months) | nothing |
| Asleep | nothing: waking up isn't predicted |
| Awake in the night (after bedtime, before 04:00, or less than 60 min after a wake-up between 04:00 and 07:00: rule 4a of [SLEEP_METRICS §2](../SLEEP_METRICS.md)) | nothing |
| Last sleep was stopped automatically and nobody has answered "Was this right?" | nothing: its end is a guess. Back once a parent answers |
| Awake longer than `FORGOT_SLEEP_AWAKE_LIMITS` for the age (`tuning.py`) | nothing: the app already asks "Did you forget to log a sleep?" |
| Fewer than 5† complete days, or recent days don't agree | a window from the age table, and the screen says so |

## How it is worked out (the simple method, first)
**Input:** the raw sleeps of the last 14† sleep days, labelled by `label_sleeps` (`sleepstats/daily.py`), and the band for the baby's age from `planning/data/age_bands.json`.

1. **Nap or bedtime?** Say the baby has had *k* naps today. Among the recent complete days, count those that had another nap after the *k*-th. At least 2 of 3†: a nap. At most 1 of 3†: bedtime. In between, **recent days don't agree** (a nap may be being dropped): use the age table. A nap that would start at 19:00 or later is bedtime, by the app's own night rule.
2. **Next nap:** take the baby's awake stretches before nap *k*+1 on those days and use their **median**, then pull it towards the middle of the age range: `estimate = (n × median + 5† × middle of the range) / (n + 5†)`, where *n* is the number of stretches. More days, more weight on the baby. Fewer than 5† stretches: the age table alone.
3. **Bedtime:** the same formula with the median bedtime (as in SLEEP_METRICS §7) and the middle of the band's `bedtime_range`.
4. **Window:** the estimate plus or minus half the spread of the middle two thirds of those days, never less than 15† min or more than 45† min each side. If that spread is over 90† min, recent days don't agree: use the age table.
5. **Age table window:** the last wake-up plus the band's `wake_window_min` range; it is bedtime instead when the middle of that range falls later than 45† min before the band's `bedtime_range` starts. Then the window is `bedtime_range` itself.
6. Shown times are rounded outwards to 5 minutes. Awake stretches are added in real minutes (UTC); bedtime is a clock time in the baby's time zone. So both are right on the nights the clocks change.

*Example (for the tests):* 7 months old, up from the first nap at 10:30, 10 recent stretches before the second nap with a median of 160 min and a spread of 30 min. The band says 120–180 min, middle 150. Estimate: (10 × 160 + 5 × 150) / 15 = 157 min, so 13:07 ± 15 min, shown as **12:50–13:25**.

**Alternatives, compared in the same back-test:**

| Method | Why it isn't the first choice |
|---|---|
| The age table alone | the bar to beat |
| The baby's own median, no blending | jumpy with few days |
| Usual clock time of the nap | ignores a short night or a late nap; may win for babies on a daycare clock |
| Bedtime from the last nap (usual last awake stretch) | tested against step 3; the better one ships |
| Keeping the estimate inside the age range (as the learning plan suggests) | the ranges aren't validated, and some babies are truly outside them |
| A regression or machine-learning model (last nap's length, time of day, night sleep) | too few families, and hard to explain in one line. Worth another look with many babies |

## What the age table really holds
`age_bands.json` has awake-time ranges for six bands (for example 45–90 min at 0–3 months, 120–180 min at 6–8 months). **Every band is still `needs_review: true`**, and the source of the awake times, nap counts and bedtimes is "common sleep-consultant practice (no single source)", evidence `convention`. The guidelines the file cites are used only for total sleep. Our search found no peer-reviewed study testing awake times by age; a [parenting site](https://www.care.com/c/wake-windows-by-age/) says the same, that they aren't studied. So #215 can't "check them against guidelines"; question 3 asks what to do instead.

## The back-test
**It comes before any screen, and it can stop the feature** (question 2).

- **Walk-forward:** go through the log in order. At each wake-up that starts a day-time awake stretch, predict the next sleep using only what was known at that moment, then score it against when the baby really fell asleep.
- **No leakage. What to watch for in this app:**
  - Don't read `sleep_daily_stats`: its rows are rebuilt after every later change. Rebuild days from the raw sleeps that had ended by that moment.
  - Night or nap can depend on the *next* sleep (rule 3: a 17:00–19:00 catnap). Label the past with past sleeps only; use the full log's labels only for the true answer.
  - `wake_windows_min` drops the first stretch when the night before is missing, which shifts every position. Use complete days only.
  - Use the baby's age on that day, not today's.
  - Sleeps typed in later or corrected look perfect in hindsight. Main result: the log as it is now. Second result: only sleeps saved by that moment (`created_at`). Old values of an edited sleep aren't kept, so this second check is only partial.
  - Don't adjust the age table using these babies: it is the comparison.
- **Compared with:** the age table alone (the middle of its window), at the same wake-ups. For bedtime both table versions are scored (the bedtime range; last nap plus `longest_wake_window_min`) and the better one is the bar.
- **Reported:** median miss in minutes (**the main number**), the miss that 9 in 10 predictions stay under, whether it runs early or late, how often the sleep fell inside the window, the window's width, and how often nap or bedtime was called right. Always inside-the-window *and* width together: a wide window is right cheaply. Split by nap or bedtime, by age band, and by "own pattern" or "age table" days. Days where a nap is being dropped are checked separately: is the table really better on them?
- **Setting the † numbers:** choose them on the first 60%† of each baby's days, then score once on the rest. With 3 or more babies, also choose on all but one and score the one left out.
- **Minimum:** a baby counts with at least 28† days and 20† scored sleeps in the later part. A split with fewer than 20† is shown as "too few", without a number.
- **Missing logs:** no prediction is scored after an unanswered automatic stop, or when the next sleep comes later than `FORGOT_SLEEP_AWAKE_LIMITS` (probably a sleep nobody logged). Leaving out big misses flatters every method, so the report counts them and repeats the main number with them included.
- **How sure:** compare the two methods sleep by sleep and give a range by resampling whole days within each baby, because sleeps of one day go together.
- **What 2–3 families can show:** two months of one baby is roughly 200 predictions, enough to say "for *this* baby the log beats the table by about so many minutes". It can't say how well it works for other families or for ages we didn't see. The result is written that way.
- **Test before launch:** once parents see the window they act on it, and the baby falls asleep nearer to it. Later numbers will look better for that reason alone.

**How it runs without real data reaching the repo or the agents** (CLAUDE.md rule 4): a command that reads a database on Yotam's own PC and refuses any other host. He restores his encrypted backup there (`docs/SETUP.md` §4, from January 2027), lists the babies whose parents agreed (question 1), and runs it **in his own terminal, not in a Claude session**. It reads only sleep times, how each sleep ended and was entered, when it was saved, the birth date and the time zone; never names or notes; demo babies are left out. The full report stays on his PC and the restored copy is deleted afterwards. The repo gets only the overall numbers (miss for each method, number of babies and sleeps), because with 2–3 families a table by age is a table about one child.

**Synthetic babies test the code, not the method.** `sleepstats/fake.py` takes the number of naps from the same age table and spaces them evenly with small random noise, so a good score on them proves nothing. They check the rules: `early7`, `shortnaps5`, `drift_later8`, `young2`, `sparse6` and `empty7` from `chateval/scenarios.py`, plus a new baby dropping a nap, made in the prediction's own tests.

## Acceptance criteria
- **Given** the example above, **then** the API gives 12:50–13:25, a nap, "own pattern".
- **Given** any moment in a synthetic log, **when** later sleeps are added, changed or deleted, **then** the prediction for that moment doesn't change.
- **Given** each row of "What is predicted", **then** the API and Today give exactly that.
- **Given** a baby the day before and the day it turns 4 months (its own clock), **then** the first shows time awake with no clock time anywhere, the second a window.
- **Given** 14 days where about half have a third nap, **when** the second nap has ended, **then** the age table is used and the reason says recent days differ.
- **Given** 4 complete days, **then** the age table is used; **given** 5 that agree, **then** the baby's own pattern.
- **Given** a window that crosses a clock change, **then** the time awake is right in real minutes and the shown times are on the baby's new clock.
- **Given** a sleep is started, added, edited or deleted, by either parent, **then** the next load of Today shows the new window; nothing about it is stored.
- **Given** the phone is offline or a tap waits to sync, **then** the window is hidden, like Today's bars. The big button works as before, also when the prediction request fails.
- **Given** a consultant with access, **then** they see the same line, read-only; an ended consultant or an outsider gets 404 (`read_access`).
- **Given** a reminder is on, **when** its time comes and the baby is still awake with the same window, **then** each phone that asked gets one notification; **when** the baby has fallen asleep, the window moved, or it is 21:00–07:00†, **then** it gets none.
- **Given** the switch is off (`tuning.py`), **then** Today is unchanged.
- English and Hebrew at 360 px, day and night mode.

## Screens and wording
Two lines on Today under "since 10:30", above the bars: the window, and its reason in small grey text. No red, no countdown, no "overtired", no "late". **The Hebrew is a draft for Yotam to check.**

| When | English | Hebrew (draft) |
|---|---|---|
| Nap, own pattern | **Next nap: likely 12:50–13:25** / Based on {n} recent days: {baby} is usually awake about 2h 40m before this nap. | **התנומה הבאה: כנראה 12:50–13:25** / לפי {n} ימים אחרונים: {baby} בדרך כלל ער/ה כ־2:40 שעות לפני התנומה הזו. |
| Bedtime, own pattern | **Bedtime: likely 19:20–19:55** / Based on {n} recent days: {baby}'s bedtime is usually around 19:35. | **שעת השכבה: כנראה 19:20–19:55** / לפי {n} ימים אחרונים: שעת השכבה של {baby} היא בדרך כלל סביב 19:35. |
| Age table, days don't agree | **Next nap: perhaps 12:30–13:30** / Recent days differ from each other, so this is what's typical at {age}. | **התנומה הבאה: אולי 12:30–13:30** / הימים האחרונים שונים זה מזה, ולכן זה לפי המקובל לגיל {age}. |
| Age table, too few days | (same first line) / What's typical at {age}. After about 5 full days in the log, this will follow {baby}'s own pattern. | (אותה שורה ראשונה) / לפי המקובל לגיל {age}. אחרי כ־5 ימים מלאים ביומן זה יתבסס על הדפוס של {baby}. |
| Under 4 months | **Typical time awake at this age: 45m–1h 30m** / Every baby is different. Watch for signs of sleepiness, not the clock. | **זמן ערות מקובל בגיל הזה: 45 דק׳ עד שעה וחצי** / כל תינוק שונה. שימו לב לסימני עייפות ולא לשעון. |
| Past the window | **The likely time has passed (12:50–13:25)** / That happens. {baby} may be sleepy any time now. | **הזמן הצפוי עבר (12:50–13:25)** / זה קורה. ייתכן ש{baby} יהיה/תהיה עייפ/ה בכל רגע. |
| Automatic stop not answered | **When did the last sleep end?** / Answer that and the next sleep will show here. | **מתי הסתיימה השינה האחרונה?** / אחרי שתענו, השינה הבאה תופיע כאן. |

A tap on the line opens **"How is this worked out?"** ("איך זה מחושב?"): "This is an estimate from the sleep log and common practice for the age, not medical advice. If {baby} is sleepy earlier or later, follow {baby}. If your baby was born early, the typical ranges fit the age counted from the due date." / "זו הערכה לפי יומן השינה והמקובל לגיל, ולא ייעוץ רפואי. אם {baby} עייפ/ה מוקדם או מאוחר יותר, לכו לפי {baby}. אם התינוק/ת נולד/ה מוקדם, הטווחים המקובלים מתאימים לגיל שנספר מתאריך הלידה המשוער."

**Reminder:** in that same sheet, a switch "Remind me before the next nap" / "תזכורת לפני התנומה הבאה" and a second for bedtime. The notification: "A nap is likely from about 12:50" / "תנומה צפויה בערך מ־12:50", with no baby name on the lock screen (unless the parent has two or more babies). Under the switch: "Reminders can arrive late or not at all." / "תזכורות עלולות להגיע באיחור או לא להגיע."

## The reminder
The app has no notification code today: `sw.js` only saves the app's files. The hard part is that **the server is usually asleep when a reminder is due**.

| Option | Cost | Reliability | Verdict |
|---|---|---|---|
| **A. Notification (web push), timed by the database.** At a wake-up the server saves the reminder's time. Supabase Cron checks every minute, inside the database, and only when one is due calls the app, which sends it | free, within the limits below | good, not guaranteed: measured first (slice 5) | **recommended** |
| B. A timer inside the app's server | free | poor: Render's free service [stops after 15 min without visits and takes about a minute to start](https://render.com/docs/free). The next sleep is often hours away | no |
| C. An outside pinger to keep the server awake | uses about 744 of the [750 free hours](https://render.com/docs/free) shared with staging; then **both apps stop** until next month (#444) | good until then | no |
| D. A scheduled GitHub Action | every 5 min is about 8,600 runs a month, [each rounded up to a minute](https://docs.github.com/en/billing/managing-billing-for-github-actions/about-billing-for-github-actions), against 2,000 free once the repo is private; needs a production secret in GitHub | poor: [runs are delayed or dropped at busy times](https://github.com/orgs/community/discussions/201738) | no |
| E. The phone's own timer for a web app (Notification Triggers) | free | Chrome only tried it: [launch "not started"](https://developer.chrome.com/docs/web-platform/notification-triggers) | not available |
| F. A calendar file | free | the parent adds one for every nap, and it still rings when the baby is asleep | no |
| G. In the app only (the window on Today) | free | only when the app is open | comes first anyway; the fallback if A fails its test |

**How A works.** The check starts 3† min early, because the first call wakes the server; it repeats each minute until the reminder is marked sent, and gives up after 10† min. Just before sending, the server works the window out again and sends nothing if the baby is asleep or the window moved. One reminder per window and phone.

**Free limits.** The cron check itself doesn't touch Render. Each reminder wakes Render for at least 15 min: 5 a day is about 1.3 h a day per baby (our estimate), fine while the server sleeps when idle, and no extra when the uptime monitor keeps it awake. Supabase [never cleans the cron log by itself](https://supabase.com/docs/guides/cron/quickstart), so a daily clean-up job is part of the setup. Supabase [pauses a free project after 7 quiet days](https://supabase.com/docs/guides/platform/free-project-pausing); daily logging prevents that.

**Phones.**
- **iPhone:** [iOS 16.4 or later, only for the app added to the Home Screen, and only after the parent taps a button](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/). Every push must show a notification, or the permission can be taken away. An open report says [some pushes never arrive on iOS 18.7](https://bugs.webkit.org/show_bug.cgi?id=319865) (we couldn't confirm it).
- **Android:** a sleeping phone [may hold back a normal message; a high-priority one is tried at once](https://firebase.google.com/docs/cloud-messaging/android-message-priority). We send high priority. Battery savers may still delay it.
- On a phone that can't do it, the switch explains why instead of failing.

**Rules.** Off until a parent turns it on, per person, per baby and per phone. 15† min before the window. Never for night wakings, never under 4 months, never 21:00–07:00† on the baby's clock. Parents only. A tap that waits offline can't cancel a reminder, so one may arrive when the baby is already asleep.

## Safety
- **Under 4 completed months:** no clock time, no reminder. The table's own note for that age says to follow the baby's cues.
- **Never advice to keep a baby awake, to wake it, or to delay or skip a sleep or a feed.** The words are "likely" and "typical", never "should". A test checks the new strings in both languages against a list of forbidden words.
- **The chatbot's rules hold here too** (`chat/safety_rules.yaml`): no medical advice; under 4 months no sleep training; a baby born early goes by corrected age, which the app doesn't know (question 6).
- **Safe sleep:** the line is about *when*, never *where* or *how*, and nothing in it suggests a place or a method. Safe-sleep wording stays with the chatbot's reviewed rule and isn't repeated or changed here.

## Not in this feature
- Predicting wake-ups, night wakings, nap length or the whole day's schedule. Advice on changing a schedule (Milestone 5).
- A "next nap" answer in the chatbot. When it comes (Track B), it calls this same code.
- Using where or how the baby fell asleep, milk, solids or sex (#455): not needed for the simple method.
- A per-baby night window (#24, backlog), a native app, reminders for consultants.

## Data and privacy
- **Prediction:** nothing new is stored or sent out. It is worked out when asked, from data the app has.
- **Reminder, new tables:** the phone's push address and keys (per person and phone), the switches, and the next reminder's time. Deleted when the switch is turned off, at Log out, when the phone's push service says the address is gone, when the person leaves the baby, and with the account ([PRD 0001](0001-39-account-deletion.md)).
- **Outside:** the notification passes through Google's or Apple's push service. Its text is [encrypted so they can't read it](https://www.rfc-editor.org/info/rfc8291), but they do see that this phone got a message, and when. The privacy policy (#40) must say so.
- **Back-test:** real logs only on Yotam's PC and only with the parents' yes. The research consent of #279 isn't enough: it covers a log kept *after* a family leaves ([decision 0001](../decisions/0001-keep-baby-logs-for-research.md)).

## Slices (in build order, one PR each)

| # | Slice | Who | Done when |
|---|---|---|---|
| 1 | **Back-test, with the age table as the only method.** New package `src/baby_sleep/prediction/` and a command | Yotam with Claude | it runs on the synthetic babies; the "later sleeps change nothing" test passes; it refuses any database that isn't on this computer; the report has every number listed above |
| 2 | **The simple method and its alternatives**, then the real run | Yotam with Claude; the real run by Yotam alone | the worked example passes; the † numbers are chosen; the real run uses the ranges as checked in #215 (run again if they change later); a decision record gives the overall miss against the table, and says go or stop |
| 3 | **The API**, `GET /api/babies/{id}/next-sleep`, behind a switch: on for staging, off for production | Yotam with Claude | every row of "What is predicted" and each role has a test; DST and 4-month edges pass |
| 4 | **The lines on Today** and "How is this worked out?" | agents (question 7) | the wording table in both languages at 360 px, day and night, offline hidden; `APP_LOGIC.md` updated. Production is switched on by Yotam only after #215 |
| 5 | **Reminder trial on staging:** a test notification to one iPhone and one Android, sent by the database's clock. No parent-facing screen | Yotam with Claude | for a week, how late each arrived is written down. Pass: 9 of 10† within 3† min on both. If not, the reminder stops and Yotam decides |
| 6 | **The reminder switches** and what they save | agents (question 7) | on, off, refused permission, unsupported phone, Log out and leaving a baby each have a test; the migration only adds |
| 7 | **Sending the reminder** | Yotam with Claude | the reminder criterion above passes; two calls at once send one notification; the exact steps for Supabase and Render are in `SETUP.md` for Yotam |

Slices 5 to 7 are flagged, so each waits for Yotam's OK. Slice 1 also adds `prediction/` to the "who owns which code" table (DEVELOPMENT.md §2), so agents never change it. Slice 5 needs one free Python package that sends web push.

**Roadmap exit criteria:** tested on real logs → 1, 2 · window with reason → 3, 4 · under 4 months → 3, 4 · fallback → 2, 3 · reminder → 5, 6, 7.

## Questions, answered by Yotam (26 Dec 2026)
**1A 2B 3A 4A 5A 6A 7A**, the recommended answer each time. The options are kept to show what was weighed.

1. **Whose logs may the back-test use?**
   - A: your own baby, plus a friend's family only if those parents say yes in writing to this exact use. *Recommended:* clear consent, and a friend's baby tells you more than more weeks of yours.
   - B: only your own baby. Simplest, but it shows one baby.
2. **How good must it be before parents see it?**
   - A: any lower median miss than the age table.
   - B: lower overall, *and* no baby more than 5† min worse than with the table. *Recommended:* it stops a good average from hiding one badly served baby. If it fails, the feature stops after slice 2 and you decide what's next.
3. **What counts as "checked" for the awake-time ranges (#215)?** No guideline gives them.
   - A: a qualified sleep consultant reads the table once and signs it off, and the screen says "common practice", not "recommended". *Recommended.*
   - B: show them unchecked, as Trends does for bedtime ([decision 0009](../decisions/0009-typical-ranges-in-production.md)). Faster, but here a wrong range becomes a time a parent acts on.
4. **Which reminder?**
   - A: a notification timed by the database (option A in the table), after a one-week trial. *Recommended:* the only free option that can work with the phone locked.
   - B: no reminder, only the window on Today. The roadmap's last exit criterion would then have to change.
5. **What does the reminder cover?**
   - A: two switches, naps and bedtime, both off at first, 15 min before, quiet 21:00–07:00. *Recommended.*
   - B: naps only. One switch less, but bedtime is often the easier one to predict from a routine.
6. **Babies born early:** their typical ranges fit the age from the due date, which the app doesn't ask for.
   - A: say so in "How is this worked out?" and don't ask. *Recommended for now:* no new health data about a child.
   - B: add an optional "due date" to the baby details and use it. More correct, and safer around the 4-month line, but it is new sensitive data and a database change. Choose it if any of the first families had an early baby.
7. **Who builds the screen and the switches (slices 4 and 6)?**
   - A: agents, from this PRD, once you file them; you build everything that decides or sends. *Recommended:* it's ordinary app work with fixed wording.
   - B: you and Claude build all seven. More to learn, slower.

## How we'll know it worked
- The decision record says: "misses by *x* min, the age table by *y* min, on *n* babies".
- 3–4 weeks after release, Yotam runs the same command on a newer backup, reading it with the "test before launch" caution above.
- The first families, asked in person: did the window help, was it ever annoying, did anyone turn the reminder off?

## Sources
Repo files are named in the text. The web links were found by search on 26 Dec 2026; the pages could not be opened from the session that wrote this, so **the facts come from search summaries of those pages and are checked again in slice 5**. Not confirmed: that Supabase Cron is included in the free plan (no page found says it isn't), GitHub's own page on delayed schedules (the link is a community discussion), and how reliably iPhones deliver.

## Change log
- 26 Dec 2026: draft
- 26 Dec 2026: approved by Yotam with the recommended answers
