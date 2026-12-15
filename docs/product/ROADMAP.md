# Roadmap

**Set by Yotam, 15 Dec 2026.** Early development: the milestones are a direction and are expected to change. Only *Now* has exit criteria in detail.

## How this file works

- **What it answers:** where the app is going and in what order, in milestones. It does **not** list every task: tasks are GitHub issues, and their order inside a priority is in [BACKLOG.md](../BACKLOG.md).
- **A milestone** is a state of the app you could show someone, with **exit criteria** you can check (yes/no), not a list of features. Each one is also a GitHub Milestone (set up once this file is merged), and its issues are attached there.
- **Now / Next / Later:** only one milestone is *Now*. *Next* is planned in outline; *Later* is a direction, not a promise. No dates beyond *Now*, unless something outside sets one.
- **Priorities follow the milestone:** P1 = needed for the *Now* milestone; P2 = needed for *Next*, or makes *Now* clearly better; P3 = anything else. A new issue that serves no milestone needs a reason to be done at all.
- **Who changes it:** Yotam, in a priorities session (`/priorities`). Agents read it; they never change it. Every change gets a line in the change log at the bottom.
- **Large features** in a milestone get a PRD before they are built ([prd/README.md](../prd/README.md)).

## Who it's for

Parents who want to log their baby's sleep and ask questions about it. Later (M2), the sleep consultant a family works with, who follows the baby's sleep through the app.

## Not doing (for now)

- A native iOS app (the installable web app still works on iPhone).
- Feeding, diaper or other baby tracking: this is a sleep app.
- More than one consultant per family.

## How we'll know it works

- **Families still logging after 2 weeks:** a family counts if it logged at least one sleep in each of its first two weeks. Read on production by Yotam (agents don't read production data).

## Milestones

### Done: M0, the app works on staging (v0.1.0 – v0.3.0, Dec 2026)
Logging, family and consultant access, exports, dashboards and trends, weekly summary, offline taps, Hebrew, chatbot v1, the agent loop and weekly releases.

### Now: M1, our family and a few friends use it
**Goal:** Yotam's family and a couple of friends' families log their babies' sleep on the live app every day and ask it questions, and their data is safe.
**Exit criteria:**
- [ ] Yotam's family and at least one friend's family log daily on the live app
- [ ] Production backed up before each release (from Jan 2027, `docs/SETUP.md` §4)
- [ ] Invitation emails work on production (BACKLOG S0.18)
- [ ] Secrets pasted in chat on 3 Dec replaced (BACKLOG S0.16)
- [ ] Privacy policy shown at sign-up (#40)
- [ ] A family can delete its account and data (#39)
- [ ] Consultant access rules hold (#8, #15, #22)
- [ ] `recompute-stats` run on production (BACKLOG S0.6)
- [ ] The first families are still logging after 2 weeks

### Next: M2, a sleep consultant follows their clients
**Goal:** a sleep consultant uses the app to follow their client families' babies' sleep.
**Exit criteria:** to be written when M1 is close (candidates: consultant overview of all families #35, automatic weekly email #27, a real consultant working with at least one family).

### Later (in this order, for now)
- **M3, sleep plans:** the consultant creates a plan for a baby and follows up on it (learning plan Phase 3).
- **M4, charging money:** pricing, a financial plan and the policies that come with payment (learning plan M13–M14).
- **M5, Google Play:** the app is installable from Google Play (custom domain #41, store listing and packaging).

The chatbot keeps its own plan ([LLM_LEARNING_PLAN.md](../LLM_LEARNING_PLAN.md)); this file only says which of its phases a milestone needs.

## Change log
- 15 Dec 2026: first version (Yotam): M1 own family and friends, M2 consultant, then plans, charging money, Google Play.
