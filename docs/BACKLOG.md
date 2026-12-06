# Backlog and work queue

**The backlog lives in GitHub Issues** (labels and meanings: [DEVELOPMENT.md §1, Labels](DEVELOPMENT.md#labels)). This file keeps the setup status and the **order of work** Yotam set in priorities sessions. The agents follow the queue below; within a priority they take items top to bottom, as one bug + one feature per pair of PRs (DEVELOPMENT.md §4). Last priorities session: **6 Dec 2026**.

## Work queue

### Do first
**#65** chat tests fail between 00:00 and 03:00 UTC (they keep CI red and block nightly merges) · **#71** chat "Try again" can ask twice: server-side duplicate check. Build it as agreed with Yotam on 6 Dec so it needs no extra OK (Yotam, 6 Dec: top priority of the next cycle).
#54 demo account (PR #63) and #10 night window (PR #64) are built and wait for Yotam; #64 merges first.

### P1: next
**Bugs**, in order: #10 night = fixed 19:00–07:00 window (PR #64) · #28 installed app logs people out · #59 stats windows lose their first days · #62 server unreachable: log-in screen, invite dropped · #70 chat doesn't scroll to the newest message · #73 320 px: consultant log header cut off

**Features**, in order: #54 demo account (PR #63) · #14 sleep day across the app (after #10) · #29 automatic stop for a forgotten sleep · #30 "Was this right?" + "Forgot to log a sleep?" (after #29) · #34 this week vs last week (after #31) · #21 where/how the baby fell asleep · #42 browser tests, test families, smoke tests · #43 free-tier usage report · #50 "Show older" in the log (past 30 days)

### P2: soon
**Bugs:** #12 manual add uses the phone's timezone · #13 three inputs crash the server
**Features:** #16 tap time + retry · #18 confirm delete (warn when the sleep has a note or comments), reopen a stopped sleep · #38 add many sleeps at once + CSV export · #33 trends screen (after #31) · #36 data-quality hints (after #31) · #23 weekly summary + send by email (after #31) · #20 unread-comments badge · #19 change a baby's timezone · #44 Hebrew translation

### P3: someday
#8 consultant undoes "End access now" (S1, but P3 by Yotam's decision: no real families yet) · #15 consultants invite only the first parent (and a consultant's invite stops working when their access ends) · #26 offline queue · #35 consultant overview · #27 automatic weekly email · #22 reminder before consultant access ends · #39 account deletion · #40 privacy policy · #41 custom domain (decided: yes, before Google Play) · #47 Excel export: text starting with "=" becomes a formula · #61 Excel export fails with a Hebrew baby name

### Backlog (not planned; Yotam decides when)
#37 analysis: "stable" thresholds from real data (Yotam, when there's enough data) · #24 per-baby night window (revisit after #37)

New issues start as `needs-triage` and wait for the next priorities session.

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
| S0.10 | Free-tier usage report | → issue #43 (P1) |
| S0.11 | Hebrew pass | → issue #44 (P2) |
| S0.12 | Nightly agent cycle: scheduled task "Baby Sleep nightly agent cycle", every night at 01:42 Israel time, environment `baby-sleep-app`; reports in Yotam's Claude Code session, no phone notification | **done**: 5 Dec; first run the night of 5→6 Dec |
| S0.13 | Priorities session, backlog turned into GitHub issues | **done**: 5 Dec |
| S0.14 | Cloud environment `baby-sleep-app`: Groq key + `api.groq.com` allowed, nothing else (never production database or admin keys) | **done**: 3 Dec; real calls checked 5 Dec |
| S0.15 | `dev` branch + staging app (Render + Supabase on the app's account; default branch `dev`) | **done**: 3 Dec ([SETUP.md §8](SETUP.md#8-staging-the-dev-app)) |
| S0.16 | Replace the secrets pasted in chat on 3 Dec (Gmail password + app password, Groq key, production DB password) | todo: postponed by Yotam |

## Already planned elsewhere
- Predictions, sleep plans, recommendations, notifications: the roadmap table in the README.
- The chatbot (RAG, plans): `docs/LLM_LEARNING_PLAN.md`, `docs/RAG_LEARNING.md`, `docs/decisions/`.
