# Baby Sleep Log

Parents log baby sleep with one big button. A sleep consultant follows the log (and comments) for an agreed period.

**Contributing:** how the app (built by AI agents) and the chatbot (built together with Claude) are developed, reviewed and merged is in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md). Quick notes for agents: [CLAUDE.md](CLAUDE.md).

- **Backend:** FastAPI + Pydantic v2 + SQLAlchemy 2.0 + Alembic. Data lives in Postgres on Supabase in production, or a local SQLite file for development.
- **Hosting:** Render runs the backend (Dockerfile + `render.yaml`) and Supabase hosts the database.
- **Phone app:** an installable PWA (served by the backend). On Android: open the site in Chrome → *Install app*. It gets its own icon and opens full-screen like a native app, with no app store.
- **Sign-up:** Supabase Auth (email + password, email confirmation, password reset). Parents and sleep consultants sign up themselves and invite each other by email. The rules as built: [docs/APP_LOGIC.md](docs/APP_LOGIC.md) §1–§3.
- **Languages:** English, and Hebrew with right-to-left layout. Text lives in `src/baby_sleep/static/locales/`. New text goes into `en.json` and `he.json` together (tests check that both have the same keys and placeholders); `static/i18n.js` falls back to English for a missing key. Text people type (notes, comments, chat, names) keeps its own direction: `dir="auto"` on its box, `isolate()` inside a sentence (#44).
- **Chatbot (sleep assistant):** live for parents (the Ask tab) and still being developed. Retrieval and the LLM cost ladder live in `src/baby_sleep/rag/` and `src/baby_sleep/llm/`. See [docs/RAG_LEARNING.md](docs/RAG_LEARNING.md).
- **Access:** each person only sees the babies they're a member of. A consultant's access ends on a date that both sides can change.

| Role | Big button | Add / edit sleeps | View log | Comments | Invite |
|---|---|---|---|---|---|
| `parent` | ✅ | ✅ | ✅ | ✅ | partner or consultant |
| `consultant` (until end date) | – | – | ✅ | ✅ | parents |

**New comments:** when someone else has commented, the main screen and the log's header show "2 new comments" with who wrote them, each linking to its sleep or to the general notes. Opening the thread marks it read ("Mark all as read" clears everything). Your own comments never count, and nor do those of a consultant whose access has ended (#20).

Noticed late? Parents tap **Fell asleep earlier… / Woke up earlier…** under the big button to log it "5 / 10 / 15 / 30 min ago" or at a picked time, and can fix the start of a sleep that's still going (log → the sleep → **Edit start time**).

**Where and how the baby fell asleep** (optional): after **WAKE UP**, a small card offers one-tap chips, *Where* (crib / contact / stroller / car / other) and *How* (on their own / breast / bottle / rocked / other). Each tap saves at once; the phone remembers each baby's last choice, so **Same as last time** logs both in one tap. The same chips are in the edit sheet, and the log shows them on each sleep.

Everyone who can see the log can also **download it as Excel or CSV** (the More tab → Download as Excel / Download as CSV): one row per sleep in the baby's local time (with where/how it fell asleep, and how it ended: *button*, *automatic* when the app set the wake-up time by stopping a forgotten sleep at its time limit (it stays *automatic* even after a parent confirms it with "Right"; a time a parent corrects becomes *typed*), or *typed*; empty while it is still running, #174), plus, in Excel, daily totals and all comments. Text people typed that starts with "=" (or, in the CSV, "+", "-", "@") is written as text, never as a spreadsheet formula (#47).

## Quick start (Windows / PowerShell)

```powershell
# 1. Install uv once:  https://docs.astral.sh/uv/getting-started/installation/
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# 2. Install deps (creates .venv from uv.lock)
uv sync

# 3. Config: copy, then set SUPABASE_URL + SUPABASE_PUBLISHABLE_KEY (sign-in uses Supabase Auth)
copy .env.example .env

# 4. Create the DB
uv run alembic upgrade head

# 5. Run, then sign up in the app
uv run uvicorn baby_sleep.main:app --reload --host 0.0.0.0 --port 8000
```

Open http://localhost:8000 for the app and http://localhost:8000/docs for the interactive API docs. For local sign-up, add `http://localhost:8000/**` to the Redirect URLs in Supabase (Authentication → URL Configuration). Without the Supabase secret key, invitations aren't emailed: the server logs an error and the inviter is asked to copy the link and send it themselves.

**How invitation emails go out** (#172): through Supabase only.

| Variable | What it does | Where |
|---|---|---|
| `SUPABASE_URL` (an `https://` address) + `SUPABASE_SECRET_KEY` | Invitations are emailed by **Supabase Auth**, from Supabase's servers (works on Render, whose free plan blocks SMTP ports): "Invite user" for a new address, a sign-in link to the invitation for an address that already has a login. The secret key is an environment variable only: never in the repo, logs or responses. | Render (production and staging), optional in your local `.env` |
| not set (or a local Supabase on `http://`) | Not emailed: the server logs an error ("Supabase invites aren't set up"), and the app shows "The email couldn't be sent: copy this link…". There is no SMTP fallback (a fallback that works on Render is in [docs/BACKLOG.md](docs/BACKLOG.md)). | local runs |

The app says "Invitation sent" only when the email really went; otherwise (an error, or nothing set up) it shows the copy-link button.

Support tasks from the command line (`uv run baby-sleep --help` lists them all): `list`, `create-user` (pre-register someone; they sign up with the same email to claim it), `create-baby`, `add-member`, `remove-member`, and `recompute-stats` (rebuild the daily sleep numbers after a migration or a rule change), and `usage` (a read-only table of free-tier use against each limit: database size, LLM calls, tokens and rate-limit (429) errors per provider today and this month in UTC, with "OK / near limit"; Render hours, GitHub Actions minutes and Supabase egress are a reminder to check their dashboards; run it with the production settings for real numbers). For testing: `seed-test-user`, `add-fake-days`, `remove-fake-days`; for the demo account on staging: `demo-setup`, `demo-refresh` ([docs/SETUP.md §8.4](docs/SETUP.md#84-demo-account-on-staging)).

## Deploying

Production runs on **Render** (app) + **Supabase** (Postgres), with GitHub Actions for CI. Backups are made by hand before each release (below). `main` deploys to the live app; `dev` deploys to a separate staging app with its own Supabase project ([docs/DEVELOPMENT.md §3](docs/DEVELOPMENT.md#3-branches-commits-and-pr-titles)).
**Step-by-step setup: [docs/SETUP.md](docs/SETUP.md).**

```
phones (installed web app) ──HTTPS──▶ Render (Dockerfile) ──▶ Supabase Postgres
                                          ▲                        │
GitHub: push ─▶ CI (tests) ─▶ deploy ─────┘   Yotam's PC ◀─pg_dump─┘ (by hand before each release, from Jan 2027; encrypted, newest 5)
```

## Production safeguards

- **Sign-in by Supabase Auth:** passwords, email confirmation, password resets and login rate limits are handled by Supabase. The backend verifies every request's Supabase token (signature, expiry, audience, issuer).
- **Invites:** single-use links, stored only as hashes, expiring after 14 days. Each user can send 10 per hour.
- **CI** (`.github/workflows/ci.yml`) runs on pull requests once they are marked ready (not on drafts, and not on docs-only changes; [DEVELOPMENT.md §4 "When the tests run"](docs/DEVELOPMENT.md#when-the-tests-run)):
  - the service worker cache check, lint, type-check, and the tests on Postgres (plus SQLite on a push to `main`), and the browser (e2e) tests;
  - checks that migrations run up and down and match the models;
  - checks that `requirements.txt` matches `uv.lock`.
  A push to `dev` runs the smoke tests only; a push to `main` runs everything. The Docker image is built by `.github/workflows/docker.yml` (pushes to `main`, and PRs that change the files the image is built from, listed in that workflow). Render deploys only after CI passes.
- **Backups:** a `pg_dump` of production run by hand on Yotam's PC **before every release, from January 2027** (`docs/SETUP.md` §4); encrypted with `gpg` and kept on his PC (newest 5); the release PR reminds him. Supabase's free plan has no backups of its own, and there is no automatic backup: this repo is public, and anyone can download a public repo's Actions artifacts.
- **`ENVIRONMENT=prod`:** hides `/docs`, adds HSTS (the other security headers are sent everywhere), and refuses to start with SQLite, missing Supabase settings, or an `APP_BASE_URL` that isn't `https://`.
- **`/api/health`:** checks the database too. Point an uptime monitor at it. That also keeps Supabase from pausing the project.
- **Sentry:** optional error reporting. Set `SENTRY_DSN` to turn it on. No personal data is sent.

## Developing

```powershell
uv run pytest                # tests on SQLite
$env:TEST_DATABASE_URL="postgresql://..."; uv run pytest   # same tests on a throwaway Postgres DB
uv run pytest -m smoke       # smoke tests only (seconds)
uv run playwright install chromium   # once, for the browser tests
uv run pytest -m e2e         # browser tests: the real screens in Chromium, fake sign-in (tests/e2e)
uv run ruff check . ; uv run ruff format .
uv run mypy src tests
uv run pre-commit install    # run ruff etc. on every git commit
```

**Dependencies:** `uv add <pkg>` (or `uv add --dev <pkg>`). `pyproject.toml` + `uv.lock` are the source of truth. `requirements.txt` / `requirements-dev.txt` are exported for tools that need them. Regenerate after changing deps:

```powershell
uv export --no-dev --no-hashes --no-emit-project -o requirements.txt
uv export --only-dev --no-hashes --no-emit-project -o requirements-dev.txt
```

**Schema changes (migrations):** edit `src/baby_sleep/models.py`, then

```powershell
uv run alembic revision --autogenerate -m "add sleep_plans table"
# review the generated file in migrations/versions/, then:
uv run alembic upgrade head
```

## Project layout

```
src/baby_sleep/
  main.py            FastAPI app; serves /api and the phone app
  config.py          settings from env / .env (pydantic-settings)
  db.py              engine + per-request session
  models.py          DB schema  ← migrations are generated from this
  schemas.py         API request/response models (Pydantic)
  security.py        verifies Supabase access tokens; invite tokens
  deps.py            current user + per-baby access checks (the one choke point)
  timezones.py       which baby timezone names are accepted
  tuning.py          fixed values that may need tuning (token clock leeway, auto-stop limits,
                     when the app asks about the log, night/nap and week-comparison
                     numbers, row and note limits, free-tier limits; the phone app's
                     own values are in static/tuning.js)
  routers/           HTTP endpoints (me, babies + members + invitations, sleep, questions
                     about the log, comments, stats, chat)
  services/          business logic: family rules, sleep log (one or several at once),
                     automatic stop of a forgotten sleep, questions about the log
                     ("Was this right?", "Forgot to log?"), stats, Excel export, email,
                     rate limiting, demo account, chat request ids, free-tier usage report
  sleepstats/        sleep numbers: night/nap, sleep days, windows, week comparison
                     (definitions in docs/SLEEP_METRICS.md)
  cli.py             admin commands for support tasks
  project_metrics/   project dashboards in Grafana, for the owner only: the staging
                     `metrics` schema, its logins, the daily collector (workflow
                     project-metrics.yml), the copy of grafana/dashboards/
                     (definitions in docs/PROJECT_METRICS.md)
  devtools.py        test user and fake sleep days
  chat/ rag/ llm/ …  the chatbot (Track B, docs/DEVELOPMENT.md §2)
  static/            the PWA: index.html, app.js, i18n.js, styles.css, sw.js, manifest,
                     trends.js (trends charts), summary.js (weekly summary page),
                     tuning.js (the app's waits and timeouts that may need tuning),
                     locales/, icons, vendor/ (bundled supabase-js)
migrations/          Alembic
grafana/dashboards/  the project dashboards' JSON files (copied to Grafana, #376)
tests/
```

## Data model

```
users ──< baby_members (role, access_until) >── babies ──< sleep_sessions ──< comments
                                                   ├──< sleep_daily_stats (one row per sleep day)
                                                   ├──< invitations
                                                   ├──< comments (general notes)
                                                   └──< chat_messages ──< chat_traces
```

- `users.auth_id` links to the Supabase Auth user. Someone signing up with an email that already exists claims that account.
- Max 2 parents and 1 active consultant per baby. A consultant past `access_until` can't read anything but still sees the family listed as "Access ended".
- Unread comments (#20): `baby_members.comments_seen_at` (everything before it is read for that member: set when they join, moved by "Mark all as read") and `comment_reads` (when a member last opened one thread: a sleep's comments, or the general notes when `sleep_session_id` is NULL; one row per member and thread). Rule in `services/unread_comments.py`.

- `sleep_sessions.end_at IS NULL` means the baby is asleep now. A partial unique index allows **one open sleep per baby**, so two parents pressing at the same moment can't create two.
- A DB check keeps `end_at > start_at`, and the service layer rejects overlapping entries.
- Several finished sleeps can be added at once (`POST /api/babies/{id}/sleep/bulk`, the "Add several" screen, #38): all or nothing, up to 200 rows, every problem listed by row; a row with the same start and end as a logged sleep (to the minute) is skipped as a duplicate.
- Parents can also **upload a CSV or Excel file** of sleeps from that screen (`POST /api/babies/{id}/sleep/import`, `?dry_run=true` for the preview, #38): the columns of the export's "Sleep log" sheet (only "Fell asleep" and "Woke up" are needed), times on the baby's clock, the same checks as "Add several". A file may have up to 2,000 sleeps but add at most 200 new ones: sleeps already in the log don't count, so a whole export can be uploaded back. An empty file to fill in: `GET …/sleep/import-template.csv` / `.xlsx`. An exported file can be edited and uploaded back: what is already in the log is skipped (to the minute; a time in the hour the clocks repeat in autumn also matches its second reading).
- `sleep_sessions.end_reason` says how a sleep ended: `button` (WAKE UP), `manual` (typed in) or `auto_limit` (#29: a sleep left open past its age limit, or a night past 09:00, is stopped there the next time a parent reads the status or the log; values in `src/baby_sleep/tuning.py`, rule in `docs/SLEEP_METRICS.md` §2). It is set exactly when `end_at` is, and a DB check enforces that (#158).
- All times are stored in UTC. The API rejects datetimes without a timezone offset, and the UI shows times in the baby's timezone (`babies.timezone`).

## Roadmap: where future features plug in

Bugs and the feature backlog (with design notes) are in [docs/BACKLOG.md](docs/BACKLOG.md).

**Sleep assistant (chatbot v1):** parents can ask questions about their baby's sleep (the Ask tab). Design, files, configuration and evaluation: [docs/CHATBOT_V1.md](docs/CHATBOT_V1.md). How the sleep log becomes numbers (and every decision behind them): [docs/SLEEP_METRICS.md](docs/SLEEP_METRICS.md).

| Feature | Where |
|---|---|
| Next wake-up / next sleep / next-24h predictions | `services/predictions.py` + `GET /api/babies/{id}/predictions` (reads `sleep_sessions`) |
| Sleep-planning schedules | new `sleep_plans` table + `services/plans.py`; consultant could get write access to plans only |
| Technique recommendations / chatbot | `services/advice.py`; the chatbot's tools call the same services, behind the same `read_access` check |
| Notifications (e.g. "nap window soon") | Web Push from the existing service worker |
