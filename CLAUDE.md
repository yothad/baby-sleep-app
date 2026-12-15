# Baby Sleep Log: notes for Claude and the agents

Read this first in every session. Full guidelines: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## The project
- Parents log baby sleep; a sleep consultant follows for an agreed period.
- An installable PWA served by FastAPI.
- Supabase Auth and Postgres in production, SQLite locally.
- Hosted on Render (free plan, after CI passes): `main` → the live app, `dev` → the staging app. All PRs go into `dev`; Yotam releases `dev` to `main` (`docs/DEVELOPMENT.md` §3).
- Owner: Yotam, a data scientist rather than a software developer. Explain clearly; prefer simple, well-tested code over clever code.

## Two tracks
- **Track A, the app:** built by the spec → developer → QA → reviewer agents (`.claude/agents/`; a security & privacy review for flagged PRs), queue = GitHub Issues + `docs/BACKLOG.md`, **one milestone at a time** (only the current GitHub Milestone is built; [decision 0015](docs/decisions/0015-one-milestone-at-a-time.md)). One cycle: `.claude/commands/agent-cycle.md`. Weekly tidy-up and release: the `release` agent (`.claude/commands/release.md`).
- **Track B, the chatbot:** Yotam and Claude together, following `docs/LLM_LEARNING_PLAN.md`. Agents may fix the chat screen but never the chatbot's logic (`chat/`, `rag/`, `llm/`, `labeling/`, `chateval/`, `planning/`, `knowledge/`, `evaluation/`), and run the chatbot check every cycle (`docs/DEVELOPMENT.md` §2). Database, access, deploy/CI, deleting data, env vars and outside services are flagged: plan and build, with the plan and questions under "Needs your OK" in the PR (§2).

## Commands
```
uv sync                                   # install (add --group rag / labeling for Track B)
uv run uvicorn baby_sleep.main:app --reload --port 8000
uv run ruff check . ; uv run ruff format --check . ; uv run mypy src
uv run pytest                             # SQLite (leaves out the browser tests); add -n auto to run in parallel
uv run pytest -m smoke                    # smoke: app starts, health, main pages, migrations (seconds)
uv run pytest -m e2e                      # browser tests in tests/e2e (Chromium, fake sign-in, ~20 s)
uv run playwright install chromium        # once, only where Chromium isn't there (cloud sessions have it)
uv run baby-sleep qa-seed --json data/qa.json  # after `alembic upgrade head`: synthetic QA families
                                          # (2 parents, consultants, logs); local SQLite/Postgres only, never prod
TEST_DATABASE_URL=postgresql://… uv run pytest   # Postgres, like production
export TEST_DATABASE_URL=$(bash scripts/local-postgres.sh)  # local throwaway Postgres (cloud sessions have it)
uv run pytest -n auto                     # ...then the final full check, once before a PR is marked ready
uv run alembic upgrade head ; uv run alembic check
uv run alembic revision --autogenerate -m "…"     # after editing models.py
uv run baby-sleep recompute-stats         # every agent run, before testing; and after changing sleepstats rules
uv run baby-sleep usage                   # free-tier use vs limits (read-only; real numbers need the production settings)
```

## Rules that matter most
1. Branch from `dev` and open PRs into `dev`. The agent loop may squash-merge a PR into `dev` only when QA passed, the reviewer approved, CI is green on the latest `dev`, the chatbot check passes, and there's no "Needs your OK" (DEVELOPMENT.md §4). Bring the branch up to date with the latest `dev` right before marking it ready and merging, not after every merge into `dev` (each push to a ready PR costs a CI run; DEVELOPMENT.md §4, "When the tests run"). Never push directly to `dev` or `main`, never merge into `main`, never deploy, never touch production data or settings.
2. Write a test first. Run every check before saying something works. During the rounds run only the tests of the change; the full suite runs once, on local Postgres, right before a PR is marked ready (DEVELOPMENT.md §4, "When the tests run").
3. Access: every baby endpoint uses `read_access` / `write_access`; consultants lose access at `access_until`.
4. No real family data anywhere (tests, logs, issues, prompts, screenshots). Use synthetic babies.
5. English and Hebrew together: every new UI string goes in both `static/locales/en.json` and `static/locales/he.json` ([decision 0008](docs/decisions/0008-english-and-hebrew-together.md)); don't break Hebrew/RTL. Check at 360 px in both languages.
6. Migrations: add only, one head, never edit a merged one.
7. No paid services or paid API calls.
8. Code standards (DEVELOPMENT.md §6): docstrings and why-comments, type hints, no duplicated code, classes for models/schemas/services, Pydantic on every boundary, tests at every level.
9. **Fresh stats first:** every agent, before testing or building, runs `uv run baby-sleep recompute-stats` on its working database (after migrations and loading synthetic data), so the `sleep_daily_stats` table matches the sleep logs. Run it again after changing `sleepstats/` or loading more data.
10. Unsure, or about to make a big call? Choose the option you recommend, build it, and write the question in the PR under "Needs your OK" (label `needs-decision`); Yotam answers after the cycle (DEVELOPMENT.md §5).
11. **A day = the sleep day** (`docs/SLEEP_METRICS.md` §1, 07:00 cut); never group by calendar date (#14).

## Where things are
| What | Where |
|---|---|
| API routes | `src/baby_sleep/routers/` |
| Business logic | `src/baby_sleep/services/` |
| Sleep numbers (night/nap, windows) | `src/baby_sleep/sleepstats/`, definitions in `docs/SLEEP_METRICS.md` |
| Phone app | `src/baby_sleep/static/` (plain JS, no build step) |
| Tunable fixed values (leeways, limits) | `src/baby_sleep/tuning.py` (secrets and per-server settings stay in `config.py`) |
| Fake data and test user | `src/baby_sleep/devtools.py`, `uv run baby-sleep add-fake-days` |
| Browser tests, fake sign-in, live server | `tests/e2e/` (`harness.py`, `fake_supabase.js`), `tests/live_server.py` |
| QA families (for tests and QA scripts) | `src/baby_sleep/services/qa_seed.py`, `uv run baby-sleep qa-seed` |
| Synthetic babies with known numbers | `src/baby_sleep/chateval/scenarios.py` |
| How the app works: every rule as built, staging vs production | `docs/APP_LOGIC.md` (updated in the same PR as any behaviour change) |
| Where the app is going (milestones) | `docs/product/ROADMAP.md` (Yotam changes it; agents read it) |
| Specs for large features | `docs/prd/` (issues labelled `needs-spec` aren't built until their PRD is approved) |
| Backlog / bugs | GitHub Issues, `docs/BACKLOG.md` |
| Open decisions | GitHub issues labelled `needs-decision`, "Needs your OK" in PRs |
| Decisions made (and why) | `docs/decisions/` (app, process and chatbot; agents never change `chatbot` records) |
| MCP servers for agents (Playwright, Supabase staging, Render) | `.mcp.json`, denied tools in `.claude/settings.json`, how and why: `docs/MCP.md` |
