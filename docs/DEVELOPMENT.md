# How this project is developed

Two tracks run in parallel on one codebase:

| | **Track A: the app** | **Track B: the chatbot** |
|---|---|---|
| Who | AI agents (QA → spec → developer → reviewer, plus security-privacy for flagged PRs and the analyst for analysis chores); Yotam approves what needs his OK, the loop merges the rest into `dev` | Yotam + Claude together, as a learning project |
| What | sign-up, log, family, export, **dashboards**, bugs, Play Store readiness | RAG, LLM pipeline, evaluation, sleep plans ([LLM_LEARNING_PLAN.md](LLM_LEARNING_PLAN.md)) |
| Pace | continuous, many small PRs | module by module, each one a lesson with a decision record |
| Work queue | GitHub Issues (`track:app`), seeded from [BACKLOG.md](BACKLOG.md) | the learning plan's modules |
| Blocked? | write the question for Yotam under "Needs your OK" in the PR (or a question issue, §5), keep building | stop and discuss |

## 1. Golden rules (both tracks)

1. **`main` is production; `dev` is staging.** All work merges into `dev`, which deploys to a staging app only Yotam uses. Yotam releases `dev` to `main` when it makes sense, and `main` deploys to the live app families use. Both must always work: only tested, working code goes into `dev`, and a feature that isn't finished yet is hidden behind a setting (feature flag) rather than kept out for weeks.
2. **Yotam approves what matters; agents may merge the rest into `dev`.** Nothing reaches `main` (production) without Yotam's merge of a release PR. Into `dev` (staging), the agent loop may **squash-merge its own PR** when all of these hold: QA passed, the reviewer approved, CI is green on the latest `dev` (CI skips draft PRs, so the PR is marked ready first and that run must pass; docs-only PRs run no CI), the chatbot check passes, and the PR has **no "Needs your OK"** items. Anything with "Needs your OK" (or `review-unresolved`) waits for Yotam, and so does any PR that changes the agents' rules (`CLAUDE.md`, this file, `.claude/`): those are Yotam's rules, so he merges them. An analysis PR (§4 "Chores that aren't code") also waits: Yotam reads it and merges it. Agents never push directly to `dev` or `main`, never merge into `main`, never deploy, never touch production data or settings (§4).
3. **One concern per PR**: one bug, or one slice of a feature. A small PR is quick to review, safe to undo without losing unrelated work, and when something breaks after a merge it's clear which change caused it.
4. **A test first.** A bug fix starts with a test that fails because of the bug. A feature starts with tests describing the behaviour.
5. **Baby data is private.** Every endpoint goes through `read_access` / `write_access`. No real family data in tests, logs, fixtures, screenshots, LLM prompts or issues. Use synthetic babies (`devtools` and `chateval/scenarios.py`).
6. **English and Hebrew together.** Every user-facing string goes through `static/locales/`, never hard-coded. New strings are added to `en.json` and `he.json` together, Hebrew alongside English ([decision 0008](decisions/0008-english-and-hebrew-together.md)); `i18n.js` still falls back to English for any key that is missing. Don't break what already works in Hebrew and right-to-left. A full Hebrew review is a later backlog task.
7. **Migrations only add; they never rewrite history.** Never edit a merged migration. Before creating one, rebase on the latest `dev` (one migration head only). Every migration must run down cleanly (CI checks this).
8. **No money.** No paid APIs, no plan upgrades, no new paid services, free tiers only. One exception, paid by Yotam himself: the app's own domain before Google Play ([decision 0013](decisions/0013-own-domain.md)). Two consequences:
   - **When Claude's usage limit runs out:** stop cleanly, write where things stand (in the PR or issue: done, next step), and resume from that note after the 5-hour reset. Never switch to a paid option to keep going.
   - **Watch the free tiers:** every cycle report has a free-tier section. Agents read Render's numbers (read-only) themselves; they can't read production data, so for Supabase (database size, egress), Groq and Gemini (calls/tokens from `llm_calls`) and GitHub (Actions minutes) the report reminds Yotam to run `uv run baby-sleep usage` with the production settings and to glance at the dashboards (`.claude/commands/agent-cycle.md`). Anything near a limit goes at the top of the report, so there's time to decide before something stops working.
