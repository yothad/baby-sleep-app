# Backlog and work queue

**The backlog lives in GitHub Issues** (labels: [DEVELOPMENT.md §1, Labels](DEVELOPMENT.md#labels)). This file keeps only the **order of open work** that Yotam set in priorities sessions, and the one-time setup tasks still open. Where the app is going, and which milestone each priority serves: [product/ROADMAP.md](product/ROADMAP.md). What's already built: [APP_LOGIC.md](APP_LOGIC.md); what was released when: [../CHANGELOG.md](../CHANGELOG.md).

The agents work on **one milestone at a time** ([decision 0015](decisions/0015-one-milestone-at-a-time.md)): only issues in the current [GitHub Milestone](https://github.com/yothad/baby-sleep-app/milestones), the open one with the lowest number. Inside it they follow the queue below: P1 before P2 before P3; within a priority, top to bottom, a bug, a feature and a chore in turn ([decision 0017](decisions/0017-bug-feature-chore-in-turn.md)). Finished items are removed (GitHub keeps the history). Last priorities session: **10 Dec 2026**; milestones attached 15 Dec 2026, reordered 20 Dec 2026. Issues still `needs-triage` have no priority yet (the ones filed before 15 Dec already have a milestone): the next priorities session gives them both.

## Work queue

### Do first
Nothing.

The label `do-first` on an issue does the same without a PR: Yotam sets it with "Start with this" in the task table (`tools/tasks.html`), and the agents build those issues first ([DEVELOPMENT.md §4](DEVELOPMENT.md#what-gets-worked-on-in-order), [decision 0019](decisions/0019-do-first-label.md)).

### Current: Milestone 1, our family and a few friends
Exit criteria: [ROADMAP.md](product/ROADMAP.md). Yotam's setup steps and exit checks: #270 (picked by the agents like any P1 chore; the steps only Yotam can do are listed for him in the PR and the cycle report).

- **P1:** #284 review the agent rules as merged in #268 and #278 · #270 Yotam's setup steps and exit checks · #291 analysis: rebuild the full token-usage report and commit it (#190, the first token analysis, stays open, linked to #291 and done through it)
- **P2, bugs:** #13 three inputs crash the server (items 1–2 fixed in #115; item 3, the email-change clash at sign-in, in PR #289) · #155 two saves of the same sleep at the same moment *(#179 fixed "Add it" only; the other paths in PR #300)* · #118 flaky chat test around 04:08
- **P2, follow-ups:** #158 the `end_reason` database check *(in PR #357)* · #266 server default for `comments_seen_at` *(in PR #329)*
- **P2, docs and settings** (one PR): #131 · #138
- **P2, features:** #19 change a baby's timezone · #259 free-tier watch with real Supabase numbers · #425 active families and sleeps per family · #426 families still logging after two weeks (after #425; both [PRD 0004](prd/0004-376-project-dashboards.md))
- **P3:** #183 CLI `add-member --until` ends access on UTC, not the baby's clock *(in PR #464; moved here from Milestone 7 on 23 Dec 2026)* · #39 account deletion (the parent issue; built as #279–#283) · #40 privacy policy (after #269) · #261 Log out with taps waiting *(in PR #361)* · #164 Send button and Add several warning *(in PR #362)* · #146 odd input gives 500 instead of 422 · #165 where/how follow-ups · #163 clock-skew allowance / error codes · #132 drop `password_hash` *(in PR #372)* · #121 comment on a sleep being deleted gives 500 · #120 fall-back night edits · #78 *(in PR #369)* · #92
- **P3, tidy-up (the release agent, or the loop's chore turn, whichever gets there first):** #129 *(slice b merged in #365; slice a in PR #367)* · #130 *(in PR #364)* · #152 *(slice A in PR #371; slice B in PR #469; the CLAUDE.md row is left for Yotam)*
- **To triage:** #269 privacy research · #271 note can't be cleared *(in PR #474)* · #272 blank comment · #273 export "Logged by" · #274 seat recheck · #194 · #220 *(in PR #489)* · #222 · #232 · #234 · #236 · #237 · #244 · #245 *(in PR #487)* · #246 · #247 *(in PR #488)* · #253 · #257 · #263 · #242 · #243 · #248 · #249 · #277 every baby endpoint checks access · #279–#282 account deletion slices 1–4 (#39, [PRD 0001](prd/0001-39-account-deletion.md)) · #286 tap targets under 44 px (no milestone yet)

### Later milestones (not worked on until the one before is closed)
- **Milestone 2, chatbot (Track B, Yotam):** #276 emergency reply for harmless questions (S2, to triage) · #149 chat: a waiting question asked twice · #215 validate the typical ranges for age
- **Milestone 3, prediction and reminders (Yotam):** #493 the next sleep and its reminder ([PRD 0005](prd/0005-493-next-sleep.md)): #498–#504 · #37 analysis: "stable" thresholds from real data (when there's enough data)
- **Milestone 4, Google Play, free:** #283 account deletion web link (slice 5) · #41 own domain ([decision 0013](decisions/0013-own-domain.md))
- **Milestone 5, sleep plans** and **Milestone 6, charging money:** no issues yet
- **Milestone 7, consultant:** #8 consultant undoes "End access now" (S1; fix chosen in [decision 0014](decisions/0014-parent-end-access-is-final.md)) · #15 consultants invite only the first parent ([decision 0012](decisions/0012-consultants-invite-first-parent-only.md)) · #22 reminder before access ends · #35 consultant overview · #27 automatic weekly email · #225 consultant's log edges · #256 previous family's card · #262 unread comments per family · #275 consultant can't cancel an invitation

### Backlog (no milestone; Yotam decides when)
#24 per-baby night window (after #37) · #427 how sleeps are logged ([PRD 0004](prd/0004-376-project-dashboards.md), slice 9) · an invitation email fallback when Supabase isn't available (since [decision 0010](decisions/0010-invitations-through-supabase.md), there's only the copy link)

New issues start as `needs-triage`, with a **Done when**, and wait for the next priorities session.

Review suggestions left out of a release (and why) are kept in [NOT_APPLIED.md](NOT_APPLIED.md).

## Setup still open (one-time, Yotam)

| # | Task | Status |
|---|---|---|
| S0.6 | Production stats backfill (`recompute-stats` on production; steps: [SETUP.md](SETUP.md#recomputing-the-sleep-stats-on-production-s06)) | when real families start (Milestone 1) |
| S0.16 | Replace the secrets pasted in chat on 3 Dec (Gmail password and app password, Groq key, production database password; steps: [SETUP.md](SETUP.md#replace-the-secrets-pasted-on-3-dec-s016)) | todo, postponed by Yotam; a Milestone 1 exit criterion |
| S0.18 | Invitation emails through Supabase, for staging and production: `SUPABASE_SECRET_KEY` on each Render service, the "Invite user" and "Magic Link" email templates, Redirect URLs, the email rate limit ([SETUP.md](SETUP.md#invitation-emails-through-supabase-172)). After the release: one test invite on production, then empty `SMTP_USERNAME` and `SMTP_PASSWORD` on both Render services (keep the Gmail app password: Supabase uses it) | todo |
| S0.19 | MCP servers for the agents: scoped read-only Supabase (staging) and Render keys as network secrets on the cloud environment `baby-sleep-app`, plus the staging project ID and both Render service IDs ([MCP.md](MCP.md#setting-it-up-yotam-once-about-15-minutes)) | todo |

The finished setup tasks (S0.1–S0.5, S0.7–S0.15, S0.17) were removed; the lasting choices among them are decision records ([decisions/](decisions/README.md): 0005 agents in the cloud, 0006 weekly release). Chat visibility (S0.5): live for every parent, no setting.
