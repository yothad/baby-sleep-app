# Baby Sleep Log

Parents log baby sleep with one big button; a sleep consultant gets a read-only view of the log.

- **Backend:** FastAPI + Pydantic v2 + SQLAlchemy 2.0 + Alembic. Data lives in Postgres on Supabase in production, or a local SQLite file for development.
- **Hosting:** Render runs the backend (Dockerfile + `render.yaml`) and Supabase hosts the database.
- **Phone app:** an installable PWA (served by the backend). On Android: open the site in Chrome → *Install app*. It gets its own icon and opens full-screen like a native app, with no app store.
- **Access:** no public sign-up. You create the accounts, and each one only sees the babies it's a member of.

| Role | Main screen (big button) | Add manually | View log | Edit / delete |
|---|---|---|---|---|
| `parent` | ✅ | ✅ | ✅ | ✅ (tap an entry in the log) |
| `consultant` | – | – | ✅ | – |

## Quick start (Windows / PowerShell)

```powershell
# 1. Install uv once:  https://docs.astral.sh/uv/getting-started/installation/
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# 2. Install deps (creates .venv from uv.lock)
uv sync

# 3. Config
copy .env.example .env      # then set JWT_SECRET:
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"

# 4. Create the DB
uv run alembic upgrade head

# 5. Create the three accounts and the baby
uv run baby-sleep create-user you@example.com "Yotam"            # prompts for password
uv run baby-sleep create-user partner@example.com "Partner"
uv run baby-sleep create-user consultant@example.com "Consultant"
uv run baby-sleep create-baby "Gili" --birth-date 2026-02-15     # prints the baby id
uv run baby-sleep add-member <baby-id> you@example.com parent
uv run baby-sleep add-member <baby-id> partner@example.com parent
uv run baby-sleep add-member <baby-id> consultant@example.com consultant
uv run baby-sleep list

# 6. Run
uv run uvicorn baby_sleep.main:app --reload --host 0.0.0.0 --port 8000
```

Open http://localhost:8000 for the app and http://localhost:8000/docs for the interactive API docs.

## Deploying

Production runs on **Render** (app) + **Supabase** (Postgres), with GitHub Actions for CI and nightly encrypted backups.
**Step-by-step setup: [docs/SETUP.md](docs/SETUP.md).**

```
phones (installed web app) ──HTTPS──▶ Render (Dockerfile) ──▶ Supabase Postgres
                                          ▲                        │
GitHub: push ─▶ CI (tests) ─▶ deploy ─────┘   nightly backup ◀─────┘ (encrypted, 90 days)
```

## Production safeguards

- **Login throttling:** 5 failed logins for one account in 15 minutes locks that account for 15 minutes. 20 failures from one IP blocks the IP. The IP limit is looser because family members share a home IP.
- **Change password:** any user can change their own password from the **Account** sheet in the app.
- **CI** (`.github/workflows/ci.yml`) runs on every push:
  - lint, type-check, and the tests on both SQLite and Postgres;
  - checks that migrations run up and down and match the models;
  - builds the Docker image.
  Render deploys only after CI passes.
- **Nightly backup** (`.github/workflows/backup.yml`): `pg_dump`, encrypted with AES-256 using a passphrase only you have, and kept 90 days. Supabase's free plan has no backups of its own.
- **`ENVIRONMENT=prod`:** hides `/docs`, adds HSTS and security headers, and refuses to start with a weak secret or SQLite.
- **`/api/health`:** checks the database too. Point an uptime monitor at it. That also keeps Supabase from pausing the project.
- **Sentry:** optional error reporting. Set `SENTRY_DSN` to turn it on. No personal data is sent.

## Developing

```powershell
uv run pytest                # tests on SQLite
$env:TEST_DATABASE_URL="postgresql://..."; uv run pytest   # same tests on a throwaway Postgres DB
uv run ruff check . ; uv run ruff format .
uv run mypy src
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
  security.py        Argon2 password hashing, JWT tokens
  deps.py            auth + per-baby access checks (the one choke point)
  routers/           HTTP endpoints (auth, sleep)
  services/          business logic, reusable by future features
  cli.py             admin commands (users, babies, members)
  static/            the PWA: index.html, app.js, styles.css, sw.js, manifest, icons
migrations/          Alembic
tests/
```

## Data model

```
users ──< baby_members (role: parent | consultant) >── babies ──< sleep_sessions
```

- `sleep_sessions.end_at IS NULL` means the baby is asleep now. A partial unique index allows **one open sleep per baby**, so two parents pressing at the same moment can't create two.
- A DB check keeps `end_at > start_at`, and the service layer rejects overlapping entries.
- All times are stored in UTC. The API rejects datetimes without a timezone offset, and the UI shows times in the baby's timezone (`babies.timezone`).

## Roadmap: where future features plug in

| Feature | Where |
|---|---|
| Next wake-up / next sleep / next-24h predictions | `services/predictions.py` + `GET /api/babies/{id}/predictions` (reads `sleep_sessions`) |
| Sleep-planning schedules | new `sleep_plans` table + `services/plans.py`; consultant could get write access to plans only |
| Technique recommendations / chatbot | `services/advice.py`; the chatbot's tools call the same services, behind the same `read_access` check |
| Notifications (e.g. "nap window soon") | Web Push from the existing service worker |
