# Backlog and work queue

**The backlog lives in GitHub Issues** (labels and meanings: [DEVELOPMENT.md §1, Labels](DEVELOPMENT.md#labels)). This file keeps the setup status and the **order of work** Yotam set in priorities sessions. The agents follow the queue below; within a priority they take items top to bottom, as one bug + one feature per pair of PRs (DEVELOPMENT.md §4). Last priorities session: **10 Dec 2026**.

## Work queue

### Do first
~~#61 Excel export fails (500) for a baby with a Hebrew name (P1)~~ (done) · ~~#208 a parent's export shows an overdue sleep as "still asleep" (P1)~~ (done) · ~~#199 consultant's stats card: note that an automatically stopped sleep isn't counted yet (P1; option 3, decided 10 Dec)~~ (done)

### P1: next
**Bugs**, in order: ~~#10 night = fixed 19:00–07:00 window~~ · ~~#28 installed app logs people out~~ · ~~#48 chat: failed send shows a raw error (retry, else "Please try again later")~~ · ~~#49 360 px: buttons wrap, Family sheet cut off~~ (done) · ~~#172 invitation emails fail on Render and the app still says "sent"~~ (done, v0.2.1) · ~~#180 demo window / flaky test~~ (done, v0.2.1) · ~~#178 invite tokens in the server access log~~ (done) · ~~#133 a parent's email written into a warning log~~ (done) · ~~#61 Hebrew-name Excel export (500)~~ (done) · ~~#208 parent's export and an overdue sleep~~ (done)

**Features**, in order: ~~#54 demo account (do first)~~ · ~~#14 sleep day across the app (after #10)~~ · ~~#29 automatic stop for a forgotten sleep~~ · ~~#30 "Was this right?" + "Forgot to log a sleep?"~~ (done) · ~~#31 dashboards: stats API~~ · ~~#32 "last night" card (after #31)~~ · ~~#34 this week vs last week (after #31)~~ · ~~#21 where/how the baby fell asleep~~ · ~~#42 browser tests, test families, smoke tests~~ · ~~#43 free-tier usage report~~ · ~~#50 "Show older" in the log (past 30 days)~~ (struck through = done)

### P2: soon
**Bugs:** ~~#207 Excel round-trip: a time with 59.5+ seconds is refused as an overlap~~ (done) · ~~#12 manual add uses the phone's timezone~~ (done) · #13 three inputs crash the server (items 1–2 done in #115; item 3, an email-change clash at sign-in, is still open) · ~~#155 two saves at the same instant make a duplicate sleep~~ (done in #179) · ~~#174 exports: add an "Ended" column (button / automatic / typed)~~ (done) · ~~#176 consultant sees a forgotten sleep as running: show it ending at its automatic stop (option 1, nothing saved)~~ (done) · ~~#151 "Link copied" toast hidden behind the Family sheet~~ (done) · ~~#137 cold start shows only the logo~~ (done)
**Follow-ups:** ~~#159 auto-stop polish (edit race, popup ✕, toast behind the popup)~~ (done) · #158 the `end_reason` database check
**Chatbot track (agents don't edit `planning/`):** #215 validate the typical ranges for age that the trends screen shows in production
**Docs and settings** (one PR): #131 · #138 (plus the staging URL and the Gmail app password note) · #134
**Features:** ~~#16 tap time + retry~~ (done) · ~~#18 confirm delete (warn when the sleep has a note or comments), reopen a stopped sleep~~ (done) · ~~#38 add many sleeps at once + CSV upload/export~~ (done in #153 and #182) · ~~#33 trends screen (after #31)~~ (done; typical ranges validated in #215) · ~~#36 data-quality hints (after #31)~~ (done) · ~~#23 weekly summary + send by email (after #31)~~ (done: printable page, "Send by email" opens the phone's own mail app; no mail service) · #20 unread-comments badge · #19 change a baby's timezone · #44 Hebrew translation and right-to-left check (in review)

### P3: someday
#8 consultant undoes "End access now" (S1, but P3 by Yotam's decision: no real families yet) · #15 consultants invite only the first parent (and a consultant's invite stops working when their access ends) · #26 offline queue (in review: draft PR) · #261 Log out with taps waiting asks, then clears them (follow-up of #26) · #35 consultant overview · #27 automatic weekly email · #22 reminder before consultant access ends · #39 account deletion · #40 privacy policy · #41 custom domain (decided: yes, before Google Play) · ~~#47 Excel export: text starting with "=" becomes a formula~~ (done in #182) · ~~#175 log offers "Still asleep: reopen" where it's always refused~~ (done) · #183 CLI `add-member --until` uses UTC, not the baby's clock · ~~#189 exact "At the automatic stop time" signal (follow-up of #179)~~ (done) · #149 chat: retyping a waiting question asks it twice · #164 Send button and Add several warning · ~~#156, #145, #144 odd input gives 500 instead of 422~~ (done) · #146 odd input gives 500 instead of 422 · #165 where/how follow-ups · #132 drop `password_hash` · #163 clock-skew allowance / error codes · ~~#147 count 429s in the usage report~~
**Tidy-up for the release agent:** #129 · #130 · #135 · #167 · #152

### Backlog (not planned; Yotam decides when)
#37 analysis: "stable" thresholds from real data (Yotam, when there's enough data) · #24 per-baby night window (revisit after #37) · Invitation email fallback when Supabase isn't available (SMTP/other provider that works on Render): since #177 invitations go through Supabase only, and without it the inviter gets the copy link

New issues start as `needs-triage` and wait for the next priorities session.

Review suggestions that were left out of a release (and why) are kept in [NOT_APPLIED.md](NOT_APPLIED.md).

## Setup (one-time, with Yotam)

Status on 5 Dec 2026:

| # | Task | Status |
|---|---|---|
| S0.1 | Chatbot merged into `main` | **done**: PR #1, 1 Dec |
| S0.2 | Claude GitHub app access to the repo | **done**: 2 Dec |
| S0.3 | Guidelines PR (`CLAUDE.md`, `DEVELOPMENT.md`, agents, templates) | **done**: PR #2, 3 Dec |
| S0.4 | Chatbot evaluation PR | **done**: PR #3, 2 Dec |
| S0.5 | Chat visibility setting | decided: live for everyone; a setting only if needed later |
| S0.6 | Production stats backfill (`recompute-stats` on production) | later: once real families use the app (Yotam, production access) |
| S0.7 | GitHub labels (branch protection skipped: needs GitHub Pro) | **done**: 3 Dec |
| S0.8 | Browser test harness | → issue #42 (P1) |
| S0.9 | Where and when agents run: cloud, nightly + on demand | **decided**: 3 Dec |
| S0.10 | Free-tier usage report | **done**: `baby-sleep usage`, PR #139, 7 Dec |
| S0.11 | Hebrew pass | → issue #44 (P2), in review |
| S0.12 | Nightly agent cycle: scheduled task "Baby Sleep nightly agent cycle", every night at 01:42 Israel time, environment `baby-sleep-app`; reports in Yotam's Claude Code session, no phone notification | **done**: 5 Dec; first run the night of 5→6 Dec |
| S0.13 | Priorities session, backlog turned into GitHub issues | **done**: 5 Dec |
| S0.14 | Cloud environment `baby-sleep-app`: Groq key + `api.groq.com` allowed, nothing else (never production database or admin keys) | **done**: 3 Dec; real calls checked 5 Dec |
| S0.15 | `dev` branch + staging app (Render + Supabase on the app's account; default branch `dev`) | **done**: 3 Dec ([SETUP.md §8](SETUP.md#8-staging-the-dev-app)) |
| S0.16 | Replace the secrets pasted in chat on 3 Dec (Gmail password + app password, Groq key, production DB password) | todo: postponed by Yotam |
| S0.17 | Weekly release agent (`.claude/agents/release.md`): tidy `dev`, version bump, release PR; scheduled every Monday morning, plus on demand | **done**: 6 Dec |
| S0.18 | Invitation emails through Supabase (#172, PR #177), for **staging** (before #177 reaches staging) and **production** (before the release): `SUPABASE_SECRET_KEY` on each Render service, the "Invite user" and "Magic Link" email templates in both Supabase projects, the Redirect URLs list, and the email rate limit ([SETUP.md, Invitation emails through Supabase](SETUP.md#invitation-emails-through-supabase-172)). Until then no invitation emails go out: every invitation shows the copy link. **After the release** ([SETUP.md step 5](SETUP.md#5-after-the-release-to-production)): send one test invite on production and check Render's logs have no "aren't set up" line; empty `SMTP_USERNAME` and `SMTP_PASSWORD` on both Render services (don't revoke the Gmail app password: Supabase's SMTP settings use it) | todo: Yotam |
| S0.19 | MCP servers for the agents (Playwright, Supabase staging, Render): a **scoped** Supabase access token (staging, read-only) and a **scoped** Render API key (Deploys + Monitoring, read-only) as **network secrets** on the cloud environment `baby-sleep-app`, and the staging project ID and both Render service IDs as environment variables ([MCP.md, Setting it up](MCP.md#setting-it-up-yotam-once-about-15-minutes)). Until then Playwright works and the other two don't connect | todo: Yotam |

## Already planned elsewhere
- Predictions, sleep plans, recommendations, notifications: the roadmap table in the README.
- The chatbot (RAG, plans): `docs/LLM_LEARNING_PLAN.md`, `docs/RAG_LEARNING.md`, `docs/decisions/`.