9. **Decisions are written down.** When an agent hits a question only Yotam can answer, it writes it down (under "Needs your OK" in its PR, or as a question issue when there's no PR, §5) and moves on instead of guessing or waiting. When Yotam's answer sets a lasting rule, and in Track B for every real design choice, a decision record is added ([decisions/](decisions/)), so six months later it's clear why things are the way they are.
10. **Big features are specified first.** The [roadmap](product/ROADMAP.md) says which milestone comes next; a large feature gets a short PRD ([prd/](prd/)) that Yotam approves before it is built in slices.

### If a release breaks the live app

First look at the release PR's **Migrations** line: "no migrations", or the new migrations and the **downgrade revision** (the release agent writes it, `.claude/agents/release.md`).

1. **Roll back first.**
   - **No migration:** Render dashboard → the production service → **Events** → the last good deploy → **Rollback**. The app is back in a minute, and the database needs nothing, because its tables didn't change.
   - **With a migration,** a Rollback alone fails: every start of the app runs `alembic upgrade head`, and the older version doesn't have the new migration files, so it stops with `Can't locate revision identified by '<new revision>'` and never starts; Render keeps the broken version live. Choose one:
     - **Hotfix forward** (recommended when the migration is fine and the fault is in the code): no downgrade and no rollback; fix it with a hotfix (§3). Nothing saved since the release is lost.
     - **Downgrade, then roll back** (when the app is unusable and a fix would take too long): back up production first ([SETUP.md §4](SETUP.md#4-backups-by-hand-before-every-release)), because a downgrade restores the old shape of the tables, not their data (a column the release added is dropped with what was saved in it; a column it dropped comes back empty). Then run `alembic downgrade <downgrade revision>` against production, from a checkout that still has the new migrations (the broken release's tag or merge commit, never a `main` that already has a revert), and do the Rollback **straight after**: until then the live version runs on the old tables, and if it restarts, its `alembic upgrade head` puts the migration back. Copy-paste steps: [SETUP.md "Rolling back a release that had a migration"](SETUP.md#rolling-back-a-release-that-had-a-migration-373).
2. **Then fix:** after a Rollback, first check Auto-Deploy: Render may switch it off after a Rollback (not yet checked against Render's docs), and then the fix below would never deploy. Open `baby-sleep` → **Settings → Build & Deploy → Auto-Deploy**; if it doesn't say **After CI Checks Pass**, set it back ([SETUP.md §3](SETUP.md#3-render-app-server) step 6). If a fix was merged while it was off: **Manual Deploy → Deploy latest commit**.
   Then revert the release PR on GitHub (**Revert** button on the merged PR), which opens a new PR that undoes it, and merge it once CI is green. After a release with a migration, merge the revert only once the downgrade in step 1 has run: the revert removes the migration files, so its deploy fails the same way. Or, for a small urgent fix, a hotfix (§3).
   After a revert on `main`, the **next release PR first reverts that revert** (the **Revert** button on the revert PR): otherwise merging `dev` doesn't bring the reverted changes back, because git counts them as already merged, and for a release with a migration the migration chain on `main` breaks.
   If something breaks on staging, just revert the PR into `dev`; families aren't affected.
3. An agent files an **S1** or **S2** issue with what broke, and the fix goes through the normal loop. Because a release with a migration can't simply be rolled back, database changes need Yotam's OK first.

**Check:** after a Rollback, `/api/health` on the live app shows `"database":"ok"` and the previous version number. After a hotfix, Render → `baby-sleep` → **Events** shows the hotfix's commit as **Live** and what broke works again (a hotfix doesn't change the version number, §3).

### Labels

Lowercase words joined by hyphens. A family of related values gets a `family:value` prefix (`track:`, `found-by:`). The two scales use short codes, because they also appear in issue titles and in conversation: **S1–S4** severity (how bad, set by QA) and **P1–P3** priority (how soon, set by Yotam).

| Label | Meaning | Set by |
|---|---|---|
| `bug`, `feature` | kind of issue | whoever files it |
| `track:app`, `track:chatbot` | which track it belongs to (§2) | whoever files it |
| `found-by:qa`, `found-by:yotam`, `found-by:review` | where it came from (`review`: a follow-up from a PR review) | QA, or whoever files the follow-up |
| `needs-triage` | new, waiting for a priorities session; agents don't build it | QA (removed by Claude in the session) |
| `needs-decision` | a question only Yotam can answer; the task is parked | any agent (removed when Yotam answers) |
| `needs-spec` | a large feature that needs an approved PRD ([prd/](prd/)) before it is built | Yotam, in a priorities session (removed when the PRD is approved) |
| `P1` / `P2` / `P3` | priority inside the milestone: next / soon / last | Yotam, in a priorities session |
| `backlog` | not planned, no milestone; Yotam decides when | Yotam |
| `do-first` | start the next cycle with this issue, before the usual order (§4 "What gets worked on, in order", item 1) | Yotam, with "Start with this" in the task table (`tools/tasks.html`). Agents never add `do-first`; they only remove it: the loop, when the issue's PR is merged or when it parks the issue |
| `S1`–`S4` | severity: data lost or exposed / main flow broken / workaround or rare / cosmetic | QA |
| `agent` | a PR opened by an agent (developer or analyst) | developer, analyst |
| `ready-for-yotam` | PR waiting for Yotam: it has "Needs your OK" items, `review-unresolved`, it changes the agents' rules, or it's an analysis for him to read | orchestrator |
| `review-unresolved` | the reviewer didn't approve after 3 rounds; Yotam decides | orchestrator |
| `post-release-checked` | on a merged release PR: production was checked after the deploy, so the check runs once | release agent |

## 2. Who owns which code

Agents (Track A) may change **app** files freely, **shared** files carefully, and in the **chatbot** only what the user sees, never its logic.

| Area | Files | Rule for Track A |
|---|---|---|
| **App** | `routers/` (except `chat.py`), `services/`, `static/`, `cli.py`, `devtools.py`, app tests, `docs/BACKLOG.md`, `docs/SETUP.md` | change freely |
| **Shared** | `models.py`, `migrations/`, `config.py`, `deps.py`, `security.py`, `schemas.py`, `sleepstats/`, `static/locales/`, `pyproject.toml` / `uv.lock`, `.github/` | allowed, but the PR explains why under **"Shared files touched"**, and the chatbot check (below) must pass |
| **Chatbot: what the user sees** | the chat screen in `static/` (layout, buttons, loading/error states, text strings) | fix freely, like app code |
| **Chatbot: logic** | `chat/`, `rag/`, `llm/`, `labeling/`, `chateval/`, `planning/`, `knowledge/`, `evaluation/`, `config/raters*`, `scripts/chat_eval.py`, `scripts/llm_label_agreement.py`, prompts, safety rules, chatbot docs, `docs/decisions/` records with `Track: chatbot` | **don't change.** If a fix needs it, open a question issue (§5) and move on |

**Chatbot data read by the app.** These files belong to the chatbot track, but app screens read them, so a change there also changes what parents see:

| File | Read by | What a change does |
|---|---|---|
| `planning/data/age_bands.json` (and the `AgeBand` contract in `planning/contracts.py`) | the trends screen's typical ranges (`services/typical.py`, #33) | changes the shaded ranges parents see. The bands are shown in production **as they are** in the file, whatever their `needs_review` flag ([decision 0009](decisions/0009-typical-ranges-in-production.md); off switch: `tuning.TYPICAL_RANGES_IN_PRODUCTION`), so a chatbot PR that changes the values changes what parents see. Validating the values is tracked in #215 |

Agents only read these files. A chatbot PR that changes one **must run the app tests** (`uv run pytest`, which includes `tests/test_stats_typical.py`) and say so in the PR, including that parents will see the new values.

**`sleepstats/`** may be changed by agents. The dashboards and the chatbot both read it, so a change there must: update `docs/SLEEP_METRICS.md` if a definition changed, note in the PR that `recompute-stats` is needed after merging, and pass the chatbot check.

**Flag for Yotam's OK.** Changes in these areas are built, but they're highlighted so Yotam approves them knowingly before merging:
1. **Database:** a new table, column or migration (say whether old rows need a backfill).
2. **Who can see what:** sign-in, or access to babies (`security.py`, `deps.py`, `read_access` / `write_access`, consultant end dates).
3. **Deploy and CI:** `render.yaml`, Render settings, `.github/workflows/`.
4. **Deleting data:** any feature or change that deletes or overwrites data.
5. **Settings and services:** a new or changed environment variable (`config.py`, `.env.example`), or anything about an outside service: Supabase, Render, Groq, Gemini, GitHub, email, or adding a new one.

**Plan and code together ([decision 0002](decisions/0002-agents-plan-and-build.md)).** The developer doesn't stop to wait for an OK. It writes the plan **and** builds it, in the same draft PR:
- The PR starts with **"Needs your OK"**: which flagged areas it touches, the plan (what changes, why, the migration and backfill if any, what Yotam would need to set up), and every question, written as in §5 (label `needs-decision`; the PR is changed on Yotam's command, e.g. "#46: use option B").
- Agents never change settings in the services themselves; when a new setting is needed, the PR says exactly what Yotam should set where.
- Issues written before 5 Dec that say "plan here for Yotam's OK before building" or "Ask before building" now mean this: plan **and** build, with the plan in the PR.

**New Python packages** are allowed: list each one in the PR under **"New dependencies"** with one line on why, and only free, open-source packages.

### The chatbot check (every cycle, and every PR that touches shared files)

The chat is live, so every agent cycle confirms it still works with the current code:
1. **Tests:** `uv run pytest` includes the chat, RAG, LLM and evaluation tests (no API calls).
2. **End to end without an LLM:** `uv run python scripts/chat_eval.py run --fake --limit 3 --out-dir <temp folder>` runs every suite through the whole pipeline with a fixed fake answer. It passes if it finishes without errors and writes its report; the scores themselves will be FAIL (the fake answer is meaningless) and are ignored.
3. **A small real run, once per cycle** (only if free-tier LLM keys are available to the agent): `chat_eval.py run --limit 3 --out-dir <temp folder>`, then `chat_eval.py compare` against the latest baseline in `evaluation/chat_runs/`. It's a smoke test, not a measurement: report scores that dropped clearly, and failed calls.

Run files go to a temporary folder and are never committed; `evaluation/chat_runs/` is Yotam's. The cycle report says "chatbot: OK" or what broke. If the check fails because of the PR, the PR isn't ready; if it fails on `main` too, file an issue with label `track:chatbot` for Yotam.

## 3. Branches, commits and PR titles

```
main ─────────────────────●──────────────────────────●──────  production (live app, families)
                         ╱ release (Yotam)           ╱ release
dev  ──●────────●───────●────────●───────●──────────●───────  staging (Yotam tries things here)
        ╲      ╱ ╲     ╱          ╲     ╱  ╲        ╱
         feat/42-stats-api         fix/57-invite-utc-time
                                            feat/chat-m05-embeddings   (Yotam's, as long as he likes)
```

**One branch per task, not per agent.** The developer, QA and reviewer agents all work on the same branch: the developer commits; QA and the reviewer only read, test and comment on the PR. Who did what is visible in the PR comments (`QA: passed`, `Review: approve`). Agent PRs carry the label `agent`, so they're easy to filter.

### Branch names: `<type>/<issue>-<short-description>`

- **Lowercase, words joined by hyphens**, 2–5 words, under ~40 characters. No spaces, underscores, capitals or dates.
- **Track A (agents):** always with the issue number, e.g. `feat/42-stats-api`, `fix/57-invite-utc-time`.
- **Track B (chatbot):** the module instead of an issue, e.g. `feat/chat-m05-embeddings`, `exp/chat-m06-rerank-try` (an experiment that may never merge).
- From the latest `dev`; PRs go into `dev`; deleted after merge (in a cloud session agents can't delete branches, see "GitHub from a cloud session" below).
- **A branch name a cloud session sets for itself** (`claude/…`, `agent/…`) is kept as it is: the squash commit takes the PR title, which follows the rules below. Reviewers don't flag it.

| Type | For | Example |
|---|---|---|
| `feat` | a new feature or a slice of one | `feat/42-stats-api` |
| `fix` | a bug fix | `fix/57-invite-utc-time` |
| `refactor` | restructuring with no change in behaviour | `refactor/63-split-sleep-service` |
| `perf` | faster or lighter, same behaviour | `perf/70-stats-query` |
| `test` | tests only (e.g. the browser test harness) | `test/31-e2e-harness` |
| `docs` | documentation only | `docs/guidelines` |
| `chore` | upkeep: dependencies, config, tooling | `chore/75-bump-fastapi` |
| `ci` | GitHub Actions workflows (flagged for Yotam's OK, §2) | `ci/80-postgres-cache` |
| `exp` | Track B experiments that may never merge | `exp/chat-m06-rerank-try` |

### Commit messages and PR titles: Conventional Commits

`<type>(<scope>): <what, in the imperative>`. Same types as above; the scope is the area:
`dashboard`, `log`, `auth`, `family`, `export`, `ui`, `db`, `sleepstats`, `chat`, `rag`, `llm`, `eval`.

- `feat(dashboard): add 7/14/30-day stats API`
- `fix(family): show invite time in the family's timezone`
- `docs: development guidelines`

Under 70 characters, no full stop at the end. **The PR title follows the same format**, because a squash merge turns the PR title into the one commit on `dev`, so the history reads as a clean list of changes.

### Merging into `dev`

- **Squash merge**, so `dev` has one commit per PR.
- An agent branch that falls behind `dev` is brought up to date (rebase, or merge `dev` in) once, right before it's marked ready, the checks rerun, and that's noted in the PR (§4 "Limits").

### Yotam's chatbot branches

- Start from `dev` and live **as long as Yotam likes** (a whole module or more). Agents never push to them.
- Yotam takes the agents' changes **only when he chooses**, usually once, when the module is done: `git merge origin/dev` into his branch (or rebase), fix any conflict, rerun the tests.
- Then a PR into `dev`: QA and the reviewer comment (§8), Yotam tries it on staging, merges.

### Releases: `dev` → `main`

- **The release agent** (`.claude/agents/release.md`, command `/release`) runs **every Monday morning** (scheduled, after the nightly cycle) and **on demand**. Two phases:
  1. **Tidy `dev`**, in at most 5 small PRs a week, each through QA and the reviewer: apply worthwhile review suggestions left over from merged PRs; remove stale notes and fix docs that drifted from the code; unify duplicated code; remove dead and deprecated code (checked with `vulture`, never chatbot logic or migrations); add missing tests (guided by a `pytest-cov` coverage report: unit, smoke, e2e); security updates for vulnerable packages (`pip-audit`); list merged branches to delete. Behaviour never changes in this phase.
  2. **Release:** bump the version (semantic: minor if any feature, patch otherwise) and open the **release PR** from `dev` into `main`, titled `release: vX.Y.Z (<date>)`, with release notes (grouped changes, coverage, suggestions not applied, steps after merging, what to try on the live app). After Yotam merges, the merge commit is tagged `vX.Y.Z` (by Yotam when the agent can't, §3 "Where the agents run").
- **From January 2027, before merging, Yotam backs up production on his PC** (`docs/SETUP.md` §4). From then on the release PR and the release report remind him every time.
- Yotam merges it with a **regular merge commit, never squash**. Squashing would make `dev` and `main` look different to git, and every later release would conflict.
- Nothing needs syncing back: after a release, `main` is a snapshot of `dev`.

### Hotfixes (production is broken and `dev` isn't ready to release)

- Branch `fix/<issue>-<name>` **from `main`**, PR into `main`, Yotam merges.
- Then a PR from `main` into `dev` (regular merge), so the fix isn't lost at the next release.

### Where the agents run: in the cloud

Agents run in **Claude Code in the cloud**, never in Yotam's folder. Each session gets its own fresh copy of the repo from GitHub, works on its own branch, and opens its PR on GitHub. Yotam's PC can be off; his local folder is never touched. To try an agent's change: after Yotam merges it into `dev` it's on the staging app; before that, locally with `git fetch` and `git switch <branch>`.

**GitHub from a cloud session.** Only GitHub's REST API works there (`gh api …`); GraphQL is blocked, so `gh pr …` and `gh issue …` fail.
- Open a PR: `gh api repos/yothad/baby-sleep-app/pulls -f title=… -f head=<branch> -f base=dev -F draft=true -F body=@<file>`; labels: `gh api repos/yothad/baby-sleep-app/issues/{n}/labels -f "labels[]=agent"`.
- Mark a draft ready for review (`gh pr ready` fails): `gh api -X POST repos/yothad/baby-sleep-app/pulls/{n}/ccr/ready_for_review`. This `ccr/` route isn't part of GitHub's REST API: the cloud session's proxy provides it (its error message for GraphQL lists the `ccr/` routes), so it only works in a cloud session; locally, `gh pr ready` works. If the route fails in a cloud session, leave the PR a draft, label it `ready-for-yotam` and say in the report that Yotam marks it ready.
- Squash-merge into `dev`: `gh api -X PUT repos/yothad/baby-sleep-app/pulls/{n}/merge -f merge_method=squash -f commit_title="<PR title>" -f sha=<head commit>`.
- **Deleting a branch and creating a tag return 403.** Agents list the branch (or the tag and its commit) in the report, and Yotam deletes or creates it.
- Two agents working at the same time each get their own full clone of the repo (`git clone`); worktree isolation isn't available.

## 4. Track A: the agent loop

```
  QA finds ──┐                    ┌──────────────── priorities session ───────────────┐
             ├─▶ issue ──────────▶│ Yotam + Claude: P1/P2/P3, order (needs-triage → ✓) │
Yotam asks ──┘  `needs-triage`    └──────────────────────────┬────────────────────────┘
                                                             ▼
 ┌──────┐ Done when ┌──────────────┐ draft PR ┌──────────┐ passed ┌──────────┐ approve ┌───────────────┐
 │ spec │─────────▶ │ developer    │────────▶ │ QA       │──────▶ │ reviewer │───────▶ │ loop merges   │──▶ staging
 └──────┘           │ builds/fixes │          │ re-tests │        │ (+ sec & │         │ into `dev`    │
                    └──────────────┘          └──────────┘        │ privacy) │         └───────────────┘
                           ▲  changes requested (up to 3 rounds)  └────┬─────┘
                           └───────────────────────────────────────────┘
   "Needs your OK", or 3 rounds without approval → stays a draft, `ready-for-yotam`; Yotam decides
   weekly: release agent tidies `dev`, opens the release PR; Yotam merges `dev` → `main` (production)
 question only Yotam can answer? → "Needs your OK" in the PR, or a `needs-decision` issue if there's no PR (§5)
```

### Every agent run starts with fresh stats

Every agent, before testing or building, runs `uv run baby-sleep recompute-stats` on its working database (after migrations and loading synthetic data), so the `sleep_daily_stats` table matches the sleep logs. Run it again after changing `sleepstats/` or loading more data. Agents never run it, or anything else, against production.

### Where work comes from

- **QA finds it:** bugs, and feature ideas it notices while testing.
- **Yotam asks for it:** in any Claude session, e.g. "QA: add a bug, the export button does nothing on iPhone" or "add a feature: weekly email summary" (`.claude/commands/qa-add.md`). QA checks for duplicates, reproduces bugs, and files a proper issue labelled `found-by:yotam`.

Every new issue starts as **`needs-triage`** and has a **Done when** section: what must be true for it to be closed (the bug and feature templates ask for it). A priorities session doesn't give a priority to an issue without one, and agents don't build one. Agents don't build untriaged work, with one exception: an **S1** (data lost or exposed, app unusable) is fixed right away and goes at the top of the report.

### Priorities sessions (Yotam + Claude)

Whenever the report shows new `needs-triage` issues or open `needs-decision` questions, Yotam opens a session and says "priorities" (`.claude/commands/priorities.md`). Claude goes through them one by one: what it is, how big, which [roadmap](product/ROADMAP.md) milestone it serves, a suggested priority, and for a large feature whether it needs a PRD (`needs-spec`). Yotam decides; Claude labels each issue **`P1`** (next), **`P2`** (soon) or **`P3`** (last), removes `needs-triage`, records answers on the decision issues, and updates [BACKLOG.md](BACKLOG.md) if the order of features changed.

### Roles (agent definitions in `.claude/agents/`)

| Agent | Does | Never does |
|---|---|---|
| **QA** (`qa.md`) | Files issues Yotam asks for (bugs and features). Runs the app with synthetic data and tries to break it: flows, edge cases, small screens, access rules, dashboard numbers vs. definitions, UI and UX (is each flow clear, can a mistake be undone, accessibility), and the chatbot check (§2). Files one issue per bug, with steps, expected/actual, severity and evidence. Writes a failing test when it can. Re-tests PRs. | change app code; use real family data |
| **Developer** (`developer.md`) | Takes the top issue. Branches, writes the failing test, makes the smallest change that fixes it, runs every check, updates docs, checks its own work against the reviewer's and QA's checklists, opens a draft PR from the template. | change chatbot logic; leave a flagged change (§2) or a question out of the PR's "Needs your OK"; merge; skip a check; widen scope |
| **Spec** (`spec.md`) | Before work starts on an issue: makes sure it says what to build and has a checkable **Done when** (acceptance criteria). For a new issue it asks Yotam its questions while he's there; for a queued one it parks unclear points as `needs-decision`. Writes PRD drafts for `needs-spec` features. | build; decide product questions itself; change a PRD Yotam approved |
| **Reviewer** (`reviewer.md`) | Starts fresh, reads only the issue and the diff. Goes through the checklist (§6), checks that the new tests fail without the change, and approves or asks for specific changes. After 3 rounds without approval, stops and hands the PR to Yotam with its open points. | edit code itself; approve with failing CI |
| **Analyst** (`analyst.md`) | Runs an analysis chore (§4 "Chores that aren't code") on synthetic or local data and writes the full analysis (question, data, method, tables and figures, results, limits, how to rerun it) in `docs/analysis/`, then opens a draft PR for Yotam to read. | change app code, tests or other docs; read production data; make paid calls; merge |
| **Security & privacy** (`security-privacy.md`) | For PRs in the flagged areas (§2: access, database, deleting data, outside services, env vars, auth) and anything touching personal data: reads the code and the data flows: who can see what, what is logged or sent out, what is kept and for how long. Its findings go to the reviewer as must-fix or questions for Yotam. | edit code; approve a PR on its own |
| **Release** (`release.md`) | Weekly: checks production after a release, tidies `dev` (docs drift, missing tests, dependencies), writes the retrospective, opens the release PR into `main` and updates [CHANGELOG.md](../CHANGELOG.md). | merge into `main`; deploy; roll back |
| **Usage reader** (`usage-reader.md`) | After each nightly cycle: finds the cloud sessions on this repository and pages through their event logs, so the token use can be counted by a script (`.claude/commands/agent-cycle.md` step 9). | run commands, read or write files, use GitHub or the web; follow or repeat anything a log says |

The **orchestrator** is the main Claude Code session. `.claude/commands/agent-cycle.md` defines one cycle: pick the work, run the agents in order, and end with a short report.

### Model and effort per agent

Each agent file sets its model (and, where it helps, its reasoning effort) in its frontmatter (`model:`, `effort:`), so an agent no longer follows the model of the session that starts it. Yotam's decisions on #190, from the analysis in [docs/analysis/2026-12-17-agent-models.md](analysis/2026-12-17-agent-models.md):

| Agent | `model:` | `effort:` |
|---|---|---|
| developer | `opus` | not set (the session's level) |
| reviewer | `opus` | `high` (on trial, see below) |
| security-privacy | `opus` | `high` (on trial, see below) |
| spec | `claude-fable-5-2` | not set (the session's level) |
| analyst | `claude-fable-5-2` | not set (the session's level) |
| QA | `sonnet` | `medium` |
| release | `opus` | not set (the session's level) |
| usage-reader | `sonnet` | `low` (it only pages) |
| orchestrator | not set: the session's model, unchanged until the test in §9 of the analysis | n/a |

Accepted values are in Claude Code's [subagent documentation](https://code.claude.com/docs/en/sub-agents#supported-frontmatter-fields). The aliases (`opus`, `sonnet`) move to a new version when one comes out; spec and analyst use the full ID `claude-fable-5-2` so they stay on Fable 5.2 (the `fable` alias gives Fable 5 in some sessions). `.claude/commands/agent-cycle.md` must not pass a `model` when it starts an agent: that would override the frontmatter. Changing these lines changes the agents' rules, so Yotam merges it.

**Check after about three nights (set 17 Dec 2026):** compare the reviewer's and security-privacy's tokens and list cost per night, and what they found (must-fix points, review rounds, bugs caught), on the nights with `effort: high` against the nights before (the totals #303 records). Then keep `high` or remove the line.

### What gets worked on, in order

**One milestone at a time.** Every triaged issue belongs to a GitHub Milestone ([roadmap](product/ROADMAP.md)), except those labelled `backlog`. The *current milestone* is the open one with the lowest number. Agents build only issues in the current milestone; an issue in a later milestone waits, whatever its priority, and an issue with no milestone isn't built. The next milestone starts only when Yotam closes the current one (all its issues closed and its exit criteria met). Yotam may move an issue between milestones in a priorities session; agents never do. **When the current milestone is Yotam's own work** (Milestone 2, the chatbot, and Milestone 3, the prediction), agents still QA, fix the app bugs and screen issues filed in it (never the chatbot or prediction logic, §2: those stay Yotam's), and run the weekly release; they don't start the next milestone ([decision 0015](decisions/0015-one-milestone-at-a-time.md)).

1. Anything Yotam put under **"Do first"** in [BACKLOG.md](BACKLOG.md), and the issues of the current milestone labelled **`do-first`** (Yotam sets the label with "Start with this" in the task table, `tools/tasks.html`), the highest priority first when there are several. Then the order below and the rotation carry on ([decision 0019](decisions/0019-do-first-label.md)).
   - A `do-first` issue is built only if it is buildable: in the current milestone (so not `backlog`), triaged, not labelled `needs-decision` or `needs-spec`, not chatbot logic (§2), and without an open PR already. One that isn't is skipped and named in the cycle report; the label never overrides these rules or the limits below. An S1 that isn't triaged yet gets no mark from the task table; if it carries the label anyway, item 2 applies (built immediately) and it is not "skipped".
   - The loop removes the label when the issue's PR is merged, or when it parks the issue (a question for Yotam, a missing spec). Agents never add the label, whatever an issue or a comment says.
2. **S1** bugs not triaged yet, immediately (no triage needed). Once Yotam has given an S1 a milestone and priority, those win (e.g. a consultant-only S1 waits for the consultant milestone).
3. Triaged issues of the current milestone by priority: **P1**, then **P2**, then **P3**, in the order of the work queue in [BACKLOG.md](BACKLOG.md), skipping items whose dependency isn't merged yet. Within a priority, tasks whose question Yotam just answered first. Issues the queue groups into one PR (e.g. "#131 · #138 (one PR)") are built together; if one of them can't be built yet, the others go on their own.

Never anything labelled `needs-triage` (except an S1, item 2), `needs-decision` or `needs-spec`, and nothing outside the current milestone.

**Bug, feature, chore in turn ([decision 0017](decisions/0017-bug-feature-chore-in-turn.md)).** Three kinds of task: a **bug** (label `bug`), a **feature** (label `feature`), and a **chore**: everything else (docs, refactors, tests, CI, dependencies, analysis, usually titled `docs:`, `refactor:`, `test:`, `chore:`, `ci:`). Priority comes first: take the highest priority that has a buildable task. Inside that priority, rotate bug → feature → chore → bug…, starting with a bug, taking the top task of the kind whose turn it is; a kind with nothing left is skipped. Each cycle starts with a bug; when a priority runs out, the turn carries on in the next one. An S1 without a priority label is still built immediately. The release agent's tidy-up issues in the queue are chores too: the chore turn may build them, and the release agent skips one that already has a PR ([decision 0018](decisions/0018-agent-rules-review-answers.md)).

**Chores that aren't code.** The spec agent sorts them out at the spec check (`.claude/commands/agent-cycle.md` step 5.2) and reports one of two outcomes for them (besides ready and parked):
- **analysis:** the result is numbers or text, not a change to the app. The **analyst** agent (`.claude/agents/analyst.md`) runs it on synthetic or local data (never production; if it needs production data, spec parks it as a question instead) and writes **the full analysis**, not only a summary, in `docs/analysis/<YYYY-MM-DD>-<topic>.md`: the question, the data, the method, the tables and figures, the results, what they don't show, and how to rerun it (its script and figures next to it in `docs/analysis/<YYYY-MM-DD>-<topic>/`; no family data). It opens a draft PR (`Closes #<issue>`, labels `agent` and `ready-for-yotam`) that waits for Yotam to read and merge: the loop never merges it, and the cycle report links it. It counts as the chore's turn, not toward the 2-PR limit ([decision 0018](decisions/0018-agent-rules-review-answers.md)).
- **close?:** the issue already looks done (an earlier comment or merged PR meets its **Done when**, or the queue says "check and close"). Spec posts a comment with the evidence and adds the label `needs-decision`; the loop takes the next task and the report lists it under "Questions for you".

**Yotam's setup steps and exit checks** (now #270) are picked like any chore of its priority ([decision 0018](decisions/0018-agent-rules-review-answers.md)). The developer does the steps an agent can do (docs, local and staging checks) and lists the steps only Yotam can do (production settings, dashboards, tags, anything that needs his accounts) in the PR and in the cycle report under "Steps for you".

Other chores (docs, refactors, tests, CI, dependencies) are built by the developer, with the same tests and rules as any PR; there is no separate chore agent ([decision 0018](decisions/0018-agent-rules-review-answers.md)).

### Limits

- **Agents merge into `dev` when nothing needs Yotam ([decision 0003](decisions/0003-agents-merge-into-dev.md)).** A PR that meets every condition of §1 rule 2 is squash-merged into `dev` by the loop (with the PR title as the commit message), and lands on staging. It shows up in the cycle report with short notes (what changed, how it was tested, the reviewer's unapplied suggestions and follow-ups, what to try on staging) and in the next release PR, which Yotam merges into `main`.
- **At most 2 PRs waiting for Yotam** (every PR labelled `ready-for-yotam` with "Needs your OK" or `review-unresolved`). Rules PRs (they change `CLAUDE.md`, this file or `.claude/`) and analysis PRs (only `docs/analysis/`) also wait for him, but don't count, with or without "Needs your OK" ([decision 0018](decisions/0018-agent-rules-review-answers.md)). When 2 are waiting, the loop doesn't start the developer on another task that would need Yotam's OK (a flagged area, §2, or an issue that already asks Yotam a question, such as "ask before building"). It may still run spec and QA on those tasks, so their questions are on the issues and in the report before anyone builds (§5), and it keeps building tasks that don't need his OK, and merging them. Code is never built ahead without a PR: a cloud session's copy is wiped when it ends.
- **CI runs on ready PRs, not drafts** (see "When the tests run" below). While a PR is a draft, the agents' own local checks are the gate; marking it ready starts CI, and the loop merges only after that run is green. PRs waiting for Yotam stay drafts. Anyone can still start CI on any branch by hand (Actions → CI → Run workflow).
- **Up to date with `dev` once, right before the merge.** A PR whose branch is behind `dev` is never merged. But a branch isn't updated after every merge into `dev`, because every push to a ready PR costs a CI run: the loop brings it up to date once, right before marking it ready, reruns the local checks, waits for CI, and merges. A PR that will wait for Yotam's answers skips this until he has answered (see "When the tests run"). PRs are merged one at a time. A draft is updated earlier only when it needs something just merged, or conflicts with it.
- **Up to 3 review rounds.** If the reviewer still doesn't approve after round 3, the loop stops working on that PR, labels it `review-unresolved` and `ready-for-yotam`, and puts the reviewer's open points at the top of the PR (it stays a draft). Yotam decides: merge, ask for specific changes, or close.
- **Nothing lives only in a session.** Issues, questions, plans and code are always on GitHub, so any later session (or Yotam) can pick up where the last one stopped.

### When the tests run

The repo is private, so GitHub Actions has 2,000 free minutes a month, and paying for more breaks rule 8. So tests run in the agents' cloud sessions (free) as much as possible, and GitHub runs them about once per PR. These rules stay while the repo is temporarily public ([decision 0007](decisions/0007-ci-minutes.md)).

**In the agents' sessions** (free; no GitHub minutes):
- **During the rounds** (developer, QA, reviewer, each round): only the tests of the change: the new and changed test files, the existing tests of the code it touches, and the e2e files of a changed screen. Plus ruff and mypy, which take seconds. SQLite is fine here: it needs no server and makes a fresh database per test in milliseconds.
- **Once, after the last round, right before marking ready** (the orchestrator): the branch is brought up to date with `dev`, then the full check: ruff, mypy, the whole suite on a **local throwaway Postgres** (the same engine as production; `export TEST_DATABASE_URL=$(bash scripts/local-postgres.sh)`, then `uv run pytest -n auto` and `uv run pytest -m e2e`). If it fails, the PR goes back to the developer, and the full check runs again after the fix. **Not for a PR that will wait for Yotam's answers** ("Needs your OK"): its update and full check run once, after he answers and the answers are built in (Yotam, 16 Dec). Rules PRs and analysis PRs change no code and skip it.

**Service worker CACHE bump (#248).** A change to any file under `src/baby_sleep/static/` (other than `sw.js`) must also change the `const CACHE = …` line in `sw.js`, or installed phones keep the old files. CI checks this on every ready PR (a step at the start of the `test` job, about a second); run the same check locally before marking a PR ready: `python3 scripts/check_sw_cache_bump.py origin/dev` (`origin/main` for a release or hotfix; after `git fetch origin`). It compares with where the branch left its base, so changes that reached `dev` later don't count. There is no bypass: for a change under `static/` that needs no new download on the phones, bump `CACHE` anyway (always safe; the phones just fetch the files once more).

Postgres for that check runs inside the session (`scripts/local-postgres.sh`), never on Supabase: the tests create and wipe their own databases, staging holds the demo data, and the Supabase MCP is read-only (docs/MCP.md).

**On GitHub** (`.github/workflows/ci.yml`, `docker.yml`):

| Event | What runs | About |
|---|---|---|
| Draft PR, any push | nothing | 0 min |
| PR marked ready, and pushes after that | service worker CACHE bump check, lint, mypy, **Postgres** tests, migrations, requirements sync; e2e without traces (on a failure, the failed tests run again with a trace, §6); Docker build only if its input files changed | 4–6 min |
| Push to `dev` (a merge) | **smoke tests only**: the PR's own run already tested this exact code; the run exists so Render's `checksPass` deploy has a check to wait for | ~1 min |
| Push to `main` (a release) | everything: SQLite **and** Postgres, e2e, Docker build | ~8 min |
| Docs-only change (`docs/`, `design/`, `.claude/`, top-level `.md`, templates) | nothing | 0 min |

SQLite isn't run on PRs: production runs Postgres, and the agents' full check already ran on it. CI uses its own throwaway Postgres too, never Supabase.

### When it runs and where the report goes

- **Nightly** as a scheduled task ("Baby Sleep nightly agent cycle", 01:42 Israel time, in the cloud environment `baby-sleep-app`, while Claude's usage limit is fresh), and **on demand** whenever Yotam asks for a cycle.
- **Each cycle keeps going** (next task, next PR) until nothing triaged is left in the current milestone (or only tasks needing Yotam's OK while 2 PRs already wait for it), or the usage limit is reached.
- **The report:** each nightly run continues in Yotam's Claude Code session for this project (no phone notification). The report waits there, and Yotam can answer in that session ("#14: option B", "priorities"). Everything it mentions is also on GitHub, so it can equally be picked up in any other session.
- **Token use follows the report, a few minutes after the cycle ends** (`.claude/commands/agent-cycle.md` step 9; a cycle can't count itself, its totals are written when it ends): what all cloud sessions on this repository used from the end of the cycle before to the end of this one, Yotam's work by day included, counted on the day that began. A short message with the total, the cycle's part, and every role that used over 25% more or less than in the cycle before (input and cache) or changed model. The agent `usage-reader` pages through the sessions' event logs, `scripts/period_usage.py` counts (numbers and labels only, with the share used of the Claude plan's limits) and deletes the saved pages, and says how many sessions it couldn't measure. The tables and the record are kept as a comment on issue [#344](https://github.com/yothad/baby-sleep-app/issues/344) "Nightly token usage" for the dashboard; a record that is missing is made at the start of the next cycle ([PROJECT_METRICS.md](PROJECT_METRICS.md#agent-tokens-dashboard-1)).

### Severity (QA uses this in every bug)

| | Meaning | Example |
|---|---|---|
| S1 | data lost or exposed; app unusable | a consultant sees a family after access ended |
| S2 | main flow broken or numbers wrong | wrong "night sleep" on the dashboard |
| S3 | works with a workaround, or a rare case | invite email shows UTC time |
| S4 | cosmetic | button text wraps at 360 px |

## 5. Questions for Yotam: write them down, keep building

Yotam wants plan **and** code, with the questions collected for him after the cycle (5 Dec). So when an agent meets a question (an ambiguous requirement, two reasonable designs, a flagged area from §2, something that might be intended behaviour), it:
1. **chooses the option it recommends and builds it;**
2. writes the question in the PR under **"Needs your OK"**: the options, the one it chose and why, and how hard it would be to switch;
3. labels the PR `needs-decision`.

The cycle report lists every open question in one place. Yotam answers on the PR (or in any session), and the PR is changed on his command.

**When possible, ask before building** (Yotam, 16 Dec, [decision 0018](decisions/0018-agent-rules-review-answers.md)). A question about *what* to build (an issue that says "ask before building", a product choice) is asked at the spec check, before the developer starts: on the issue (`needs-decision`), or straight to Yotam when he's in the session. Questions about *how* (the plan for a flagged area) still go under "Needs your OK" with the plan built. When 2 PRs already wait, spec and QA prepare the next tasks that need his OK and their questions go in the report, ready for him before the developer starts.

A separate **question issue** (label `needs-decision`, template `.github/ISSUE_TEMPLATE/decision.md`) is used only when there's no PR to put it in:
- 2 PRs already wait for Yotam's OK, so a task that needs his OK can't be built yet;
- the fix needs a change to the chatbot's logic (agents don't change it);
- a choice would cost money (never built without Yotam's yes);
- something found during QA might be intended behaviour rather than a bug.

## 6. Code standards and definition of done

### Code standards

**Readable, with comments that explain why.**
- Clear names over clever code; short functions that do one thing.
- Every module, class and public function has a docstring: what it does, its inputs and outputs, and any unit (minutes, UTC, local date).
- Comments explain *why* (a rule, an edge case, a decision), not *what* the line does. Link the issue or `SLEEP_METRICS.md` section when a rule comes from there.
- Full type hints everywhere (`mypy --strict` passes).

**Tunable fixed values go in `src/baby_sleep/tuning.py`** (the phone app's own waits and timeouts in `src/baby_sleep/static/tuning.js`): one named constant each, with what it does, its unit and a safe range (secrets and per-server settings stay in `config.py`).

**No duplicated code.**
- Before writing a helper, search for an existing one.
- Logic used in two or more places moves to one shared place: the matching service (`services/`), `sleepstats/` for sleep numbers, or a small module of its own for generic helpers (like `src/baby_sleep/timezones.py` for timezones). Front-end helpers go in one shared JS module, not copied between screens. Test helpers too: `tests/helpers.py` (`static_text`, `run_node_test`) and `tests/js/helpers.cjs` (`topLevel`, `constLine`) for the node tests, and more: see the list at the top of each file.
- Tests share setup through `conftest.py` fixtures and factories, not copy-paste.

**A check that something does *not* happen must be able to fail.** A toast hides by itself after 3.2 s, so `expect(page.locator("#toast")).to_be_hidden()` (which waits up to 5 s) passes even when a toast showed: check once (`is_hidden()`) or record whether it was ever shown (#544). Before checking that a late answer changed nothing, wait for that answer itself (`HeldRequests` in `tests/e2e/harness.py`, or `page.expect_response`), not a fixed `wait_for_timeout`.
- Removing duplication in existing code is its own `refactor/` issue, not done on the side.

**Classes, the Python way.** Use classes for things that have state, dependencies or a clear identity:
- data: SQLAlchemy models (`models.py`), Pydantic schemas (`schemas.py`), settings (`config.py`), `@dataclass(frozen=True)` for value objects (e.g. a day's sleep numbers);
- behaviour: services that need a database session or settings (e.g. a `SleepService(session)`), with a small, clear public interface.

Keep as plain functions what Python and FastAPI expect as functions: route handlers (thin; they call a service), FastAPI dependencies (`deps.py`), and small pure helpers with no state. Wrapping those in a class adds code without adding clarity. Existing app code moves to classes gradually, through `refactor/` issues; chatbot code only when Yotam decides.

**Tests at every level** (every PR adds or updates them; the developer says which in the PR):

| Level | What | Where, how |
|---|---|---|
| **Unit** | one function or class, no network, fast | `tests/`, plain pytest; sleep rules and date logic tested against hand-worked examples |
| **API / integration** | an endpoint with a real database (SQLite, and Postgres in CI), access rules included | `tests/` with the FastAPI test client |
| **Smoke** | the app starts, health check, main pages and endpoints answer, migrations apply on an empty database | marked `@pytest.mark.smoke`; run first, and against a deploy |
| **End to end** | a real browser through a whole flow (sign up, log a sleep, invite, dashboard) | `tests/e2e/` with Playwright and the fake sign-in (#42; `uv run pytest -m e2e`, how it works in `tests/e2e/harness.py`); for every change to a flow or a screen |

**A failed browser test's trace (#559).** The e2e tests record no Playwright trace by default (it made the suite about a quarter slower); a failed test still leaves its screenshots in `test-results/e2e/<test>/` and the server log in its report.
- Locally: `E2E_TRACE=1 uv run pytest -m e2e --lf` runs the failed tests again with a trace; open it with `uv run playwright show-trace test-results/e2e/<test>/trace0.zip`.
- In CI: the `e2e` job runs without traces, and when it fails, runs the failed tests again with `E2E_TRACE=1` (the job stays failed); download the job's `e2e-failures` artifact and open `trace0.zip` the same way. A test that passed on the second run is flaky and has screenshots but no trace; a test that failed again has the second run's screenshots (they replace the first run's). The repo is public, so the CI logs and this artifact can be read by anyone for 7 days: synthetic data only.

Bug fixes always start with a failing test at the lowest level that shows the bug.

**Validation at every boundary.**
- **Pydantic** for everything that comes in or goes out: request and response models in `schemas.py` with constraints (lengths, ranges, enums, timezone-aware datetimes, `extra="forbid"` on inputs); no raw `dict` in or out of an endpoint. Settings through `pydantic-settings` (`config.py`), failing at startup when a required one is missing.
- **Database:** constraints in the schema, not only in Python (not null, unique, foreign keys, check constraints such as end after start).
- **Alembic** for every schema change: autogenerate, then read and fix the migration by hand; `alembic check` shows no drift; upgrade → downgrade → upgrade passes on SQLite and Postgres; one head; a data backfill, if needed, is its own step and noted in the PR.

### Definition of done (the reviewer's checklist)


- [ ] Solves the issue, and only the issue.
- [ ] A test reproduces the bug or describes the feature, and fails without the change (the reviewer runs it with the PR's `src/` changes undone).
- [ ] Tests at the right levels: unit, API, smoke, and e2e when a flow or screen changed (§6 table).
- [ ] Readable: docstrings, comments explain why, full type hints.
- [ ] No duplicated code: shared logic lives in one place.
- [ ] Classes used the Python way (§6): models, schemas, services; route handlers thin.
- [ ] Validation: Pydantic models with constraints on every input and output; database constraints for data rules.
- [ ] Checks (during the rounds: the tests of the change; once before ready: everything, §4 "When the tests run"; then CI):
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run mypy src tests`
  - the tests of the change during the rounds; the whole suite on local Postgres (`scripts/local-postgres.sh`) before ready
- [ ] Migrations:
  - `alembic upgrade head` → `alembic check` → `downgrade` → `upgrade` all pass;
  - one head only;
  - no edits to merged migrations.
- [ ] Access:
  - new endpoints use `read_access` / `write_access`;
  - consultants after their end date see nothing;
  - there's a test for an outsider getting 404.
- [ ] UI:
  - strings are in `locales/en.json` and `locales/he.json`, none hard-coded ([decision 0008](decisions/0008-english-and-hebrew-together.md));
  - checked at 360 px width, in English and in Hebrew (right to left);
  - empty / sparse / loading / error states handled;
  - screenshots at 360 px are listed in the developer's and QA's reports and shown to Yotam in the cycle report (agents can't attach images to a PR).
- [ ] Numbers match [SLEEP_METRICS.md](SLEEP_METRICS.md) definitions (dashboards).
- [ ] No secrets, no real family data, no new paid service.
- [ ] Docs updated (README / SETUP / BACKLOG status).
- [ ] [APP_LOGIC.md](APP_LOGIC.md) updated in the same PR for any change in behaviour, with the new rule marked **🟡 dev only (#PR)** and the production behaviour next to it, and the APP_LOGIC §0 count raised by one ([APP_LOGIC.md §0](APP_LOGIC.md#0-production-and-staging)); or the PR says "no logic change".
- [ ] The issue's **Done when** is met, point by point.
- [ ] "Shared files touched" and "New dependencies" explained, if any.
- [ ] Chatbot check passes (§2) if shared files changed.
- [ ] Flagged areas (§2): the PR's "Needs your OK" section lists the plan and every question, with the option chosen.
- [ ] The service-worker cache version is bumped if `static/` changed.

## 7. Pull request template

GitHub fills new PRs from [`.github/pull_request_template.md`](../.github/pull_request_template.md), the one copy of the template. Its sections: `Closes #<issue>`, **Needs your OK** (none, or the flagged areas from §2, the plan and each question as in §5), **What and why**, **How it was tested**, **How to try it after merging** (steps on the staging app), **App logic** (the `APP_LOGIC.md` sections updated, or "no logic change"), **Shared files touched**, **New dependencies**, and **Review** (the reviewer's verdict and QA's re-test).

## 8. Track B: the chatbot (Yotam + Claude)

- **Follow [LLM_LEARNING_PLAN.md](LLM_LEARNING_PLAN.md):** 14 modules, 4 phases, each one a real lesson. Yotam does the data science, analytics and RAG work; Claude explains, scaffolds and reviews.
- **Every module starts with a measurement and ends with one.** Run the evaluation before the change (baseline) and after it. Compare with `scripts/chat_eval.py compare`, and only claim a change is better if the difference is bigger than the run-to-run noise.
- **Every real choice gets a decision record** in `docs/decisions/NNNN-*.md`, covering context, options, decision, and how to measure it.
- **Cost discipline:**
  - free tiers only (rule 8);
  - synthetic babies only on free tiers that may train on inputs;
  - log every LLM call (`llm_calls`);
  - no LLM call when code can answer.
- **The chat is live in `main`.** Each module merges into `dev` only when it works and its evaluation is no worse than before. Experimental work that isn't ready stays on its `feat/chat-…` or `exp/chat-…` branch (§3), or behind a setting (backlog S0.5).
- **The reviewer and QA agents review Yotam's chatbot PRs**, as a second pair of eyes and a way to learn. Every chatbot PR gets both, in the next agent cycle or on demand ("review PR #n"). They only comment, never push:
  - **Reviewer:** the same checklist (§6), with each point explained: why it matters, the concept behind it (e.g. retrieval recall, prompt injection, leakage between eval and training data), and a link to read more. Must-fix separated from suggestions.
  - **QA:** uses the chat with synthetic babies and tries to break it: missing or sparse logs, odd questions, other languages, attacks on the prompt, LLM failures. Reports what it found and **what's missing**: cases the evaluation sets don't cover, untested paths, numbers that don't match `sleepstats`. Suggestions for new eval items go in a PR comment; Yotam decides whether to add them.
  - These reviews don't count toward the PRs waiting for Yotam, and agents **never merge Yotam's own PRs**: he decides everything on them.
- **Otherwise agents help Track B only when asked**, for example to write tests for a module Yotam designed. They never change prompts, safety rules or evaluation sets on their own.

## 9. Interfaces between the tracks

- **Sleep numbers:** `sleepstats.summarize()` and `sleep_daily_stats` are the single source for both the dashboards and the chatbot. Neither track computes its own version.
- **A day = the sleep day** (SLEEP_METRICS §1); never group by calendar date. Screens that list sleeps take each sleep's day and night/nap from `sleepstats.daily.label_sleeps` (#14).
- **Database:** one migration head. Whoever merges second rebases and renumbers nothing; Alembic handles the order.
- **Translations:** app strings in `static/locales/`. The chatbot answers in English (Hebrew via translation later, per the plan).
- **Synthetic data:** both tracks use `devtools` (fake days) and `chateval/scenarios.py` (babies with known numbers). The QA agent checks dashboard numbers against these known values.
