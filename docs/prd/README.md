# Product requirement documents (PRDs)

A PRD says **what** a large feature does and **why**, before anyone builds it: who it's for, the user stories, what "done" means, and what is left out. It is short (one or two screens). How the code works goes in the PR, not here.

## When a feature needs one

- **Large** features (the issue's size guess, confirmed in a priorities session): several PRs, a new screen or flow, or more than one flagged area (DEVELOPMENT.md §2). The issue gets the label `needs-spec`.
- Small and medium features don't: the issue's "Who and why / What it does / Done when" is enough.

## How it works

1. **Draft:** Yotam and Claude in a session, or the agent loop (one PRD at a time, as a `docs/prd-<issue>-<name>` PR; it counts as one of the 2 PRs waiting for Yotam). Copy [_TEMPLATE.md](_TEMPLATE.md) to `NNNN-<issue>-<short-name>.md`.
2. **Approve:** Yotam merges the PRD PR (or answers its open questions on it). The issue loses `needs-spec`.
3. **Slice:** the approved PRD's slices become their own issues (one PR each), linked to the PRD and the roadmap milestone. Agents build the slices as usual.
4. **Acceptance criteria become tests:** each Given/When/Then line is checked by a test (API or e2e). The reviewer checks that every criterion of the slice has one.
5. **Changes later:** small ones are edited in place with a line in the PRD's change log; a real change of direction gets a decision record ([../decisions/](../decisions/)).

Agents never build an issue labelled `needs-spec`.

## Index
- [0001: Account deletion](0001-39-account-deletion.md) · #39 · Milestone 1 · approved
- [0002: "Quiet night" redesign](0002-306-quiet-night-redesign.md) · #306 · Milestone 1 · approved
- [0003: Task table](0003-374-task-table.md) · #374 · Milestone 1 · draft (questions answered 20 Dec)
- [0004: Project dashboards in Grafana](0004-376-project-dashboards.md) · #376 · Milestone 1 · approved (slices 7–11 on 22 Dec)
- [0005: The app says when the baby is likely to be sleepy next](0005-493-next-sleep.md) · #493 · Milestone 3 · approved
