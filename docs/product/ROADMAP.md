# Roadmap

**Status: DRAFT (15 Dec 2026).** The milestones below were inferred from the backlog and the open issues. Yotam confirms or changes them in the next priorities session; until then the agents keep following `docs/BACKLOG.md` as before.

## How this file works

- **What it answers:** where the app is going and in what order, in milestones. It does **not** list every task: tasks are GitHub issues, and their order inside a priority is in [BACKLOG.md](../BACKLOG.md).
- **A milestone** is a state of the app you could show someone, with **exit criteria** you can check (yes/no), not a list of features. Each one is also a GitHub Milestone, and its issues are attached there.
- **Now / Next / Later:** only one milestone is *Now*. *Next* is planned in outline; *Later* is a direction, not a promise. No dates beyond *Now*, unless something outside sets one.
- **Priorities follow the milestone:** P1 = needed for the *Now* milestone; P2 = needed for *Next*, or makes *Now* clearly better; P3 = anything else. A new issue that serves no milestone needs a reason to be done at all.
- **Who changes it:** Yotam, in a priorities session (`/priorities`). Agents read it; they never change it. Every change gets a line in the change log at the bottom.
- **Large features** in a milestone get a PRD before they are built ([prd/README.md](../prd/README.md)).

## Who it's for (one paragraph)

<!-- Yotam: the parent and the consultant in one or two sentences each: who they are, what they need from the app, and what success looks like for them. -->
TBD

## Not doing (for now)

<!-- Things people might expect that the app deliberately won't do, so nobody builds them by accident. -->
TBD

## How we'll know it works

<!-- 2–4 measures you could actually read (e.g. families still logging after 2 weeks; consultant opens the app weekly; nights logged per family per week). -->
TBD

## Milestones

### Done: M0, the app works on staging (v0.1.0 – v0.3.0, Dec 2026)
Logging, family and consultant access, exports, dashboards and trends, weekly summary, offline taps, Hebrew, chatbot v1, the agent loop and weekly releases.

### Now: M1, first real families (pilot) — DRAFT
**Goal:** a few real families and one consultant use the live app every day, and their data is safe.
**Exit criteria (draft):**
- [ ] Production backed up before each release (from Jan 2027, `docs/SETUP.md` §4)
- [ ] Invitation emails work on production (BACKLOG S0.18)
- [ ] Secrets pasted in chat on 3 Dec replaced (BACKLOG S0.16)
- [ ] Privacy policy shown at sign-up (#40)
- [ ] A family can delete its account and data (#39)
- [ ] Consultant access rules hold for real families (#8, #15, #22)
- [ ] `recompute-stats` run on production (BACKLOG S0.6)
- [ ] <the first families and the consultant are lined up>

### Next: M2, Google Play — DRAFT
**Goal:** the app is installable from Google Play.
**Exit criteria (draft):** custom domain (#41) · Play Store listing and packaging · privacy and launch checklist (learning plan M14) · <…>

### Later
- Consultant tools: overview of all families (#35), automatic weekly email (#27)
- Predictions, sleep plans, notifications (README "Roadmap: where future features plug in")
- Chatbot track: the phases in [LLM_LEARNING_PLAN.md](../LLM_LEARNING_PLAN.md) (Track B keeps its own plan; this file only says which phase is needed for which milestone)

## Change log
- 15 Dec 2026: first draft, inferred from BACKLOG and issues; waiting for Yotam.
