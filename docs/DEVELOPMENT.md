# How this project is developed

Two tracks run in parallel on one codebase:

| | **Track A: the app** | **Track B: the chatbot** |
|---|---|---|
| Who | AI agents (QA → developer → reviewer); Yotam approves and merges | Yotam + Claude together, as a learning project |
| What | sign-up, log, family, export, **dashboards**, bugs, Play Store readiness | RAG, LLM pipeline, evaluation, sleep plans ([LLM_LEARNING_PLAN.md](LLM_LEARNING_PLAN.md)) |
| Pace | continuous, many small PRs | module by module, each one a lesson with a decision record |
| Work queue | GitHub Issues (`track:app`), seeded from [BACKLOG.md](BACKLOG.md) | the learning plan's modules |
| Blocked? | write a dilemma, move on to the next task | stop and discuss |

## 1. Golden rules (both tracks)

1. **`main` is always deployable.** Render deploys every merge to `main`, so only working versions go there. The chatbot is already live in `main`. A new feature that isn't finished yet is hidden behind a setting (feature flag) rather than kept out of `main` for weeks.
2. **Yotam approves everything.** Nothing reaches `main` without a PR, green CI and Yotam's merge. Agents never merge, never push to `main`, never deploy. The reviewer agent works *inside* the loop, to improve the code before Yotam sees it; it never replaces Yotam's approval (§4).
3. **One concern per PR**: one bug, or one slice of a feature. A small PR is quick to review, safe to undo without losing unrelated work, and when something breaks after a merge it's clear which change caused it.
4. **A test first.** A bug fix starts with a test that fails because of the bug. A feature starts with tests describing the behaviour.
5. **Baby data is private.** Every endpoint goes through `read_access` / `write_access`. No real family data in tests, logs, fixtures, screenshots, LLM prompts or issues. Use synthetic babies (`devtools`, and `chateval/scenarios.py` once the `chatbot-eval` PR is merged).
6. **English only, for now.** Every user-facing string goes through `static/locales/en.json`, never hard-coded. New strings go only in `en.json`; the Hebrew screen shows the English text until a translation is added (`i18n.js` falls back to English). Don't break what already works in Hebrew and right-to-left. A full Hebrew pass is a later backlog task.
7. **Migrations only add; they never rewrite history.** Never edit a merged migration. Before creating one, rebase on the latest `main` (one migration head only). Every migration must run down cleanly (CI checks this).
8. **No money.** No paid APIs, no plan upgrades, no new paid services, free tiers only. Two consequences:
   - **When Claude's usage limit runs out:** stop cleanly, write where things stand (in the PR or issue: done, next step), and resume from that note after the 5-hour reset. Never switch to a paid option to keep going.
   - **Watch the free tiers:** every agent cycle checks usage of Supabase (database size, egress), Render (hours, bandwidth), Groq and Gemini (calls/tokens from `llm_calls`) and GitHub (Actions minutes), and alerts Yotam when one gets near its limit, so there's time to decide before anything stops working (backlog S0.10).
9. **Decisions are written down.** When an agent hits a question only Yotam can answer, it writes it in a short file ([dilemmas/](dilemmas/)) and moves on instead of guessing or waiting. In Track B, every real design choice gets a decision record ([decisions/](decisions/)), so six months later it's clear why things are the way they are.

## 2. Who owns which code

Agents (Track A) may change **app** files freely, **shared** files carefully, and in the **chatbot** only what the user sees, never its logic.

| Area | Files | Rule for Track A |
|---|---|---|
| **App** | `routers/` (except `chat.py`), `services/`, `static/`, `cli.py`, `devtools.py`, app tests, `docs/BACKLOG.md`, `docs/SETUP.md` | change freely |
| **Shared** | `models.py`, `migrations/`, `config.py`, `deps.py`, `security.py`, `schemas.py`, `sleepstats/`, `static/locales/`, `pyproject.toml` / `uv.lock`, `.github/` | allowed, but the PR explains why under **"Shared files touched"**, and the chatbot check (below) must pass |
| **Chatbot: what the user sees** | the chat screen in `static/` (layout, buttons, loading/error states, text strings) | fix freely, like app code |
| **Chatbot: logic** | `chat/`, `rag/`, `llm/`, `labeling/`, `chateval/`, `planning/`, `knowledge/`, `evaluation/`, `config/raters*`, `scripts/chat_eval.py`, `scripts/llm_label_agreement.py`, prompts, safety rules, chatbot docs, `docs/decisions/` | **don't change.** If a fix needs it, write a dilemma and move on |

