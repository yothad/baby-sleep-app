# Roadmap

**Set by Yotam, 15 Dec 2026; reordered 20 Dec 2026.** Early development: the milestones are a direction and are expected to change. Only *Now* has exit criteria in detail. Milestones are written out as "Milestone N", so they aren't mixed up with the learning plan's modules (M1–M14).

## How this file works

- **What it answers:** where the app is going and in what order, in milestones. It does **not** list every task: tasks are GitHub issues, and their order inside a priority is in [BACKLOG.md](../BACKLOG.md).
- **A milestone** is a state of the app you could show someone, with **exit criteria** you can check (yes/no), not a list of features. Each one is also a [GitHub Milestone](https://github.com/yothad/baby-sleep-app/milestones), and every triaged issue is attached to one.
- **One milestone at a time, in order.** Only the *Now* milestone is worked on; the next one starts when Yotam closes it: all its issues closed and its exit criteria met. Nothing moves between milestones except by Yotam in a priorities session.
- **Now / Next / Later:** only one milestone is *Now*. *Next* is planned in outline; *Later* is a direction, not a promise. No dates beyond *Now*, unless something outside sets one.
- **Priorities order the work inside a milestone:** P1 = next, P2 = soon, P3 = last.
- **Backlog = an idea we keep but haven't planned.** The issue has the label `backlog`, no milestone and no priority, and agents never build it. Only Yotam puts an issue there or takes it out, by giving it a milestone and a priority (and removing the label), or by closing it. Use it for something worth keeping that serves no milestone yet or waits for something else (for example, more families' data).
  - A new issue Yotam hasn't looked at yet isn't backlog: it has the label `needs-triage`. It isn't built either, except an S1 bug.
  - Work that is planned but not urgent isn't backlog: it gets a milestone and P3, or a later milestone.
- **Who changes it:** Yotam, in a priorities session (`/priorities`). Agents read it; they never change it. Every change gets a line in the change log at the bottom.
- **Large features** in a milestone get a PRD before they are built ([prd/README.md](../prd/README.md)).

## Who it's for

Parents who want to log their baby's sleep and ask questions about it. Later (Milestone 7), the sleep consultant a family works with, who follows the baby's sleep through the app.

## Not doing (for now)

- A native iOS app (the installable web app still works on iPhone).
- Feeding, diaper or other baby tracking: this is a sleep app.
- More than one consultant per family.

## How we'll know it works

- **Families still logging after 2 weeks:** a family counts if it logged at least one sleep in each of its first two weeks. Read on production by Yotam (agents don't read production data).

## Milestones

### Done: Milestone 0, the app works on staging (v0.1.0 – v0.3.0, Dec 2026)
Logging, family and consultant access, exports, dashboards and trends, weekly summary, offline taps, Hebrew, chatbot v1, the agent loop and weekly releases.

### Now: Milestone 1, our family and a few friends use it
**Goal:** Yotam's family and a couple of friends' families log their babies' sleep on the live app every day and ask it questions, and their data is safe.
**Exit criteria:**
- [ ] Yotam's family and at least one friend's family log daily on the live app
- [ ] Production backed up before each release (from Jan 2027, `docs/SETUP.md` §4)
- [ ] Invitation emails work on production (BACKLOG S0.18)
- [ ] Secrets pasted in chat on 3 Dec replaced (BACKLOG S0.16)
- [ ] Privacy policy shown at sign-up (#40)
- [ ] A family can delete its account and data (#39)
- [ ] `recompute-stats` run on production (BACKLOG S0.6)
- [ ] The first families are still logging after 2 weeks

### Next: Milestone 2, the chatbot answers well
**Goal:** the chatbot answers parents' questions properly, from their baby's own data and from trusted sources (RAG), safely, in English and Hebrew. This is Track B: Yotam builds it with Claude, following [LLM_LEARNING_PLAN.md](../LLM_LEARNING_PLAN.md); agents only fix the chat screen.
**Exit criteria (draft, from the learning plan's "done when" lines):**
- [ ] Phase 1 done (modules 1–5): LLM client with redaction and a call log, the evaluation harness, embeddings, the corpus loaded with retrieval hit rate at 5 of at least 80%
- [ ] Phase 2 done (modules 6–8): the safety set passes, data questions answered without an LLM, RAG answers pass the groundedness check
- [ ] Hebrew questions answered (module 10)
- [ ] The typical ranges for age are validated (#215); the prediction in Milestone 3 is built on them
- [ ] The evaluation run is no worse than the v1 baseline in `evaluation/chat_runs/`

### Later (in this order, for now)
- **Milestone 3, the app says what's next:** the app tells a parent when the baby is likely to be sleepy next (the next nap and bedtime), from the baby's own log and the typical ranges for its age, and can remind them. Yotam builds the prediction himself with Claude, like the chatbot; agents only fix the app bugs and screen issues filed in it. Exit criteria (draft):
  - [ ] Tested on real logs (each past sleep predicted from the days before it): the prediction misses by less than the age table alone, and the miss in minutes is written down
  - [ ] Today shows the next likely sleep as a time window with its reason, in English and Hebrew
  - [ ] Under 4 months the app shows time awake against the typical range, not a clock time
  - [ ] When recent days don't agree (a nap being dropped), the app falls back to the age table
  - [ ] A parent can turn on a reminder before the window
- **Milestone 4, Google Play, free:** the app is installable from Google Play at no charge (custom domain #41, account deletion web link #283, store listing and packaging). Google asks a new personal account for a closed test with 12 testers for 14 days first, so 12 families are needed by then.
- **Milestone 5, sleep plans a parent can follow:** the app proposes a sleep plan for a baby from the method data, and follows up on it with the parent (learning plan Phase 3). No consultant needed.
- **Milestone 6, charging money:** pricing, a financial plan and the policies that come with payment (learning plan modules 13–14). Comes after there is something to pay for: the chatbot in Hebrew, the prediction and the plans.
- **Milestone 7, a sleep consultant follows their clients:** a consultant uses the app to follow their client families' babies' sleep, and can write a baby's plan. Includes the consultant access issues (#8, #15, #22), the consultant overview of all families (#35) and the automatic weekly email (#27).

## Change log
- 15 Dec 2026: first version (Yotam): 1 own family and friends, 2 chatbot with context and RAG, 3 consultant, 4 sleep plans, 5 charging money, 6 Google Play.
- 15 Dec 2026: milestones are worked on one at a time, in order; every open issue attached to a GitHub Milestone (Yotam).
- 20 Dec 2026: reordered to fit the market (Yotam): 2 chatbot (unchanged), 3 prediction and reminders (new, built by Yotam), 4 Google Play, free (was 6), 5 sleep plans a parent can follow (was 4, no longer written by the consultant), 6 charging money (was 5), 7 consultant (was 3). Why: the next-nap prediction is what parents pay for in other sleep apps; the store comes before charging, to have users and reviews first.
- 22 Dec 2026: what "backlog" means, written down (Yotam).
