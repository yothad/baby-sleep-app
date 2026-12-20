# 0015: One milestone at a time, in order

- **Date:** 2026-12-15 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted
- **Came from:** the roadmap work in PR #268

## Context
The roadmap has six milestones. Priorities (P1–P3) alone let work from several milestones run side by side: a consultant feature next to a Milestone 1 bug. That spreads the work thin, and no milestone ever finishes.

## Options
1. **Priorities only.** Good: flexible. Bad: unfocused; milestones stay half done.
2. **One milestone at a time.** Every triaged issue belongs to a GitHub Milestone; agents build only the current one (the open one with the lowest number); the next starts when Yotam closes the current one. Good: focus; a milestone has a clear end. Bad: a useful later-milestone task waits, even a small one.

## Decision
Option 2. Nothing moves between milestones except by Yotam in a priorities session. Priorities order the work inside the milestone. An S1 not yet triaged is still fixed at once; once Yotam gives it a milestone, that holds (e.g. #8 waits for the consultant milestone).

## Consequences
- GitHub Milestones 1–6 created; every open issue attached (15 Dec 2026), except three backlog items with no milestone yet (#24, #37, #260).
- While the current milestone is Yotam's own work (Milestone 2, the chatbot), the agents do QA, the app bugs and chat-screen issues filed in it (never chatbot logic: those stay Yotam's), and the weekly release, and nothing from Milestone 3 (Yotam, 15 Dec 2026, after the review of #268).
- `DEVELOPMENT.md` §4, `.claude/commands/agent-cycle.md` and `priorities.md`, and the roadmap follow this rule. The cycle report starts with the current milestone and how many of its issues are open.
- Milestone 1 includes Yotam's own setup steps as an issue (#270), so it can't close while one is open.

- 20 Dec 2026: the milestones were reordered ([ROADMAP](../product/ROADMAP.md) change log). Yotam's own milestones are now 2 (the chatbot) and 3 (the prediction); the consultant milestone is 7. The rule itself is unchanged.

## When to revisit
If a later milestone has small tasks that keep waiting for a long time with nothing in the current one buildable (for example, the current one is all Yotam's steps).
