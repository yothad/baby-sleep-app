# Production setup guide

Takes about 45 minutes, once. You'll end up with:

| Piece | Service | Cost |
|---|---|---|
| Code, CI, nightly backups | GitHub (private repo) | free |
| Database (Postgres) | Supabase | free |
| App server + HTTPS | Render, Starter plan | ~$7/month |
| Uptime alerts | UptimeRobot | free |
| Error alerts (optional) | Sentry | free |

Keep a password manager open. You'll create several secrets along the way, and **the backup passphrase can't be recovered if you lose it**.

---

## 1. GitHub repo

**First push.** In PowerShell, from the repo folder:
```powershell
cd C:\repos\baby-sleep-app
New-Item -ItemType Directory -Force .github\workflows | Out-Null
Move-Item setup\github-workflows\*.yml .github\workflows\ -Force
Remove-Item setup -Recurse
uv sync
uv run pytest                      # should print: 30 passed
git add -A
git commit -m "Baby sleep log: API, phone app, CI, nightly backups"
git push -u origin main
```
If `git push` is rejected because the GitHub repo already has a commit (e.g. you created it with a README), run `git pull --rebase origin main`, then `git push -u origin main`.

Then:
1. Make sure the repo is **private**: repo → Settings → General → Danger Zone → *Change visibility*.
2. Open the **Actions** tab. A **CI** run should turn green ✅ within about 5 minutes. If it's red, open it and look at the failing step before going on.

## 2. Supabase (database)

1. Go to https://supabase.com and sign in with GitHub.
2. **New project:**
   - Name: `baby-sleep`.
   - Database password: click *Generate a password*, then save it in your password manager.
   - Region: **Central EU (Frankfurt)**.
   - Plan: Free.
3. When the project is ready, click **Connect** at the top. Under **Session pooler**, copy the URI. It looks like:
   ```
   postgresql://postgres.abcdefgh:[YOUR-PASSWORD]@aws-0-eu-central-1.pooler.supabase.com:5432/postgres
   ```
   - Use the **Session pooler**, not "Direct connection": the direct address is IPv6-only and Render can't reach it.
   - Replace `[YOUR-PASSWORD]` with the password from step 2, and add `?sslmode=require` at the end.
   - Save the result as **`DATABASE_URL`** in your password manager. You'll paste it three times.

   If the password has characters like `@ # / ?`, they break the URI. Click *Reset database password* and generate one without symbols, or URL-encode them.

You don't need to create any tables. The app does that on its first deploy.

## 3. Render (app server)

1. Go to https://render.com and sign up **with GitHub**. Give it access to the `baby-sleep-app` repo.
2. Click **New → Blueprint** and pick `yothad/baby-sleep-app`. Render reads `render.yaml` and shows one web service, `baby-sleep`.
3. Fill in the variables it asks for:
   - `DATABASE_URL`: paste the value from step 2.
   - `SENTRY_DSN`: leave **empty** for now (step 7).
   - `JWT_SECRET` is generated automatically. `ENVIRONMENT=prod` is preset.
4. Add a card (Starter plan) and click **Apply**. The first deploy takes about 3–5 minutes. In the logs you should see:
   ```
   Running upgrade  -> 2e4d9efcb5e4, initial schema
   Running upgrade 2e4d9efcb5e4 -> 43810c18c290, enable row level security on postgres
   Uvicorn running on http://0.0.0.0:8000
   ```
5. Open `https://baby-sleep-XXXX.onrender.com/api/health` (your URL is at the top of the service page). You should see:
   ```json
   {"status":"ok","database":"ok","version":"0.1.0"}
   ```
6. Check that **Settings → Build & Deploy → Auto-Deploy** says **After CI Checks Pass**. If it doesn't, set it.

> To try the free Render plan instead: in `render.yaml` change `plan: starter` to `plan: free`. The app then sleeps after 15 minutes idle, and the first tap afterwards takes about a minute.

## 4. Nightly backups

1. Create a backup passphrase. In PowerShell:
   ```powershell
   uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
   **Save it in your password manager.** Without it, the backups can't be opened.
2. In GitHub: repo → **Settings → Secrets and variables → Actions → New repository secret**. Add two secrets:
   - `SUPABASE_DB_URL`: the `DATABASE_URL` value.
   - `BACKUP_PASSPHRASE`: the passphrase.
3. Go to **Actions → Nightly DB backup → Run workflow**. After about a minute the run should be green, with a `db-backup-…` artifact at the bottom of the run page.

From now on it runs every night at about 03:17 and each backup is kept for 90 days.

## 5. Create the accounts

There's no sign-up page; you create the three accounts yourself. Run this on your PC, in PowerShell, from the repo folder. Setting `DATABASE_URL` this way applies only to this PowerShell window and overrides your local `.env`.

```powershell
cd C:\repos\baby-sleep-app
uv sync
$env:DATABASE_URL = "<paste DATABASE_URL>"