**`sleepstats/`** may be changed by agents. The dashboards and the chatbot both read it, so a change there must: update `docs/SLEEP_METRICS.md` if a definition changed, note in the PR that `recompute-stats` is needed after merging, and pass the chatbot check.

**Ask before building.** These need Yotam's OK on a plan *before* any code is written:
1. **Database:** a new table, column or migration (say whether old rows need a backfill).
2. **Who can see what:** sign-in, or access to babies (`security.py`, `deps.py`, `read_access` / `write_access`, consultant end dates).
3. **Deploy and CI:** `render.yaml`, Render settings, `.github/workflows/`.
4. **Deleting data:** any feature or change that deletes or overwrites data.
5. **Settings and services:** a new or changed environment variable (`config.py`, `.env.example`), or anything about an outside service: Supabase, Render, Groq, Gemini, GitHub, email, or adding a new one.

The developer writes the plan on the issue (what changes, why, what Yotam would need to set up), labels it `needs-decision`, and takes the next task. It builds once Yotam answers. Agents never change settings in the services themselves; when a new setting is needed, the PR says exactly what Yotam should set where.

**New Python packages** are allowed: list each one in the PR under **"New dependencies"** with one line on why, and only free, open-source packages.

### The chatbot check (every cycle, and every PR that touches shared files)

The chat is live, so every agent cycle confirms it still works with the current code:
1. **Tests:** `uv run pytest` includes the chat, RAG, LLM and evaluation tests (no API calls).
2. **End to end without an LLM:** `uv run python scripts/chat_eval.py run --fake --limit 3 --out-dir <temp folder>` runs every suite through the whole pipeline with a fixed fake answer. It passes if it finishes without errors and writes its report; the scores themselves will be FAIL (the fake answer is meaningless) and are ignored.
3. **A small real run, once per cycle** (only if free-tier LLM keys are available to the agent): `chat_eval.py run --limit 3 --out-dir <temp folder>`, then `chat_eval.py compare` against the latest baseline in `evaluation/chat_runs/`. It's a smoke test, not a measurement: report scores that dropped clearly, and failed calls.

Run files go to a temporary folder and are never committed; `evaluation/chat_runs/` is Yotam's. The cycle report says "chatbot: OK" or what broke. If the check fails because of the PR, the PR isn't ready; if it fails on `main` too, file an issue with label `track:chatbot` for Yotam.

## 3. Branches, commits and PR titles

```
main ──●────────────●────────────────●──────────────●──  (always deployable; Render deploys it)
        \          /  \              /    \         /
         feat/42-stats-api            fix/57-invite-utc-time
                         feat/chat-m05-embeddings                (short-lived, one PR each)
```

**One branch per task, not per agent.** The developer, QA and reviewer agents all work on the same branch: the developer commits; QA and the reviewer only read, test and comment on the PR. Who did what is visible in the PR comments (`QA: passed`, `Review: approve`). Agent PRs carry the label `agent`, so they're easy to filter.

### Branch names: `<type>/<issue>-<short-description>`

- **Lowercase, words joined by hyphens**, 2–5 words, under ~40 characters. No spaces, underscores, capitals or dates.
- **Track A (agents):** always with the issue number, e.g. `feat/42-stats-api`, `fix/57-invite-utc-time`.
- **Track B (chatbot):** the module instead of an issue, e.g. `feat/chat-m05-embeddings`, `exp/chat-m06-rerank-try` (an experiment that may never merge).
- From the latest `main`; deleted after merge.

| Type | For | Example |
|---|---|---|
| `feat` | a new feature or a slice of one | `feat/42-stats-api` |
| `fix` | a bug fix | `fix/57-invite-utc-time` |
| `refactor` | restructuring with no change in behaviour | `refactor/63-split-sleep-service` |
| `perf` | faster or lighter, same behaviour | `perf/70-stats-query` |
| `test` | tests only (e.g. the browser test harness) | `test/31-e2e-harness` |
| `docs` | documentation only | `docs/guidelines` |
| `chore` | upkeep: dependencies, config, tooling | `chore/75-bump-fastapi` |
| `ci` | GitHub Actions workflows (on the "ask before building" list) | `ci/80-postgres-cache` |
| `exp` | Track B experiments that may never merge | `exp/chat-m06-rerank-try` |

