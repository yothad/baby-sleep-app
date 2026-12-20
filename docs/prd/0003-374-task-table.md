# 0003: Task table

- **Issue:** #374 · **Milestone:** none yet: a tool for running the project, not part of the phone app (open question 4; Yotam sets it)
- **Status:** draft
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
Each line becomes a browser test in which the page talks to a **simulated GitHub** (fixed issues, milestones and tags), never the real one. They are written for the recommended options in "Open questions"; an answer that differs changes the lines marked (Q*n*).

**The table**
- **Given** open issues, closed issues and pull requests, **when** the page opens with no token, **then** there is one row per issue and none per pull request, with the columns #, Task, Type, Milestone, Priority, This dev cycle, This release, Status; the task name links to the issue on GitHub; the dropdowns are disabled; and no request carries a token.
- **Given** more than 100 open issues, **then** all of them are shown.
- **Given** a milestone titled "Milestone 1: our family and a few friends", **then** it is shown as "1: our family and a few friends" in the row and in the filter; a title in another form gets GitHub's milestone number in front.
- **Given** an issue with the label `bug` (or `feature`), **then** its type is bug (feature). **Given** neither label, **then** the type comes from the title: "docs: …" docs, "refactor(x): …" refactor, "test: …" test, "ci: …" ci, "chore: …" chore, a title that starts with "Analysis" analysis, anything else chore; a leading "[S3] " is ignored. (Q6)
- **Given** a task's title or label contains HTML (for example `<img onerror=…>`), **then** it is shown as text and nothing runs.

**This dev cycle** (calculated from DEVELOPMENT.md §4, "What gets worked on, in order") (Q1)
- **Given** an open issue in the current milestone (the open one with the lowest number) with P1, P2 or P3 and none of `needs-triage`, `needs-decision`, `needs-spec`, `backlog`, `track:chatbot`, **then** it shows **Yes**.
- **Given** an open issue that breaks one of these, **then** it shows **No** with the reason under it: "no milestone", "not the current milestone", "no priority", "waiting for triage", "waiting for your decision", "needs a spec (PRD)", "backlog", "chatbot: yours, not the agents'".
- **Given** an open `S1` issue with `needs-triage` and no priority, **then** it shows **Yes** with "S1: fixed immediately".
- **Given** a closed issue, **then** it shows **No**.

**This release** (calculated) (Q1)
- **Given** an issue closed as completed after the newest `vX.Y.Z` tag, **then** it is in the table with Status "Done" and This release **Yes**. **Given** an open issue, **then** **No**.
- **Given** an issue closed before that tag, or closed as "not planned", **then** it is not in the table.
- **Given** no `vX.Y.Z` tag, **then** only open issues are shown and every row says **No**.

**Filters and order**
- **Given** the table, **then** there is a filter under every column header: a search box under Task (it also matches "#374" and label names) and a list with "All" under each of the others.
- **Given** two or more filters are set, **then** only rows that match all of them are shown and the top line says "Showing 7 of 112 tasks"; **given** nothing matches, "No tasks match these filters."; "Clear filters" shows everything again.
- **Given** a click on a column header, **then** the rows are sorted by that column; a second click reverses the order. With no click: open tasks first, "this dev cycle: yes" on top, then by milestone, priority and newest.
- **Given** filters are set, **when** I change a task or press Reload, **then** the filters stay as they were.

**Changing a task** (needs a token)
- **Given** a saved token, **when** I choose another milestone in a row, **then** GitHub gets one change for that issue with that milestone, the row shows it, and This dev cycle is recalculated without a reload; "— none —" removes the milestone.
- **Given** a task with P1, **when** I choose P2, **then** the issue ends with the label `P2` and without `P1`; "— none —" removes every priority label. No other label changes. (Q3)
- **Given** a task with `needs-triage`, **when** I press "Mark as triaged", **then** only that label is removed. Choosing a priority does not remove it. (Q3)
- **Given** GitHub refuses a change (wrong or expired token, no permission, no connection), **then** a message says "#374 was not changed" and why, and the row shows what the issue has on GitHub.
- **Given** a closed task, or no token, **then** its dropdowns are disabled.

**Token and limits**
- **Given** I save a token, **then** it is stored in this browser only and sent only to `api.github.com`; "Forget token" removes it; the page loads nothing (scripts, fonts, images) from any other address.
- **Given** GitHub's hourly limit for reading without a token (60 requests) is used up, **then** the page says so in plain words and suggests adding a token or waiting.

## Not in this feature
- Creating, closing, renaming or commenting on issues; changing the type or other labels (`bug`, `backlog`, `needs-decision`, …). Those stay on GitHub.
- Pull requests, and the order of tasks inside a priority (`docs/BACKLOG.md`, "Do first"): the page neither reads nor changes them. So "This dev cycle: Yes" means "the agents **may** build it next", not "they will": the queue's order, a dependency that isn't merged, and the limit of 2 PRs waiting for Yotam also decide.
- Tasks closed before the last release, and Track B's learning-plan modules.
- A sign-in, a server, a database, charts, saved views, more than one repository.
- Any change to the agents' rules: the agents keep reading labels and milestones, as today.

