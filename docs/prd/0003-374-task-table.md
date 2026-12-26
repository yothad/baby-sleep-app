# 0003: Task table

- **Issue:** #374 · **Milestone:** Milestone 1: our family and a few friends ([ROADMAP](../product/ROADMAP.md)); a tool for running the project, not part of the phone app
- **Status:** approved (questions answered by Yotam on 20 Dec 2026) and built
- **Flagged areas** (DEVELOPMENT.md §2): an outside service (GitHub's API, with a GitHub token kept in the browser). If the page is hosted (open question 2): deploy settings, which only Yotam changes.
- **Starting point:** `tools/tasks.html` on the branch `claude/task-board`, a first version that isn't tested or documented yet.

## Problem
Yotam runs the project from the GitHub Issues list and `docs/BACKLOG.md`. Neither shows, side by side, an issue's milestone, its priority and whether the agents will build it next, so answering "what is planned, and what did I forget to triage?" means opening issues one by one. Changing a milestone or a priority takes several clicks per issue. Yotam asked for one screen with a table he can filter, where he sets the milestone and the priority directly. He was offered Grafana and GitHub Projects instead and chose a plain HTML page.

## User stories
- As the **owner**, I want every task in one table (name, type, milestone, priority, planned for this dev cycle, planned for this release), so that I see the state of the project on one screen.
- As the **owner**, I want to filter on every column and combine the filters, so that I can ask "open bugs in Milestone 1 with no priority" in a few clicks.
- As the **owner**, I want to choose a task's milestone (shown as number and name) and its priority from a dropdown, so that triage takes one click per choice.
- As the **owner**, I want to see why a task is not planned for this dev cycle, so that I know what to change to get it built.

## Acceptance criteria
Each line becomes a browser test in which the page talks to a **simulated GitHub** (fixed issues, milestones and tags), never the real one. They follow Yotam's answers in "Questions and answers"; (Q*n*) marks the lines an answer decided.

**The table**
- **Given** open issues, closed issues and pull requests, **when** the page opens with no token, **then** there is one row per issue and none per pull request, with the columns #, Task, Type, Milestone, Priority, This dev cycle, This release, Status, Created, Closed; the task name links to the issue on GitHub; the dropdowns are disabled; and no request carries a token.
- **Given** more than 100 open issues, **then** all of them are shown.
- **Given** a milestone titled "Milestone 1: our family and a few friends", **then** it is shown as "1: our family and a few friends" in the row and in the filter; a title in another form gets GitHub's milestone number in front.
- **Given** an issue with the label `ui`, or a title that starts with "ui: …" or "ui(x): …", **then** its type is ui (the label wins over `bug` and `feature`). **Given** an issue with the label `bug` (or `feature`), **then** its type is bug (feature). **Given** none of these, **then** the type comes from the title: "docs: …" docs, "refactor(x): …" refactor, "test: …" test, "ci: …" ci, "chore: …" chore, a title that starts with "Analysis" analysis, anything else chore; a leading "[S3] " is ignored. (Q6)
- **Given** a task's title or label contains HTML (for example `<img onerror=…>`), **then** it is shown as text and nothing runs.

**This dev cycle** (calculated from DEVELOPMENT.md §4, "What gets worked on, in order") (Q1)
- **Given** an open issue in the current milestone (the open one with the lowest number) with P1, P2 or P3 and none of `needs-triage`, `needs-decision`, `needs-spec`, `backlog`, `track:chatbot`, **then** it shows **Yes**.
- **Given** an open issue that breaks one of these, **then** it shows **No** with the reason under it: "no milestone", "not the current milestone", "no priority", "waiting for triage", "waiting for your decision", "needs a spec (PRD)", "backlog", "chatbot: yours, not the agents'".
- **Given** an open `S1` issue with `needs-triage` and no priority, **then** it shows **Yes** with "S1: fixed immediately".
- **Given** a closed issue, **then** it shows **No**.

**This release** (calculated) (Q1)
- **Given** an issue closed as completed after the newest `vX.Y.Z` tag, **then** it is in the table with Status "Done" and This release **Yes**. **Given** an open issue, **then** **No**.
- **Given** an issue closed before that tag, **then** it is in the table as "Done", with This release **No**. **Given** one closed as "not planned" or as a duplicate, **then** its Status is "Not done" and This release **No**. Closed issues come after the open ones, the latest first, with the day in the Closed column, and can be filtered by Status and by Closed.
- **Given** no `vX.Y.Z` tag, **then** every row says This release **No**.

**Filters and order**
- **Given** the table, **then** there is a filter under every column header: a search box under Task (it also matches "#374" and label names) and a list with "All" under each of the others.
- **Given** two or more filters are set, **then** only rows that match all of them are shown and the top line says "Showing 7 of 112 tasks"; **given** nothing matches, "No tasks match these filters."; "Clear filters" shows everything again.
- **Given** an issue, **then** Created shows the day it was opened, on this computer's clock; the column sorts by the exact time, and its filter has "Last 7 days", "Last 30 days" and "Over 30 days".
- **Given** a click on a column header, **then** the rows are sorted by that column; a second click reverses the order. With no click: open tasks first, "this dev cycle: yes" on top, then by milestone, priority and newest.
- **Given** the Overview tab, **then** it shows the open tasks per milestone by priority and by type, with totals, and the PRDs per milestone from `docs/prd/README.md` on `dev`; a click on a task number opens the Tasks tab with exactly those tasks; **given** the PRD list can't be read, **then** only that table says so and the rest works.
- **Given** filters are set, **when** I change a task or press Reload, **then** the filters stay as they were.

**Changing a task** (needs a token)
- **Given** a saved token, **when** I choose another milestone in a row, **then** GitHub gets one change for that issue with that milestone, the row shows it, and This dev cycle is recalculated without a reload; "— none —" removes the milestone.
- **Given** a task with P1, **when** I choose P2, **then** the issue ends with the label `P2` and without `P1`; "— none —" removes every priority label. No other label changes, except `needs-triage` (next line).
- **Given** a task with `needs-triage` and a milestone, **when** I choose a priority (or it has a priority and I choose a milestone), **then** `needs-triage` is removed too: a task with a milestone and a priority is triaged. Choosing "— none —" never puts the label back. There is no separate "Mark as triaged" step. (Q3)
- **Given** GitHub refuses a change (wrong or expired token, no permission), or can't be reached before the change is sent, **then** a message says "#374 was not changed" and why, and the row shows what the issue has on GitHub. **Given** the connection drops after the change was sent, **then** the message says the page can't tell whether it was made, and to press Reload.
- **Given** a closed task, **then** its milestone and priority dropdowns are disabled; its Status still works. **Given** no token, **then** every dropdown is disabled.
- **Given** a saved token, **when** I choose another Status (Open, Done or Not done), also on a closed task, **then** GitHub gets one change for that issue: closed as completed, closed as not planned, or reopened. No label and no milestone changes. The closing day is the one GitHub answers, and the row, the counts, both yes/no columns and the Overview follow without a reload. (#513)
- **Given** the status was changed, **then** a message says so, also that the row leaves the list when the filters no longer match it, with an **Undo** until the next change. Undo puts back the exact earlier status (a duplicate is a duplicate again); a reopened task that is closed again gets a new closing day, because GitHub sets it. (#513)
- **Given** the task has another status on GitHub than the row shows, **when** I choose a status or press Undo, **then** nothing is sent, the row shows the real status and a message says so. (#513)

**Token and limits**
- **Given** I save a token, **then** it is stored in this browser only and sent only to `api.github.com`; "Forget token" removes it; the page loads nothing (scripts, fonts, images) from any other address.
- **Given** GitHub's hourly limit for reading without a token (60 requests) is used up, **then** the page says so in plain words and suggests adding a token or waiting.

## Not in this feature
- Creating, renaming or commenting on issues; changing the type or other labels (`bug`, `backlog`, `needs-decision`, …). Those stay on GitHub.
- Pull requests, and the order of tasks inside a priority (`docs/BACKLOG.md`, "Do first"): the page neither reads nor changes them. So "This dev cycle: Yes" means "the agents **may** build it next", not "they will": the queue's order, a dependency that isn't merged, and the limit of 2 PRs waiting for Yotam also decide.
- Track B's learning-plan modules.
- A sign-in, a server, a database, charts, saved views, more than one repository.
- Any change to the agents' rules: the agents keep reading labels and milestones, as today.

## Screens and wording
One screen. **This is a desktop tool in English only**: the rules "English and Hebrew together" and "360 px first" (DEVELOPMENT.md §1 rule 6) are about the phone app, and this page is not in the app and no family sees it (open question 5). On a narrow screen the table scrolls sideways inside its frame.

- Top line: "Tasks", the summary ("Showing 7 of 112 tasks · 41 open · current milestone 1: our family and a few friends · 9 planned for this dev cycle · 12 finished since v0.3.0"), "View only" / "Editing on", and the buttons "GitHub token…", "Clear filters", "Reload".
- A fold-out "What the two yes/no columns mean" with the rules in two sentences each.
- The table: the ten columns, a filter under each header, Yes / No as coloured pills, the reason for a No under the pill.
- The token window: what the token is for, a link to GitHub's page for making one (fine-grained, this repository only, "Issues: Read and write"), "Save", "Cancel", "Forget token".

## Data and privacy
- Nothing is stored by the project: no server, no database. The page reads issues, milestones and tags of a public repository; no family data is involved.
- The only secret is Yotam's GitHub token, kept in his browser (`localStorage`). With the narrowest token (this repository, Issues read and write) the worst someone holding it could do is edit, label or close issues; it can't touch code, settings or the app's data. The token window says to make exactly that token.
- If the page is hosted on GitHub Pages, the browser shares that storage with any other page under `yothad.github.io`; the plan for that slice says how the token is kept apart or accepts it with a reason (a security and privacy review reads that PR).

## Slices
One PR each; each works on its own.
1. **The table as a file, tested.** `tools/tasks.html` from `claude/task-board` with Yotam's answers (calculated yes/no columns, a priority plus a milestone marks the task as triaged, a `ui` type, English, opened as a local file), plus the browser tests for every criterion above against a simulated GitHub, the fixes those tests bring up, and a short "Task table" section in `docs/SETUP.md`: how to open it and how to make the token. The PR's "How to try it" asks Yotam to change one real issue and change it back, because agents never use a real token.
2. **A link that opens from any device** (only if Yotam asks for it; a local file is enough for now): the page served by GitHub Pages or the option Yotam chooses. The PR says exactly what Yotam switches on in the repository settings; agents don't.

## Questions and answers
Answered by Yotam on 20 Dec 2026, in a session.
1. **Are "This dev cycle" and "This release" calculated, or set by hand?** **Calculated.** The price: "This release" is only Yes once a task is finished; an open task you hope to ship this week shows No.
2. **Where does the page live?** **A file Yotam opens on his computer.** GitHub Pages stays a possible later slice.
3. **Should choosing a priority also remove `needs-triage`?** **Yes:** giving a priority is the triage. The page removes `needs-triage` once a task has both a milestone and a priority (every triaged issue has a milestone, DEVELOPMENT.md §4). A priorities session still writes a "Done when" first; the page doesn't check for one.
4. **Does this get a milestone?** **Milestone 1.**
5. **English only, desktop first?** **Yes.**
6. **The `ui` type.** Yotam: there were UI tasks before and there may be again; Claude's call. **Added:** a task is type ui when it has a label `ui` or a title that starts with "ui:". The label isn't created until a task needs it.
7. **Does a change save at once, or on a "Save" button?** **At once:** each choice goes to GitHub the moment it is made, so nothing is lost when the page is closed.
8. **The priority of #374:** **P1.**

## Open questions
None.

## How we'll know it worked
- Yotam runs the next two priorities sessions from this page instead of the Issues list, and changes milestones and priorities there.
- For three agent cycles, every task the cycle built showed "This dev cycle: Yes" beforehand; a miss means a rule on the page is wrong or DEVELOPMENT.md §4 changed without it.
- No issue ends up with two priority labels or a milestone Yotam didn't choose.

## Change log
- 26 Dec 2026: Status is a dropdown: a task can be closed as Done or Not done, or reopened, from the table (Yotam, #513); before, closing was out of scope.
- 26 Dec 2026: every closed task is in the table, with a Closed column and filter (Yotam); before, only those finished since the last release were.
- 26 Dec 2026: an Overview tab: open tasks by priority and by type, and PRDs, per milestone (Yotam).
- 20 Dec 2026: draft, from Yotam's request and the first version on `claude/task-board`.
- 20 Dec 2026: Yotam's answers: calculated columns; a local file; a priority plus a milestone marks a task as triaged (no separate step); Milestone 1; English, desktop first; a `ui` type added.
- 20 Dec 2026: changes save at once (no Save button); #374 is P1 in Milestone 1.
- 22 Dec 2026: a Created column (the day the issue was opened), with a filter (Yotam).