### Commit messages and PR titles: Conventional Commits

`<type>(<scope>): <what, in the imperative>`. Same types as above; the scope is the area:
`dashboard`, `log`, `auth`, `family`, `export`, `ui`, `db`, `sleepstats`, `chat`, `rag`, `llm`, `eval`.

- `feat(dashboard): add 7/14/30-day stats API`
- `fix(family): show invite time in the family's timezone`
- `docs: development guidelines`

Under 70 characters, no full stop at the end. **The PR title follows the same format**, because a squash merge turns the PR title into the one commit on `main`, so `main`'s history reads as a clean list of changes.

### Merging

- **Squash merge**, so `main` has one commit per PR.
- If a branch falls behind `main`, rebase it, rerun the checks, and note it in the PR.

### Where the agents run: in the cloud

Agents run in **Claude Code in the cloud**, never in Yotam's folder. Each session gets its own fresh copy of the repo from GitHub, works on its own branch, and opens its PR on GitHub. Yotam's PC can be off; his local folder is never touched. To try an agent's PR locally: `git fetch` and `git switch <branch>`.

## 4. Track A: the agent loop

```
 ┌──────────┐ issue   ┌──────────────┐  PR (draft)  ┌──────────┐ verified ┌──────────┐ approve ┌────────┐
 │ QA agent │───────▶ │ developer    │────────────▶ │ QA agent │────────▶ │ reviewer │───────▶ │ Yotam  │──▶ merge ──▶ deploy
 │ finds    │         │ fixes/builds │              │ re-tests │          │ fresh    │         │ merges │
 └──────────┘         └──────────────┘              └──────────┘          │ eyes     │         └────────┘
      ▲                     ▲  changes requested (max 2 rounds)            └────┬─────┘
      │                     └───────────────────────────────────────────────┘
      └──────── dilemma? write docs/dilemmas/NNNN-*.md, label the issue `needs-decision`, take the next task
```

### Roles (agent definitions in `.claude/agents/`)

| Agent | Does | Never does |
|---|---|---|
| **QA** (`qa.md`) | Runs the app with synthetic data and tries to break it: flows, edge cases, small screens, access rules, dashboard numbers vs. definitions, and the chatbot check (§2). Files one issue per bug, with steps, expected/actual, severity and evidence. Writes a failing test when it can. Re-tests PRs. | change app code; use real family data |
| **Developer** (`developer.md`) | Takes the top issue. Branches, writes the failing test, makes the smallest change that fixes it, runs every check, updates docs, opens a draft PR from the template. | change chatbot logic; build an "ask before building" item without an OK (§2); merge; skip a check; widen scope |
| **Reviewer** (`reviewer.md`) | Starts fresh, reads only the issue and the diff. Goes through the checklist (§6), and approves or asks for specific changes. After 2 rounds without agreement, writes a dilemma. | edit code itself; approve with failing CI |

The **orchestrator** is the main Claude Code session. `.claude/commands/agent-cycle.md` defines one cycle: pick the work, run the agents in order, and end with a short report. It can run on a schedule (e.g. nightly) or on demand.

### What gets worked on, in order

1. **S1:** data loss, a privacy/access leak, or the app unusable. Fix first, nothing else in parallel.
2. **S2:** a main flow broken (logging, sign-up, invite), or wrong numbers.
3. Features, in [BACKLOG.md](BACKLOG.md) order (dashboards are next).
4. **S3/S4:** cosmetic, rare edge cases.

At most **2 agent PRs waiting for Yotam** at a time. If 2 are waiting, the loop only does QA and writes dilemmas, so the review pile doesn't grow faster than you can merge.

### Severity (QA uses this in every bug)

| | Meaning | Example |
|---|---|---|
| S1 | data lost or exposed; app unusable | a consultant sees a family after access ended |
| S2 | main flow broken or numbers wrong | wrong "night sleep" on the dashboard |
| S3 | works with a workaround, or a rare case | invite email shows UTC time |
| S4 | cosmetic | button text wraps at 360 px |

## 5. Dilemmas: decide later, keep moving

An agent writes a dilemma when:
- the requirement is ambiguous;
- two reasonable designs exist with real trade-offs;
- the fix needs a change to the chatbot's logic;
- the change is on the "ask before building" list (database, access, deploy/CI, deleting data, settings and services; §2): write the plan, wait for the OK;
- a choice costs money or touches privacy;
- the reviewer and developer disagree after 2 rounds.