uv run baby-sleep create-user you@example.com "Yotam"              # asks for a password
uv run baby-sleep create-user partner@example.com "Partner name"
uv run baby-sleep create-user consultant@example.com "Consultant name"

uv run baby-sleep create-baby "Gili" --birth-date 2026-02-15       # prints: Created baby Gili  id=<BABY-ID>
uv run baby-sleep add-member <BABY-ID> you@example.com parent
uv run baby-sleep add-member <BABY-ID> partner@example.com parent
uv run baby-sleep add-member <BABY-ID> consultant@example.com consultant

uv run baby-sleep list                                             # check

Remove-Item Env:DATABASE_URL                                       # back to your local DB
```

For your partner and the consultant, pick a temporary password. Ask them to change it on first login (**Account → Change password**).

## 6. Install on the phones

On each Android phone:

1. Open the `https://baby-sleep-XXXX.onrender.com` link in **Chrome**.
2. Tap **⋮ → Install app** (or **Add to Home screen → Install**).
3. Open **Sleep Log** from the home screen and log in. The phone stays logged in for 60 days.

Parents get the big button. The consultant goes straight to the log.

On an iPhone (if you ever need one): open the link in Safari, tap **Share → Add to Home Screen**.

## 7. Monitoring

**UptimeRobot (uptime alerts):**
1. Sign up at https://uptimerobot.com. Click **New monitor** and choose type **HTTP(s)**.
2. URL: `https://baby-sleep-XXXX.onrender.com/api/health`, interval **5 minutes**, alert by email.

This also keeps the database busy enough that Supabase never pauses the free project for inactivity.

**Sentry (error alerts, optional):**
1. Sign up at https://sentry.io and create a project with platform **FastAPI**.
2. Copy the **DSN**, which looks like `https://abc123@o123.ingest.de.sentry.io/456`.
3. In Render, open the service, go to **Environment**, set `SENTRY_DSN`, then **Save, rebuild and deploy**.

Errors are reported without personal data: no emails, IPs or request bodies.

---

# Day-to-day

### Shipping a change
```powershell
uv run pytest ; uv run ruff check . ; uv run ruff format .
git add -A ; git commit -m "describe the change" ; git push
```
GitHub runs CI. If it passes, Render deploys automatically. If CI fails, nothing is deployed.

### Changing the database schema
```powershell
# 1. edit src/baby_sleep/models.py
uv run alembic revision --autogenerate -m "add sleep_plans table"
# 2. read the new file in migrations/versions/ and fix anything odd
uv run alembic upgrade head          # try it on your local SQLite
uv run pytest
git add -A ; git commit -m "Add sleep_plans table" ; git push   # Render applies it on deploy
```
**On Supabase:** a migration that adds a new table should also enable row level security on it:
```python
if op.get_bind().dialect.name == "postgresql":
    op.execute("ALTER TABLE sleep_plans ENABLE ROW LEVEL SECURITY")
```
Supabase's dashboard shows a warning for any table that doesn't have it.

### People
```powershell
$env:DATABASE_URL = "<DATABASE_URL>"
uv run baby-sleep remove-member <BABY-ID> consultant@example.com   # access is gone immediately
uv run baby-sleep add-member <BABY-ID> new.consultant@example.com consultant
Remove-Item Env:DATABASE_URL
```
To **log everyone out** (e.g. a phone was lost): in Render → Environment, click *Generate* on `JWT_SECRET` and save. Then everyone logs in again.

If someone forgets their password, there's no "forgot password" email yet. Create a new user for them, or ask me to add a `reset-password` command.

### Restoring a backup
This **replaces** the current data with the backup's. Only do it if the data is lost or broken.

1. GitHub → **Actions → Nightly DB backup** → open the run from the day you want, and download the `db-backup-…` artifact. It's a zip containing `baby-sleep-….dump.gpg`.
2. Decrypt it in **Git Bash** (Git for Windows includes `gpg`):
   ```bash
   gpg --output backup.dump --decrypt baby-sleep-2026-11-10T0117.dump.gpg   # asks for BACKUP_PASSPHRASE
   ```
3. Restore into Supabase. The easiest way is with Docker Desktop:
   ```bash
   docker run --rm -v "$PWD:/b" postgres:17 pg_restore --clean --if-exists --no-owner --no-privileges \
     -d "<DATABASE_URL>" /b/backup.dump
   ```
   Without Docker, install the PostgreSQL 17 command-line tools and run the same `pg_restore …` command.
4. Check the log in the app.

The backup includes the migration version, so the next deploy carries on from the right place.

---

## Where secrets live (checklist)

| Secret | Password manager | Render env | GitHub secret | Your PC |
|---|---|---|---|---|
| Supabase DB password / `DATABASE_URL` | ✅ | ✅ | ✅ `SUPABASE_DB_URL` | only typed in when needed |
| `JWT_SECRET` | – | ✅ (generated) | – | – |
| `BACKUP_PASSPHRASE` | ✅ **critical** | – | ✅ | – |
| `SENTRY_DSN` | optional | ✅ | – | – |

Never commit `.env`. It's in `.gitignore`.
