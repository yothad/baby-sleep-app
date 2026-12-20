# 0019: Issues labelled `do-first` start the next cycle

- **Date:** 2026-12-20 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted
- **Came from:** #385, in a session about the task table (PRD 0003, #374)

## Context
Inside a priority the agents take tasks in the order of the work queue in `docs/BACKLOG.md`, a bug, a feature and a chore in turn ([0017](0017-bug-feature-chore-in-turn.md)). The only way to say "start tonight's cycle with this one" was to edit "Do first" in `docs/BACKLOG.md`, which takes a PR. Yotam now triages from the task table (`tools/tasks.html`) and wants to choose there what the next cycle starts with, in his words: "I want to be able to choose what the dev cycle starts with from all P1 tasks on the current dev cycle".

## Options
1. **A label, `do-first`, set from the task table:** the agents build the marked issues first. Good: one click, visible on the issue and in the table, no PR. Bad: one more label, and a second place besides "Do first" in BACKLOG.md that sets the start of a cycle.
2. **Keep only "Do first" in BACKLOG.md:** Good: one place. Bad: a PR for every change, and the table can't show or set it.
3. **One marked task at most:** Good: no question of order between marked tasks. Bad: Yotam often wants two or three done first.

## Decision
Option 1, and several issues may be marked at once. At the start of a cycle the agents build the current milestone's issues labelled `do-first` first, the highest priority first, next to "Do first" in BACKLOG.md; then the usual order and rotation carry on. The label only moves an issue to the front: an issue that isn't buildable (not triaged, `needs-decision`, `needs-spec`, chatbot logic, outside the current milestone, or already has an open PR) is skipped and named in the cycle report, and the 2-PR limit and every other limit still apply. The loop removes the label when the issue's PR is merged or when it parks the issue. Agents never add the label; they only remove it.

## Consequences
- `docs/DEVELOPMENT.md` §4 "What gets worked on, in order" item 1 and the Labels table, `.claude/commands/agent-cycle.md` steps 1 and 5.1, and "Do first" in `docs/BACKLOG.md` point here.
- The task table offers "Start with this" only on rows that say "This dev cycle: Yes", and says so when a marked task is a "No" (the agents skip it). An untriaged S1 gets no switch: it is built immediately anyway, and if it carries the label the label changes nothing for it.
- "Do first" in BACKLOG.md stays for work that isn't one issue, or that needs a note.
- To watch: marked issues that pile up because they wait for Yotam's OK; the report names them each cycle.

## When to revisit
If marked issues regularly outnumber what a cycle builds (then the mark no longer says anything), or if the order between several marked issues needs to be set by hand.
