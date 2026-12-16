# 0018: Rules and analysis PRs wait for Yotam outside the 2-PR limit; an analyst agent; ask before building when possible

- **Date:** 2026-12-16 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted (the last points, PR #287 "Needs your OK" a, b, c and item 10, answered by Yotam on 16 Dec)
- **Came from:** the agent rules review, #284 / PR #287 ("Needs your OK" items 1, 4, 6, 7, 9, 10, 12, 13, and a, b, c)

## Context
The review of the agent rules as merged in #268 and #278 found gaps the loop would hit in its first cycles: a rules PR could be merged by the loop once its questions were answered; nothing said whether it counted toward the 2-PR limit; the bug → feature → chore turn had no starting point; Yotam's own setup issue (#270) looked like a chore; analysis chores (#190) and issues that already look done (#155) had no route; agents named in the rules were sometimes missing from a cloud session; and a PR waiting for Yotam got the branch update and the full test suite twice.

## Options
1. **Rules PRs** (item 1): count toward the 2-PR limit (one simple lookup; they can pile up otherwise) / **don't count** (they're rare and only need reading and a merge).
2. **Where the turn starts** (item 6): **each cycle starts with a bug** and carries on into the next priority / carry the turn over from the last cycle's PR (fairer to features, one more lookup).
3. **Analysis chores** (item 9): a comment on the issue, written by the developer / **a PR with the full analysis that Yotam reads**, written by a new analyst agent / the orchestrator does it itself (skips the agents' limits).
4. **Other chores** (item 9): a separate chore agent / **the developer**, with the same tests and rules as any PR.
5. **Questions** (item 7): plan and build, questions under "Needs your OK" / **ask before building when possible**, and prepare questions while 2 PRs wait.

## Decision
- **Rules PRs** (`CLAUDE.md`, `docs/DEVELOPMENT.md`, `.claude/`) are never merged by the loop and **don't count** toward the 2-PR limit; a rules change can be started while 2 PRs wait.
- **Each cycle starts with a bug**; when a priority runs out, the turn carries on in the next one.
- **Spec's four outcomes:** ready, parked, **close?** (evidence posted, `needs-decision`) and **analysis**.
- **Analysis chores go to a new `analyst` agent** (`.claude/agents/analyst.md`): synthetic or local data only, never production, no paid calls, writes only in `docs/analysis/`. It writes the **full analysis** (question, data, method, tables and figures, results, limits, how to rerun it), not only a summary, and opens a draft PR that waits for Yotam to read and merge. The loop never merges it. It doesn't count toward the 2-PR limit, and it skips QA and the reviewer: Yotam reviews it, including the analyst's script (decided, PR #287 a). Yotam: "in analysis I want to see the actual analysis and not only summary."
- **No separate chore agent:** chores that change code or docs stay with the developer, because they need the same tests, checks and review as any PR, and one more agent would repeat the developer's file.
- **When possible, ask before building** (how "when possible" is read, decided, PR #287 b): questions about *what* to build are asked at the spec check, before the developer starts; questions about *how* to build a flagged area still go under "Needs your OK" with the plan built. While 2 PRs wait, spec and QA still prepare the tasks that need Yotam's OK and list their questions in the report, but the developer doesn't start them.
- **A PR that will wait for Yotam's answers** skips the branch update and the full check; they run once, after he answers.
- **Yotam's setup steps and exit checks** (now #270) are picked like any chore of their priority (item 10: "then pick it up"). The developer does what an agent can, and lists the steps only Yotam can do (production settings, dashboards, tags, anything that needs his accounts) in the PR and in the cycle report.
- **#190** (the first token analysis) stays open, linked to #291 (P1), which rebuilds the full token-usage report; the cycle doesn't ask "close?" on it (decided, PR #287 c).
- **The release agent's tidy-up issues** (#129, #130, #152) may also be built by the loop's chore turn.
- **A named agent missing from a session** is run as a general-purpose agent told to follow its file; the cycle report says so, and suggests a new agent for any job a general-purpose agent did that no named agent covers.

## Consequences
- `docs/DEVELOPMENT.md` §1 rule 2, the labels table, §4 ("Roles", "What gets worked on, in order", "Chores that aren't code", "Limits", "When the tests run") and §5, `.claude/commands/agent-cycle.md` (steps 1, 4, 5.1, 5.2, 5.6, 6, 7), `.claude/agents/spec.md`, `developer.md`, `release.md` and the new `analyst.md`, `CLAUDE.md` and `docs/BACKLOG.md` follow this.
- The 2-PR count is no longer just "every PR labelled `ready-for-yotam`": the orchestrator leaves out rules PRs and analysis PRs (it checks their files).
- Rules and analysis PRs can pile up without slowing the loop; the cycle report lists them every time.
- Rule 5 narrows [0002](0002-agents-plan-and-build.md) for questions about what to build; flagged areas are still planned and built with "Needs your OK".

## When to revisit
If rules or analysis PRs wait for weeks, if the analyst's write-ups are too long or too short to be useful, or if general-purpose stand-ins keep showing up in the reports for the same job.