**How:**
1. Copy [dilemmas/TEMPLATE.md](dilemmas/TEMPLATE.md) to `docs/dilemmas/NNNN-short-name.md`.
2. Label the issue `needs-decision`.
3. Then either:
   - **Reversible and low-risk:** go ahead with the recommended option, and say so in the dilemma and the PR. Yotam can overrule.
   - **Otherwise:** park the task and take the next one.

Yotam answers in the file (the **Decision** line). The next cycle picks the task up again.

## 6. Definition of done (the reviewer's checklist)

- [ ] Solves the issue, and only the issue.
- [ ] A test reproduces the bug or describes the feature, and fails without the change.
- [ ] Locally and in CI:
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `uv run mypy src`
  - `uv run pytest`
  - the tests on Postgres (`TEST_DATABASE_URL=…`)
- [ ] Migrations:
  - `alembic upgrade head` → `alembic check` → `downgrade` → `upgrade` all pass;
  - one head only;
  - no edits to merged migrations.
- [ ] Access:
  - new endpoints use `read_access` / `write_access`;
  - consultants after their end date see nothing;
  - there's a test for an outsider getting 404.
- [ ] UI:
  - strings are in `locales/en.json`, none hard-coded;
  - checked at 360 px width, in English (and the Hebrew screen still loads);
  - empty / sparse / loading / error states handled;
  - a screenshot is in the PR.
- [ ] Numbers match [SLEEP_METRICS.md](SLEEP_METRICS.md) definitions (dashboards).
- [ ] No secrets, no real family data, no new paid service.
- [ ] Docs updated (README / SETUP / BACKLOG status).
- [ ] "Shared files touched" and "New dependencies" explained, if any.
- [ ] Chatbot check passes (§2) if shared files changed.
- [ ] Anything on the "ask before building" list (§2): Yotam OK'd the plan on the issue.
- [ ] The service-worker cache version is bumped if `static/` changed.

## 7. Pull request template

GitHub fills new PRs from `.github/pull_request_template.md`:

```markdown
Closes #<issue>

## What and why
<one paragraph>

## How it was tested
- [ ] failing test added first: `<test name>`
- [ ] ruff · mypy · pytest (SQLite) · pytest (Postgres) · alembic check
- [ ] chatbot check (if shared files changed): tests · `chat_eval --fake` · notes
- [ ] UI checked: 360 px · English · empty/sparse states (screenshots below)

## Shared files touched
<none / which and why>

## New dependencies
<none / package: why>

## Dilemmas
<none / links to docs/dilemmas/...>

## Review
- reviewer verdict: <approve / changes requested (round n)>
- QA re-test: <passed / notes>
```

## 8. Track B: the chatbot (Yotam + Claude)

- **Follow [LLM_LEARNING_PLAN.md](LLM_LEARNING_PLAN.md):** 14 modules, 4 phases, each one a real lesson. Yotam does the data science, analytics and RAG work; Claude explains, scaffolds and reviews.
- **Every module starts with a measurement and ends with one.** Run the evaluation before the change (baseline) and after it. Compare with `scripts/chat_eval.py compare`, and only claim a change is better if the difference is bigger than the run-to-run noise.
- **Every real choice gets a decision record** in `docs/decisions/NNNN-*.md`, covering context, options, decision, and how to measure it.
- **Cost discipline:**
  - free tiers first;
  - synthetic babies only on free tiers that may train on inputs;
  - log every LLM call (`llm_calls`);
  - no LLM call when code can answer.
- **The chat is live in `main`.** Each module merges only when it works and its evaluation is no worse than before. Experimental work that isn't ready stays on its `chat/` branch, or behind a setting (backlog S0.5).
- **Agents may help Track B only when asked**, for example to write tests for a module Yotam designed. They never change prompts, safety rules or evaluation sets on their own.

## 9. Interfaces between the tracks

- **Sleep numbers:** `sleepstats.summarize()` and `sleep_daily_stats` are the single source for both the dashboards and the chatbot. Neither track computes its own version.
- **Database:** one migration head. Whoever merges second rebases and renumbers nothing; Alembic handles the order.
- **Translations:** app strings in `static/locales/`. The chatbot answers in English (Hebrew via translation later, per the plan).
- **Synthetic data:** both tracks use `devtools` (fake days) and `chateval/scenarios.py` (babies with known numbers). The QA agent checks dashboard numbers against these known values.