## Screens and wording
One screen. **This is a desktop tool in English only**: the rules "English and Hebrew together" and "360 px first" (DEVELOPMENT.md §1 rule 6) are about the phone app, and this page is not in the app and no family sees it (open question 5). On a narrow screen the table scrolls sideways inside its frame.

- Top line: "Tasks", the summary ("Showing 7 of 112 tasks · 41 open · current milestone 1: our family and a few friends · 9 planned for this dev cycle · 12 finished since v0.3.0"), "View only" / "Editing on", and the buttons "GitHub token…", "Clear filters", "Reload".
- A fold-out "What the two yes/no columns mean" with the rules in two sentences each.
- The table: the eight columns, a filter under each header, Yes / No as coloured pills, the reason for a No under the pill.
- The token window: what the token is for, a link to GitHub's page for making one (fine-grained, this repository only, "Issues: Read and write"), "Save", "Cancel", "Forget token".

## Data and privacy
- Nothing is stored by the project: no server, no database. The page reads issues, milestones and tags of a public repository; no family data is involved.
- The only secret is Yotam's GitHub token, kept in his browser (`localStorage`). With the narrowest token (this repository, Issues read and write) the worst someone holding it could do is edit, label or close issues; it can't touch code, settings or the app's data. The token window says to make exactly that token.
- If the page is hosted on GitHub Pages, the browser shares that storage with any other page under `yothad.github.io`; the plan for that slice says how the token is kept apart or accepts it with a reason (a security and privacy review reads that PR).

## Slices
One PR each; each works on its own.
1. **The table as a file, tested.** `tools/tasks.html` from `claude/task-board` with the recommended options (calculated yes/no columns, "Mark as triaged" as its own step, English, opened as a local file), plus the browser tests for every criterion above against a simulated GitHub, the fixes those tests bring up, and a short "Task table" section in `docs/SETUP.md`: how to open it and how to make the token. The PR's "How to try it" asks Yotam to change one real issue and change it back, because agents never use a real token.
2. **A link that opens from any device** (after question 2): the page served by GitHub Pages or the option Yotam chooses. The PR says exactly what Yotam switches on in the repository settings; agents don't.
3. **Only if the answers ask for it,** one PR per answer: switches set by hand for the two yes/no columns (new labels, question 1); a `ui` type (question 6); a priority that also marks the task as triaged (question 3).

## Open questions
Each with the recommended option. Yotam answers on the PRD's PR.
1. **Are "This dev cycle" and "This release" calculated, or set by hand?** Recommended: **calculated**, as in the first version. The agents choose their work from the milestone, the priority and the labels, so a calculated Yes is what will really happen, and you still control it: give a task the current milestone and a priority, mark it as triaged, and it turns to Yes. A switch set by hand would be new labels the agents don't read, so it could say Yes while the agents skip the task, unless their rules change too (a larger change, and yours to merge). The price of calculating: "This release" is only Yes once a task is finished; an open task you hope to ship this week shows No. Alternative: hand-set labels (for example `this-cycle`, `this-release`), either for both columns or only for "This release".
2. **Where does the page live?** Recommended: **start as a file you open on your computer** (slice 1, works today, nothing to set up), then **GitHub Pages** (free for a public repository) so one link opens it on any device; you switch Pages on once in the repository settings. Alternatives: keep it a local file only; or serve it from the staging app (it would then ship inside the phone app and wait for Render's free plan to wake up). Not recommended: third-party "preview this HTML" sites, because your token would be typed into a page on someone else's address.
3. **Should choosing a priority also remove `needs-triage`?** Recommended: **no, keep "Mark as triaged" a separate click.** A priorities session gives a priority only to an issue that has a "Done when", and removing `needs-triage` is what lets the agents start; one slip in a dropdown shouldn't start a build. The row already says "No: waiting for triage" with the link beside it. Alternative: remove it automatically once the task has both a milestone and a priority (one click fewer per task).
4. **Does this get a milestone?** Recommended: **no milestone**: it serves none of the roadmap's goals, and you build it with Claude in a session, as now. By the rules the agent loop then never picks up its slices. Alternative: Milestone 1 with P3, so the loop builds the slices after the app work (it adds tasks to Milestone 1 that its exit criteria don't need).
5. **English only, desktop first: OK?** Recommended: **yes**, with one line in the page's own section of `docs/SETUP.md` saying the Hebrew and 360 px rules don't apply to `tools/`. Alternative: also make it comfortable on a phone (cards instead of a table under about 700 px), as a later slice.
6. **The `ui` type you listed.** No label or title prefix marks a UI task today, and a UI task is also a bug or a feature. Recommended: **leave it out for now**; the types are bug, feature, docs, refactor, test, ci, analysis, chore. Alternative: a new label `ui`, shown as a second tag next to the type and offered in the Type filter (someone has to add it to issues from then on).

## How we'll know it worked
- Yotam runs the next two priorities sessions from this page instead of the Issues list, and changes milestones and priorities there.
- For three agent cycles, every task the cycle built showed "This dev cycle: Yes" beforehand; a miss means a rule on the page is wrong or DEVELOPMENT.md §4 changed without it.
- No issue ends up with two priority labels or a milestone Yotam didn't choose.

## Change log
- 20 Dec 2026: draft, from Yotam's request and the first version on `claude/task-board`.
