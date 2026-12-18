# Roadmap

**Set by Yotam, 15 Dec 2026.** Early development: the milestones are a direction and are expected to change. Only *Now* has exit criteria in detail. Milestones are written out as "Milestone N", so they aren't mixed up with the learning plan's modules (M1–M14).

## How this file works

- **What it answers:** where the app is going and in what order, in milestones. It does **not** list every task: tasks are GitHub issues, and their order inside a priority is in [BACKLOG.md](../BACKLOG.md).
- **A milestone** is a state of the app you could show someone, with **exit criteria** you can check (yes/no), not a list of features. Each one is also a [GitHub Milestone](https://github.com/yothad/baby-sleep-app/milestones), and every triaged issue is attached to one.
- **One milestone at a time, in order.** Only the *Now* milestone is worked on; the next one starts when Yotam closes it: all its issues closed and its exit criteria met. Nothing moves between milestones except by Yotam in a priorities session.
- **Now / Next / Later:** only one milestone is *Now*. *Next* is planned in outline; *Later* is a direction, not a promise. No dates beyond *Now*, unless something outside sets one.
- **Priorities order the work inside a milestone:** P1 = next, P2 = soon, P3 = last. A new issue that serves no milestone isn't built; it stays in the backlog until Yotam gives it one.
- **Who changes it:** Yotam, in a priorities session (`/priorities`). Agents read it; they never change it. Every change gets a line in the change log at the bottom.
- **Large features** in a milestone get a PRD before they are built ([prd/README.md](../prd/README.md)).

## Who it's for

Parents who want to log their baby's sleep and ask questions about it. Later (Milestone 3), the sleep consultant a family works with, who follows the baby's sleep through the app.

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
- [ ] The evaluation run is no worse than the v1 baseline in `evaluation/chat_runs/`

### Later (in this order, for now)
- **Milestone 3, a sleep consultant follows their clients:** a consultant uses the app to follow their client families' babies' sleep. Includes the consultant access issues (#8, #15, #22), the consultant overview of all families (#35) and the automatic weekly email (#27). Exit criteria written when Milestone 2 is close.
- **Milestone 4, sleep plans:** the consultant creates a plan for a baby and follows up on it (learning plan Phase 3).
- **Milestone 5, charging money:** pricing, a financial plan and the policies that come with payment (learning plan modules 13–14).
- **Milestone 6, Google Play:** the app is installable from Google Play (custom domain #41, store listing and packaging).

## Change log
- 15 Dec 2026: first version (Yotam): 1 own family and friends, 2 chatbot with context and RAG, 3 consultant, 4 sleep plans, 5 charging money, 6 Google Play.
- 15 Dec 2026: milestones are worked on one at a time, in order; every open issue attached to a GitHub Milestone (Yotam).
