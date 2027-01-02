# Production setup guide

Takes about 45 minutes, once. You'll end up with:

| Piece | Service | Cost |
|---|---|---|
| Code, CI | GitHub (public repo) | free |
| Backups (by hand, before each release) | your PC, Docker Desktop (§4) | free |
| Database (Postgres) | Supabase | free |
| App server + HTTPS | Render, free plan (`render.yaml`) | free |
| Uptime alerts | UptimeRobot | free |
| Error alerts (optional) | Sentry | free |

Keep a password manager open. You'll create several secrets along the way, and **the backup passphrase can't be recovered if you lose it**.

> Invitation emails not arriving from Render? Do **[Invitation emails through Supabase](#invitation-emails-through-supabase-172)** (15 min, both projects).
>
> Secrets pasted in a chat on 3 Dec? Do **[Replace the secrets pasted on 3 Dec](#replace-the-secrets-pasted-on-3-dec-s016)** (30 min).

---

## Invitation emails through Supabase (#172)

Render's free plan blocks outgoing SMTP ports, so the app on Render can't reach Gmail to send invitations. Since #172 the app asks **Supabase Auth** to send them instead: Supabase emails from its own servers, through the app Gmail you already set up for sign-up emails. The app still keeps its own invitation and link; Supabase only delivers the email.
- A **new** address gets Supabase's **"Invite user"** email. Its button signs the person in; the app asks them to choose a password and their name, then shows the invitation.
- An address that **already has a login** can't be invited by Supabase, so it gets Supabase's **sign-in link** ("Magic Link" email) instead, which opens the same invitation. The inviter sees "Invitation sent" in both cases, so the app never tells anyone whether an address has an account.
- If the email can't be sent, the inviter sees "The email couldn't be sent: copy this link…" with **Copy invite link**, never "sent".

Do this once for **production** and once for **staging**, each with its own project's values. **Do staging before the change reaches staging** (and production before a release): until the key is set, **no invitation emails are sent at all** (there's no SMTP fallback any more): every invitation shows the copy link, and the server logs `Invitation email to … not sent: Supabase invites aren't set up`.

### 1. Render: add the secret key (5 min)
1. Supabase → the project (production: `baby-sleep`; staging: `baby-sleep-staging`) → **Project Settings → API Keys → Secret keys** → **+ New secret key**, name it `render-invites` (a separate key, so you can revoke it alone later) → copy it (`sb_secret_…`).
2. Render → the service (`baby-sleep` for production, `baby-sleep-staging` for staging) → **Environment** → **Add environment variable**: key `SUPABASE_SECRET_KEY`, value the key from step 1. **Save, rebuild and deploy.**

This key can create and change logins: keep it only in Render's environment (and your password manager). Never paste it into the repo, a chat, an issue or a screenshot. The app sends it only to Supabase, and never logs it or shows it.

The app no longer reads the `SMTP_*` variables (invitations go only through Supabase). After the release, clear the Gmail details from Render: [step 5](#5-after-the-release-to-production).

### 2. Supabase: the two email texts (10 min)
Supabase → the project → **Authentication → Emails → Templates**. Paste the texts below (the same for both projects) and **Save** each.

**"Invite user"** (new addresses). `{{ .Data.inviter_name }}` and `{{ .Data.baby_name }}` are filled in by the app; `{{ .ConfirmationURL }}` is Supabase's link, which signs the person in and opens the invitation in the app. Those two names stay in the invited person's Supabase login details (user metadata) afterwards.

Subject:
```
{{ .Data.inviter_name }} invited you to {{ .Data.baby_name }}'s sleep log
```
Message body (Source / HTML):
```html
<h2>{{ .Data.inviter_name }} invited you to {{ .Data.baby_name }}'s sleep log</h2>
<p>Tap the button to join. You'll choose a password and your name, then see the invitation in the app.</p>
<p><a href="{{ .ConfirmationURL }}" style="display:inline-block;background:#6d5bd0;color:#ffffff;text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:600">Accept invitation</a></p>
<p style="font-size:13px;color:#6b6780"><strong>Tip:</strong> on Android, open the link in Chrome, then tap &#8942; &rarr; <em>Add to home screen</em> &rarr; <em>Install</em> to get the app on your phone.</p>
<p style="font-size:13px;color:#6b6780">This button works once. If it has expired, ask {{ .Data.inviter_name }} to send you the invite link from the app.<br>If you weren't expecting this, you can ignore this email.</p>
<p style="font-size:12px;color:#8a86a0">Baby Sleep Log</p>
```

**"Magic Link"** (addresses that already have a login). This template is **shared**: Supabase uses it for every sign-in link, not only invitations. The app doesn't send sign-in links anywhere else today, but the wording below works for both, and it can't name the inviter (Supabase doesn't pass invitation details to this template).

Subject:
```
Your sign-in link for Baby Sleep Log
```
Message body (Source / HTML):
```html
<h2>Sign in to Baby Sleep Log</h2>
<p>Tap the button to sign in. If someone invited you to their baby's sleep log, you'll see the invitation right after.</p>
<p><a href="{{ .ConfirmationURL }}" style="display:inline-block;background:#6d5bd0;color:#ffffff;text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:600">Sign in</a></p>
<p style="font-size:13px;color:#6b6780">This button works once and expires soon. If you didn't ask for this, you can ignore this email.</p>
<p style="font-size:12px;color:#8a86a0">Baby Sleep Log</p>
```

### 3. Supabase: check the redirect list and the email limit (2 min)
- **Authentication → URL Configuration → Redirect URLs** must include the app's address with `/**`:
  - production: `https://baby-sleep-slmp.onrender.com/**`
  - staging: `https://baby-sleep-staging-pons.onrender.com/**`

  They should already be there (sign-up uses them). Without it, Supabase silently sends the invited person to the Site URL without the invitation.
- **Authentication → Rate Limits → Rate limit for sending emails**: invitations now count towards the **same project-wide hourly limit** as sign-up confirmations and password resets. When it's reached, sign-ups, password resets *and* invitations all stop until the hour passes (invitations then show the copy link). With custom SMTP (the app Gmail) you can raise it there; keep it below Gmail's own daily sending limit. A low number like 30 an hour is plenty for now.

### 4. Try it (on staging first)
1. On the staging app: **More → Family and consultant → Invite someone → Partner → Send invitation** → an email address of yours that has **no** staging login yet.
2. You should see **"Invitation sent to …"**, and get an email titled "*Your name* invited you to *baby*'s sleep log" (check spam the first time).
3. Open it on the phone and tap **Accept invitation**: the app asks you to **Choose a password** and your name, then shows **Join *baby*'s sleep log** → **Accept**.
4. Invite an address that **already has** a staging login: the app also says **"Invitation sent to …"**, and that address gets "Your sign-in link for Baby Sleep Log". Tapping **Sign in** opens the invitation.
5. As a consultant: **＋ Add family** with two parent emails. If every email went: "Family added. Invitations sent." If one didn't, **My families** lists it with **Copy invite link**.
6. If invitations say "couldn't be sent": Render → the service → **Logs**, look for `Supabase invite to … failed:` (or `Supabase sign-in link to … failed:`) with the status and Supabase's error code. A wrong `SUPABASE_SECRET_KEY` shows `401`; `429` / `over_email_send_rate_limit` means the email limit in step 3. A **missing** key (or an `http://` `SUPABASE_URL`) shows `Invitation email to … not sent: Supabase invites aren't set up`.

### 5. After the release to production
1. **Check production:** on the live app, repeat steps 1–2 of step 4 with an address of yours: you should see **"Invitation sent to …"** and get the email. Then Render → `baby-sleep` → **Logs**: there must be **no** `Invitation email to … not sent: Supabase invites aren't set up` line. If there is one, the production key from step 1 is missing or misspelled, and every invitation on the live app falls back to the copy link.
2. **Clear the unused Gmail details on Render:** on **both** `baby-sleep` and `baby-sleep-staging` → **Environment**: empty `SMTP_USERNAME` and `SMTP_PASSWORD` (the app no longer reads them, so they shouldn't sit there holding a live password) → **Save**. **Don't revoke the Gmail app password itself**: Supabase's own SMTP settings (Authentication → Emails → SMTP Settings) use it to send every sign-up, password-reset and invitation email. Keep it in your password manager.

**Locally:** the app uses Supabase for invitations only with an `https://` `SUPABASE_URL`. With a local Supabase on `http://127.0.0.1:54321`, or without the secret key, no invitation email is sent: the server logs an error and the app shows the copy-link button.

---

## Supabase Auth settings

The app signs people in with **Supabase Auth**: they sign up themselves, confirm their email, can reset forgotten passwords, and invite each other. The app refuses to start in production without the settings in step 3.

### 1. Supabase: check the Auth settings (5 min)
Open the project: https://supabase.com/dashboard/project/wmmvbmusovafxitzsrhi
- **Authentication → Sign In / Providers → Email**: **Enable Email provider** and **Confirm email** are both **on** (the default).
- **Authentication → URL Configuration**: Site URL `https://baby-sleep-slmp.onrender.com`; Redirect URLs include `https://baby-sleep-slmp.onrender.com/**`. (Already done.)
- **Authentication → Emails → SMTP Settings**: custom SMTP on, with the app Gmail and its app password. (Already done.)
- **Project Settings → JWT Keys** (sometimes called "JWT Signing Keys"): look at the **current** key's type.
  - **ECC (P-256)** or **RSA**: nothing to do. The app checks tokens against Supabase's public keys automatically.
  - **Legacy HS256 (shared secret)**: either click **Migrate / Rotate to new keys** (recommended), or copy the **legacy JWT secret**. You'll paste it into Render as `SUPABASE_JWT_SECRET` in step 3.

### 2. Collect two values
- **Project URL:** `https://wmmvbmusovafxitzsrhi.supabase.co`
- **Publishable key:** **Project Settings → API Keys** → copy the **Publishable key** (starts with `sb_publishable_`). If you only see a legacy "anon" key, that one works too.

Both are public by design: the app sends them to every phone. They don't need to go in your password manager.

### 3. Render: the sign-in settings
Render → `baby-sleep` → **Environment** → **Add environment variable** for each:

| Key | Value |
|---|---|
| `SUPABASE_URL` | `https://wmmvbmusovafxitzsrhi.supabase.co` |
| `SUPABASE_PUBLISHABLE_KEY` | the `sb_publishable_…` key |
| `APP_BASE_URL` | `https://baby-sleep-slmp.onrender.com` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD` | no longer used by the app (since #172, invitations go through Supabase); can be left empty |
| `SUPABASE_SECRET_KEY` | for invitation emails: see [Invitation emails through Supabase](#invitation-emails-through-supabase-172) |
| `SUPABASE_JWT_SECRET` | *only* if step 1 said Legacy HS256 and you didn't migrate |

You can delete the old `JWT_SECRET` variable; it's no longer used. Click **Save changes**.

---

## Replace the secrets pasted on 3 Dec (S0.16)

Four secrets were pasted into a chat on 3 Dec, so treat them as known to others: the **Gmail password**, the **Gmail app password**, the **Groq key** and the **production database password**. Replace each one, put the new one everywhere it's used, then make sure the old one no longer works. About 30 minutes. The other secrets in [Where secrets live](#where-secrets-live-checklist) weren't pasted: nothing to do for them.

Do them in this order: the Groq key first (no downtime at all), then the two Gmail ones back to back, then the database password at a quiet time, then a short look for misuse. Never paste a new value into a chat, an issue, a PR or a screenshot; only into the places listed here.

### 1. Groq key (5 min, no downtime)
1. https://console.groq.com/keys → **Create API Key**, a new name (e.g. `baby-sleep-2026-12`) → copy it (`gsk_…`) into the password manager.
2. Render → `baby-sleep` → **Environment** → `LLM_API_KEY` → paste the new key → **Save, rebuild and deploy**. Then the same on `baby-sleep-staging` (if staging has a second key of its own, that one wasn't pasted: you may leave it).
3. If your PC's `.env` has `LLM_API_KEY` (for the chatbot work), put the new key there too.
4. **Check:** when both deploys are live, ask the chatbot a question on staging, then on the live app. An answer comes back, not "the assistant is unavailable".
5. Only then: Groq console → the **old** key → **Delete**. Both keys work until this step, so nothing stops in between.

### 2. Gmail password and app password (10 min, back to back)
Google **cancels every app password when the account password changes**. Supabase sends all the app's emails (sign-up, password reset, invitations) through the Gmail app password, so from step 1 until step 3 no email goes out. Do the steps one after another.
1. **Gmail password.** Sign in to the app's Gmail → https://myaccount.google.com/security → **Password** → a new one, saved in the password manager. It goes nowhere else. On the same page:
   - **Your devices** → sign out every device you don't recognise;
   - check that **2-Step Verification** is still on, and the recovery email and phone are yours;
   - **Recent security activity**: anything you don't recognise? Then also look at Gmail's **Settings → Forwarding** and **Filters**.
2. **New app password.** https://myaccount.google.com/apppasswords → name it (e.g. `supabase-smtp-2026-12`) → **Create** → copy the 16 letters into the password manager (replacing the old one).
3. **Paste it into Supabase, both projects.** Supabase → `baby-sleep` → **Authentication → Emails → SMTP Settings** → **Password** → the new app password → **Save**. Then the same in `baby-sleep-staging`.
4. **Render:** don't paste it there. The app doesn't read `SMTP_PASSWORD` any more; if `SMTP_USERNAME` or `SMTP_PASSWORD` still has a value on either service, empty both ([Invitation emails, step 5](#5-after-the-release-to-production)).
5. **Check:** on the staging app's login screen, **Forgot password?** with an address of yours: the reset email arrives (check spam). Then the same on the live app.
6. **The old app password:** https://myaccount.google.com/apppasswords should list only the new one (the password change in step 1 removed the old). If the old one is still there, delete it.

### 3. Production database password (10 min, a few minutes of errors)
Changing it breaks the live app's database connection until Render has the new one, so pick a quiet time (not bedtime or the night) and have both dashboards open before you start.
1. Supabase → `baby-sleep` (production) → **Project Settings → Database** → **Reset database password** → **Generate a password**. Copy it into the password manager **before** confirming. Letters and digits only: if it has any other character, generate again (symbols such as `@ # / ? % :` break the URL).
2. Build the new `DATABASE_URL` in the password manager: the same Session pooler URI as before (**Connect → Session pooler**), with the new password in it and `?sslmode=require` at the end ([§2](#2-supabase-database) step 3).
3. Confirm the reset in Supabase. From now on the live app can't open new database connections.
4. Right away: Render → `baby-sleep` → **Environment** → `DATABASE_URL` → paste the new URL → **Save, rebuild and deploy** (3–5 minutes).
5. **Check:** when the deploy is live, open `https://baby-sleep-slmp.onrender.com/api/health`: `"database":"ok"`. (If it says `"database":"unreachable"`, wait 2 minutes and reload: Supabase's pooler can take a moment to pick up the new password.) If the deploy shows **Failed** (Render only switches to a new deploy once this health check passes, so a slow pooler can fail it and leave the old, broken one running): **Manual Deploy → Deploy latest commit**. Open the live app and see your log. Render → `baby-sleep` → **Logs**: no new `password authentication failed`.

Nothing else holds this password: staging has its own database, the GitHub secrets are staging's only, and the backup (§4) asks for `DATABASE_URL` each time, so the next backup simply uses the new one. The old password stops working at step 3.

### 4. Look for misuse (5 min)
The old secrets were usable by anyone who saw the chat until you replaced them. A quick look for signs that someone did:
- **Groq:** https://console.groq.com → **Usage**, since 3 Dec: the requests should match your own chatbot use (a few a day). A spike or requests at hours nobody used the chatbot: note the dates in #270.
- **Supabase** (`baby-sleep`, production): **Database → Roles**: only Supabase's own roles (`postgres`, `authenticator`, `anon`, `authenticated`, `service_role`, `supabase_*`, …), nothing you didn't make. **Logs → Postgres** (the free plan keeps about a day): no connections from tools you don't use. **Authentication → Users**: no accounts you don't recognise.
- Anything odd: don't delete it yet; write what you saw (no family names, no secret values) in #270 and ask.

When all four are done, tick **S0.16** in issue #270.

---

## 1. GitHub repo

**First push.** In PowerShell, from the repo folder:
```powershell
cd C:\repos\baby-sleep-app
New-Item -ItemType Directory -Force .github\workflows | Out-Null
Move-Item setup\github-workflows\*.yml .github\workflows\ -Force
Remove-Item setup -Recurse
uv sync
uv run pytest                      # all tests should pass
git add -A
git commit -m "Baby sleep log: API, phone app, CI"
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

   Use letters and digits only: characters like `@ # / ? % :` break the URI. If the generated password has any, click *Reset database password* and generate again.

You don't need to create any tables. The app does that on its first deploy.

## 3. Render (app server)

1. Go to https://render.com and sign up **with GitHub**. Give it access to the `baby-sleep-app` repo.
2. Click **New → Blueprint** and pick `yothad/baby-sleep-app`. Render reads `render.yaml` and shows two web services: `baby-sleep` (production, this section) and `baby-sleep-staging` (staging, set up in [§8](#8-staging-the-dev-app)).
3. Fill in the variables it asks for:
   - `DATABASE_URL`: paste the value from step 2.
   - `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `APP_BASE_URL`: see [Supabase Auth settings](#supabase-auth-settings).
   - `SUPABASE_SECRET_KEY`: for invitation emails, see [Invitation emails through Supabase](#invitation-emails-through-supabase-172).
   - `LLM_API_KEY`: your Groq key (`gsk_…` from console.groq.com/keys). Without it the chatbot can't answer (it says the assistant is unavailable).
   - `LLM_FALLBACK_BASE_URL`, `LLM_FALLBACK_API_KEY`, `LLM_FALLBACK_MODEL`: optional; leave **empty**.
   - `SENTRY_DSN`: leave **empty** for now (step 7).
   - `ENVIRONMENT=prod` is preset (so are `SMTP_HOST` and `SMTP_PORT`, which the app no longer reads; leave `SMTP_USERNAME` and `SMTP_PASSWORD` empty).
4. Click **Apply**. The first deploy takes about 3–5 minutes. In the logs you should see:
   ```
   Running upgrade  -> 2e4d9efcb5e4, initial schema
   Running upgrade 2e4d9efcb5e4 -> 43810c18c290, enable row level security on postgres
   Uvicorn running on http://0.0.0.0:10000
   ```
5. Open `https://baby-sleep-XXXX.onrender.com/api/health` (your URL is at the top of the service page). You should see:
   ```json
   {"status":"ok","database":"ok","version":"0.2.0"}
   ```
6. Check that **Settings → Build & Deploy → Auto-Deploy** says **After CI Checks Pass**. If it doesn't, set it.

> `render.yaml` uses Render's **free plan**: the app sleeps after 15 minutes idle, and the first tap afterwards takes about a minute. For an always-on app, change `plan: free` to `plan: starter` (about $7/month; a paid change, so Yotam's decision).

## 4. Backups (by hand, before every release)

There is no automatic backup ([decision 0011](decisions/0011-backups-by-hand.md)). This repo is public, and anyone can download a public repo's Actions artifacts, so a backup must never run in GitHub Actions here. Supabase's free plan keeps no backups of its own either. Instead, **back up production on your PC before you merge every release PR, starting with the first release in January 2027**. The release PR and the release report remind you from then on.

With Docker Desktop running, open **Git Bash** and paste these lines one block at a time. The folder `~/baby-sleep-backups` is `C:\Users\<you>\baby-sleep-backups`, on your PC only.
```bash
mkdir -p ~/baby-sleep-backups && cd ~/baby-sleep-backups
F="baby-sleep-$(date +%Y-%m-%d-%H%M).dump"
read -rsp "Production DATABASE_URL (hidden): " DB; echo; export DB
MSYS_NO_PATHCONV=1 docker run --rm -e DB -e F="$F" -v "$(pwd -W):/out" postgres:17 \
  sh -c 'pg_dump "$DB" --schema=public --no-owner --no-privileges --format=custom --file="/out/$F"' \
  || { rm -f "$F"; echo "BACKUP FAILED: read the error above"; }
unset DB
ls -lh "$F"   # the new file is there and isn't 0 bytes
```
Then encrypt it, delete the unencrypted file, and keep the newest 5 backups. You type the passphrase twice, and nothing happens unless both match, so a typo can't make a backup you can't open. Each step runs only if the one before worked, so a failed backup never deletes an old one (and `--batch` refuses to overwrite a backup made in the same minute; the time in the name lets a second backup on the same day, such as one before a rollback, get its own file):
```bash
read -rsp "BACKUP_PASSPHRASE: " P; echo; read -rsp "Again: " P2; echo
if [ -n "$P" ] && [ "$P" = "$P2" ]; then
  printf '%s' "$P" | gpg -c --batch --pinentry-mode loopback --passphrase-fd 0 --cipher-algo AES256 "$F" &&
    rm "$F" && ls -t baby-sleep-*.dump.gpg | tail -n +6 | xargs -r rm --
else echo "The two passphrases differ: nothing encrypted or deleted. Run this block again."; fi
unset P P2
ls -lh baby-sleep-*.dump.gpg   # the new .dump.gpg is there, and at most 5 files
```
- `DATABASE_URL`: the value on Render's `baby-sleep` service (the Session pooler string), not staging. `read -rs` keeps it off the screen and out of `~/.bash_history`; `unset DB` forgets it afterwards.
- Why the command looks like this: the single-quoted `sh -c '…'` makes the container, not Git Bash, fill in `$DB` and `$F` (`-e DB` passes the value in). `MSYS_NO_PATHCONV=1` stops Git Bash from rewriting `/out` into a Windows path, and `$(pwd -W)` gives Docker the folder as `C:/Users/…`.
- **Encrypted with `BACKUP_PASSPHRASE`**, the same passphrase as the old nightly backups, so one passphrase opens every backup. It's in your password manager; it can't be recovered if lost.
- **Where it's kept:** on your PC only, in `~/baby-sleep-backups`. Not in a synced cloud folder (OneDrive, Google Drive, Dropbox), and never in this repo. Windows often syncs Desktop and Documents to OneDrive, so don't use those. **The newest 5 are kept** (about five releases); the `ls -t … | xargs -r rm` part deletes older ones.
- Only the app's tables (`public` schema), compressed. The backup includes the migration version.

## 5. Accounts

Everyone signs up in the app. Parents add their baby and invite their partner and consultant; consultants add families and invite the parents. Invitation emails: [Invitation emails through Supabase](#invitation-emails-through-supabase-172).

The **demo account** (a login for showing the app) lives on staging: see [8.4 Demo account](#84-demo-account-on-staging).

## 6. Install on the phones

On each Android phone:

1. Open the `https://baby-sleep-XXXX.onrender.com` link in **Chrome**.
2. Tap **⋮ → Install app** (or **Add to Home screen → Install**).
3. Open **Sleep Log** from the home screen and log in. The phone stays logged in (Supabase refreshes the session automatically).

Parents get the big button. Consultants get their list of families.

On an iPhone (if you ever need one): open the link in Safari, tap **Share → Add to Home Screen**.

The app shows a small banner with these same steps (or a one-tap **Install** button, when Chrome offers it) to anyone who opens it in the browser instead of the installed app. Invitation emails include the tip too.

## 7. Monitoring

**UptimeRobot (uptime alerts):**
1. Sign up at https://uptimerobot.com. Click **New monitor** and choose type **HTTP(s)**.
2. URL: `https://baby-sleep-XXXX.onrender.com/api/health`, interval **5 minutes**, alert by email. The monitor may send HEAD (often the default) or GET: both get 200 when the app and database are up, 503 when the database isn't.

This also keeps the database busy enough that Supabase never pauses the free project for inactivity.

**Sentry (error alerts, optional):**
1. Sign up at https://sentry.io and create a project with platform **FastAPI**.
2. Copy the **DSN**, which looks like `https://abc123@o123.ingest.de.sentry.io/456`.
3. In Render, open the service, go to **Environment**, set `SENTRY_DSN`, then **Save, rebuild and deploy**.

Errors are reported without personal data: no emails, IPs or request bodies.

---

## 8. Staging (the `dev` app)

A second copy of the app, only for Yotam: it deploys the `dev` branch, with its **own free Supabase project**, so trying things never touches families' data. Everything here is free. Do the steps in order.

### 8.1 Supabase: a staging project (10 min)
1. https://supabase.com/dashboard → **New project**:
   - Name: `baby-sleep-staging`;
   - Database password: *Generate a password*, save it in your password manager as "staging DB";
   - Region: **Central EU (Frankfurt)**; Plan: Free.
2. **Connect** → **Session pooler** → copy the URI, put the password in, add `?sslmode=require`. That's the staging **`DATABASE_URL`**.
3. **Authentication → URL Configuration:** Site URL `https://baby-sleep-staging-pons.onrender.com`; Redirect URLs `https://baby-sleep-staging-pons.onrender.com/**`. (If Render gives the service a different URL in 8.2, come back and change both.)
4. **Authentication → Emails → SMTP Settings:** the same Gmail and app password as production (so sign-up emails arrive).
5. **Project Settings → JWT Keys:** new projects use ECC (P-256), nothing to do. If it says Legacy HS256, click **Migrate / Rotate to new keys**.
6. Copy the **Project URL** (`https://<ref>.supabase.co`) and the **Publishable key** (`sb_publishable_…`).

Free projects **pause after a week with no activity**. If staging shows a database error after a quiet week: Supabase dashboard → the staging project → **Restore / Unpause** (one click, about a minute).

### 8.2 Render: the staging service (10 min)
After the release that adds it to `render.yaml` is merged into `main`:
1. Render dashboard → **Blueprints** → the `baby-sleep-app` blueprint → **Sync** (or **Manual sync**). It shows a new service, **`baby-sleep-staging`**.
2. Fill in its variables with the **staging** values:

| Key | Value |
|---|---|
| `DATABASE_URL` | staging URI from 8.1 |
| `SUPABASE_URL` | staging Project URL |
| `SUPABASE_PUBLISHABLE_KEY` | staging publishable key |
| `APP_BASE_URL` | `https://baby-sleep-staging-pons.onrender.com` |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | not used by the app any more: leave empty |
| `SUPABASE_SECRET_KEY` | a secret key of the **staging** project, for invitation emails: see [Invitation emails through Supabase](#invitation-emails-through-supabase-172) |
| `LLM_API_KEY` | same Groq key as production is fine (free tier, shared limit), or a second free key |
| `APP_VARIANT` | `staging` (set by `render.yaml`): orange STAGING icons and the name "Sleep Log (staging)", so it's never mistaken for the live app |
| `LLM_FALLBACK_*`, `SENTRY_DSN` | optional; leave empty |

3. **Apply.** The first deploy creates the tables in the staging database.
4. Open `https://baby-sleep-staging-pons.onrender.com/api/health` → `{"status":"ok","database":"ok",…}`. If Render gave a different URL, update `APP_BASE_URL` here and the URLs in 8.1 step 3.
5. **Settings → Build & Deploy → Auto-Deploy:** **After CI Checks Pass**; **Branch:** `dev`.
6. Sign up on staging (your own email is fine: it's a separate project), add a test baby, and load fake days if you like.

### 8.3 GitHub: make `dev` the default branch (1 min)
Repo → **Settings → General → Default branch** → switch to `dev` → **Update**. New PRs then target `dev` automatically, and Claude Code sessions start from `dev`.

### 8.4 Demo account (on staging)

A login for showing the app to families and consultants: **Demo Baby**, a synthetic 8-month-old whose log always runs up to last night (90 days of realistic fake sleeps: mostly ordinary days, now and then a bad night, short naps or an early morning). There's also a demo consultant who follows Demo Baby, to show the consultant's view.

It lives on **staging** (the `dev` app, `https://baby-sleep-staging-pons.onrender.com`, and the staging Supabase project), **never production**. Do 8.1–8.3 first.

| Login | Sees |
|---|---|
| `baby.sleep.log.app+demo@gmail.com` | Demo Baby as a parent |
| `baby.sleep.log.app+demo-consultant@gmail.com` | Demo Baby as a consultant (no end date) |

Both addresses arrive in the app's own Gmail inbox (Gmail ignores what follows `+`).

**1. Add three repository secrets (5 min).** GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**, all from the **staging** Supabase project (`baby-sleep-staging`):

| Secret name | Value | Where to find it |
|---|---|---|
| `STAGING_DB_URL` | the staging `DATABASE_URL` (`postgresql://…pooler.supabase.com:5432/postgres?sslmode=require`) | 8.1 step 2: **Connect → Session pooler** URI, with the staging DB password put in and `?sslmode=require` added; the same value as `DATABASE_URL` on Render's `baby-sleep-staging` |
| `STAGING_SUPABASE_URL` | `https://<ref>.supabase.co` | 8.1 step 6: the staging **Project URL** (also under **Project Settings → Data API**); the same as `SUPABASE_URL` on Render's `baby-sleep-staging` |
| `STAGING_SUPABASE_SECRET_KEY` | `sb_secret_…` | **Project Settings → API Keys → Secret keys**: reveal and copy the `default` key (or **+ New secret key**). It can create and change logins: only in GitHub secrets, Render's staging environment (`SUPABASE_SECRET_KEY`, for invitation emails, #172) and your local `.env` if you use the CLI; never in the repo, logs or the app |

Until these are set, both demo workflows fail at their first step and change nothing (you may get a failed-run email).

**2. Create the demo (one click).** GitHub → **Actions → Demo setup (staging) → Run workflow** (branch `dev`). It creates both logins and Demo Baby, and fills the 90 days. No password is shown anywhere: each login gets a long random password that nobody ever sees.

**3. Set your own passwords.** For each login, either:
- on the staging app's login screen, click **Forgot password?**, enter the demo address, and open the link in the email that arrives in the app's Gmail; or
- Supabase → the staging project → **Authentication → Users** → the demo user → **Send password recovery**.

Choose a password and save it in your password manager. Running the setup workflow again never changes it.

**How it stays current:** the workflow **Daily demo refresh (staging)** (`.github/workflows/demo-refresh.yml`) runs `baby-sleep demo-refresh` against staging every morning at about 07:23 Israel time, with `dev`'s code (what staging runs). It adds the days since the last run up to last night, deletes Demo Baby's days older than 90 (the oldest day can lose an early-morning nap, so no stray part of a night is left just before the window) and any sleep added by hand during a demo, and recomputes Demo Baby's stats. A generated sleep that was deleted or edited during a demo is not restored; for a completely fresh log, use *Start the log from scratch* below. A day is added only once its night is over, so a run while Demo Baby is still asleep (before about 07:00) leaves last night for the next run. Bonus: the daily run keeps the free staging project from pausing after a week without activity.

**The 90 days are for the demo baby only.** Nothing in the app limits or trims real families' data; the refresh refuses any baby that isn't marked demo.

**Safety:** Demo Baby is marked in the database (`babies.is_demo = true`). The refresh (and `--from-scratch`) refuses any baby that isn't marked, before deleting anything, so it can't touch a real family. `uv run baby-sleep list` shows `[DEMO]` next to it. Leave demo babies out of any analysis of real data. The demo workflows only have staging secrets; they never see production's.

**Reset it:**
- *Forgot a password:* step 3 again.
- *The log looks wrong, or you want it current right now:* GitHub → **Actions → Daily demo refresh (staging) → Run workflow**. Running it twice is harmless.
- *Start the log from scratch* (undoes every edit made during demos): `uv run baby-sleep demo-refresh --from-scratch` with the staging `DATABASE_URL` (see the CLI path below). It deletes all of Demo Baby's sleeps, and only Demo Baby's, then rebuilds the 90 days.

**After a database downgrade:** going down past the migration `c51da4fd6bed` removes the `is_demo` column, so after going back up Demo Baby is no longer marked. The refresh then stops safely with "No demo baby". Run **Demo setup (staging)** again to mark it again (passwords are kept).

**Without GitHub (the command line, optional).** With `SUPABASE_URL` and `SUPABASE_SECRET_KEY` of the **staging** project in your local `.env`:
```powershell
$env:DATABASE_URL = "<staging DATABASE_URL>"
uv run baby-sleep demo-setup                     # logins + Demo Baby; prints no password
uv run baby-sleep demo-refresh                   # fills the 90 days now
uv run baby-sleep demo-refresh --from-scratch    # only to start the log from scratch
Remove-Item Env:DATABASE_URL
```
Add `--no-consultant` to `demo-setup` to skip the consultant login. Locally (SQLite) you can try the same with `uv run baby-sleep demo-setup --no-login` and `uv run baby-sleep demo-refresh`.

# Day-to-day

### Shipping a change
Work on a branch from `dev`, open a PR into `dev`, merge when CI is green: Render deploys it to **staging**. Try it there. To ship to families, release: say "release" to Claude (`.claude/commands/release.md`), which opens a PR from `dev` into `main`; merge it with **Create a merge commit** (not squash), and Render deploys **production**. Full rules: [DEVELOPMENT.md §3](DEVELOPMENT.md#3-branches-commits-and-pr-titles).
```powershell
uv run pytest ; uv run ruff check . ; uv run ruff format .
git add -A ; git commit -m "feat(log): describe the change" ; git push
```
If CI fails, nothing is deployed anywhere.

### A deploy shows Failed or Timed Out (#484)
Now and then a deploy fails although its build succeeded: Render's **Events** shows **Failed** or **Timed Out** (3 staging deploys in late Dec 2026; the next deploy went live each time with no change). Nothing breaks: Render keeps the **old version live**, so families see the app as it was. But the new version isn't live yet.

1. Render → the service (`baby-sleep` for production, `baby-sleep-staging` for staging) → **Manual Deploy → Deploy latest commit**.
2. Wait for **Live** (3–5 minutes), then open `/api/health` on that app: `"database":"ok"` and the new version number.
3. If it fails again, open the failed deploy's **Logs** and look at the last lines. `connection timeout expired` means the app couldn't open a connection to the database within 10 seconds (for each address the database's host name resolves to) while starting (`DB_CONNECT_TIMEOUT_SECONDS` in `src/baby_sleep/tuning.py`): check Supabase's status page and the project in Supabase, then deploy again. Anything else: open an issue with those lines (no family data in them).

Before #484 the wait for a connection was psycopg's default, 130 seconds per address; now it is 10 seconds per address. This only covers *opening* the connection: a deploy that hangs after it (like the one on 25 Dec, whose log stops after alembic's "Will assume transactional DDL.") still ends as Timed Out after about 15 minutes, and the fix is the same redeploy.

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

### Recomputing the sleep stats on production (S0.6)
The dashboards read their numbers from the `sleep_daily_stats` table, which the app fills in as sleeps are logged. `recompute-stats` rebuilds that table from the sleep log, for every baby. Run it:
- **once when the first real families start** (S0.6), so every baby's numbers come from today's rules;
- **after a release that says so**: a PR that changes the sleep rules (`sleepstats/`) says "`recompute-stats` is needed after merging"; the release PR lists them. Run it once the release is live on production.

Run it at a quiet time (not bedtime or the night): a sleep saved by a parent while it runs may leave that one day's numbers out of date until the next save (#299).

With the repo on your PC, in **Git Bash** (2 minutes). First:
```bash
cd /c/repos/baby-sleep-app
git status --short
```
It must print **nothing**. If it lists files (for example your chatbot work), commit or stash them first (`git stash -u`, which also takes new files; later `git stash pop`): otherwise your edits, even edits to the sleep rules, would come along onto `main` and into production's numbers. Then paste this as one block:
```bash
git switch main && git pull && uv sync && (
  read -rsp "Production DATABASE_URL (hidden): " DATABASE_URL; echo
  export DATABASE_URL
  uv run baby-sleep recompute-stats
)
```
- **The `&&`s:** each step runs only if the one before worked. If `git switch`, `git pull` or `uv sync` prints an error, nothing else runs and it never asks for the URL; fix the error (or ask) and paste the block again.
- `DATABASE_URL`: the one on Render's `baby-sleep` service (the Session pooler string), as for the backup (§4). `read -rs` keeps it off the screen and out of `~/.bash_history`. The `( … )` runs those lines in a sub-shell, so the URL is forgotten as soon as it ends, even if a line fails. While it's set it takes the place of any `DATABASE_URL` in your `.env`.
- **Why `main`:** the rules come from the code you run. `dev` may hold rule changes that aren't released yet; running it would give the dashboards numbers the live app doesn't compute. Afterwards, `git switch dev` to go back.
- **What it prints:** one line per baby, its name and the number of days rebuilt (`<name>: 23 days`). Those are family names: they stay in your terminal; don't paste them into a chat, an issue or a screenshot.
- **Safe to run again:** it only rebuilds `sleep_daily_stats`; it never changes the sleep log. Running it twice gives the same numbers (tested on a local Postgres); only each row's computed time changes. It saves everything at the end, so if it stops halfway (a dropped connection), nothing changed: run it again.
- `--baby-id <id>` (added to the `recompute-stats` line) rebuilds one baby only (ids from `uv run baby-sleep list`).

### People
Most of this happens in the app. **More → Family and consultant** is where parents:
- invite a partner or consultant;
- change or end the consultant's access;
- remove the consultant.

Anyone can **Leave**, except the only parent.

- **Forgot password:** the **Forgot password?** link on the log-in screen emails a reset link.
- **A lost phone:** in Supabase → **Authentication → Users**, find the person, and use the menu to **sign them out** (or delete the user). If they're a consultant, a parent can also end their access in the app.
- **Command line** (support tasks):
  ```powershell
  $env:DATABASE_URL = "<DATABASE_URL>"
  uv run baby-sleep list                                               # families, roles, end dates
  uv run baby-sleep remove-member <BABY-ID> someone@example.com       # access is gone immediately
  Remove-Item Env:DATABASE_URL
  ```

### Rolling back a release that had a migration (#373)
Only when a release broke the live app, its release PR lists a migration, and you chose "downgrade, then roll back" over a hotfix ([DEVELOPMENT.md §1](DEVELOPMENT.md#if-a-release-breaks-the-live-app)). A release with no migration needs only Render's **Rollback**. Why the order matters: the older version can't start while the database still has the new migration (`Can't locate revision identified by '…'`), so the database goes back first, and the Rollback follows at once.

1. **Back up production** (§4, both blocks), even if you made a backup this morning for the release: the new file has the time in its name, so it doesn't clash with the morning's, and it holds what was saved since. The downgrade drops what the release's new columns and tables hold.
2. Open Render → `baby-sleep` → **Events**, ready for step 5.
3. In **Git Bash**, with the repo on your PC:
   ```bash
   cd /c/repos/baby-sleep-app
   git status --short
   ```
   It must print **nothing** (as for `recompute-stats` above); otherwise commit or `git stash -u` first.
4. Put in the two values from the release PR, then paste this as one block:
   ```bash
   BROKEN=vX.Y.Z            # the broken release's tag, or its release PR's merge commit if not tagged yet
   REVISION=abc123def456    # the release PR's "downgrade revision"
   git fetch --tags origin && git switch --detach "$BROKEN" && uv sync && (
     read -rsp "Production DATABASE_URL (hidden): " DATABASE_URL; echo
     export DATABASE_URL
     uv run alembic current && uv run alembic downgrade "$REVISION" && uv run alembic current
   )
   ```
   It prints the revision production is on, one `Running downgrade … -> …` line per migration, and then `$REVISION`. No family data is printed.
5. **Straight away:** Render → **Events** → the deploy of the previous release → **Rollback**.
6. Check: `/api/health` on the live app shows `"database":"ok"` and the previous version number. Then `git switch dev` to go back.
7. **Auto-Deploy:** Render may switch it off after a Rollback (not yet checked against Render's docs). Before merging the revert or a hotfix, open `baby-sleep` → **Settings → Build & Deploy → Auto-Deploy**; if it doesn't say **After CI Checks Pass**, set it back (§3 step 6). If a fix was merged while it was off: **Manual Deploy → Deploy latest commit**.

- **Why the broken release's code:** only it has the new migration files, and with them the steps that undo them. A `main` that already has the revert PR doesn't, so use the tag or merge commit (a fixed point that a revert doesn't change), and merge a revert PR only after this.
- **Finding the downgrade revision** if the release PR doesn't say: it's the newest migration of the previous release. `git switch --detach <previous>` (the previous release's tag, or its release PR's merge commit) and then `uv run alembic heads` print it as `<revision> (head)`.
- **Between steps 4 and 5** the live version runs on the old tables and shows errors; if it restarts, its start-up `alembic upgrade head` puts the migration back, and you'd run step 4 again. So don't wait.
- **If the downgrade stops with an error:** don't roll back (the live version is still the new one). In the same way (same `BROKEN`, same sub-shell), run `uv run alembic upgrade head` instead of the downgrade line, so the live version has its tables again, and ask Claude with the error lines (no family data in them). The backup from step 1 is there if something is lost.
- `DATABASE_URL`, `read -rs` and the `( … )` sub-shell work as in the `recompute-stats` block above.

### Restoring a backup
This **replaces** the current data with the backup's. Only do it if the data is lost or broken.

1. Pick the backup you want in `~/baby-sleep-backups` (§4). Every backup is a `….dump.gpg` file encrypted with `BACKUP_PASSPHRASE`, including any old nightly backup you downloaded before 14 Dec 2026 (same passphrase). In **Git Bash**, from that folder, decrypt it:
   ```bash
   gpg --pinentry-mode loopback --output restore.dump --decrypt baby-sleep-<date>.dump.gpg   # asks for BACKUP_PASSPHRASE
   ```
2. Restore into Supabase, with Docker Desktop, from the same folder (the same `sh -c`, `MSYS_NO_PATHCONV=1` and `pwd -W` as in §4), then delete the decrypted copy:
   ```bash
   read -rsp "DATABASE_URL to restore into (hidden): " DB; echo; export DB
   MSYS_NO_PATHCONV=1 docker run --rm -e DB -v "$(pwd -W):/b" postgres:17 \
     sh -c 'pg_restore --clean --if-exists --no-owner --no-privileges -d "$DB" /b/restore.dump'
   unset DB
   rm restore.dump
   ```
   Without Docker, install the PostgreSQL 17 command-line tools and run `pg_restore --clean --if-exists --no-owner --no-privileges -d "$DB" restore.dump` instead of the `docker run` line.
3. Check the log in the app.

The backup includes the migration version, so the next deploy carries on from the right place.

### Task table (`tools/tasks.html`)
Every task (GitHub issue) in one table: name, type, milestone, priority, "This dev cycle", "This release", status and the days it was created and closed, with a filter under every column. You choose a task's milestone, priority and status from a dropdown and the page changes the issue on GitHub ([PRD 0003](prd/0003-374-task-table.md), #374).

**Open it.** In your copy of the repository (after `git pull` on `dev`), double-click `tools\tasks.html`: it opens in the browser. There is nothing to install or start, and no "save" step: each choice in a dropdown changes that issue on GitHub at once, and you close the tab when you're done. Without a token the table is "View only" (GitHub allows 60 requests an hour this way; one opening of the table uses about 10, and one more for every 100 further issues and pull requests, so about 5 openings an hour; with a token it is 5,000 requests).

**Make the token** (once, 2 min; needed only to change tasks):
1. GitHub → your picture → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token (the "fine-grained token" link in the page's token window opens this form).
2. Name: `task table`. Expiration: **30 days**, so a token that was copied somewhere stops working by itself (after it expires the page says the token was not accepted; make a new one the same way).
3. Repository access: **Only select repositories** → `baby-sleep-app`.
4. Permissions → Repository permissions → **Issues: Read and write**. Nothing else (GitHub adds "Metadata: Read-only" by itself).
5. Generate, copy the token, and in the page press **GitHub token…**, paste, **Save** (or Enter). The top line now says "Editing on". The page accepts only fine-grained tokens (they start with `github_pat_`): a classic token (`ghp_…`) would reach every repository of your account.

**Where the token is, and what it is worth.**
- It is saved in that browser (its `localStorage`) until you press **Forget token** in the same window, and the page sends it only to `api.github.com`. It is not in the repository.
- **Any other HTML file you open from this computer in the same browser can read it** (an email attachment, a downloaded report, a saved web page): Chrome and Edge keep one storage for all files opened from disk. You accepted this risk on 20 Dec, while the page is a local file that only you use; it is looked at again if the page is ever hosted or shared. Until then: the 30-day expiration, and don't open HTML files you don't trust in that browser.
- **The worst someone holding it could do:** open, edit, label and close issues of this repository, and write, edit and delete comments on its issues and pull requests, all under your name. That matters here because the agents build what the issues say and act on your comments, so a stranger could give them work in your name, and mark it to be built first. It can't read or change code, settings, secrets or the app's data.
- **If it may have leaked**, in this order: (1) delete the token on [GitHub's token page](https://github.com/settings/personal-access-tokens) (it stops working at once); (2) look through the recent issues, edits and comments made under your name in this repository, and undo what isn't yours; (3) make a new token and paste it in the page.

**The two yes/no columns** are calculated, not set by hand:
- **This dev cycle: Yes** = the agents may build it in the next cycle: open, in the current milestone (the open one with the lowest number), with P1/P2/P3, and not waiting for triage, a decision or a spec ([DEVELOPMENT.md §4](DEVELOPMENT.md#what-gets-worked-on-in-order)). Under a No the row says why.
- **This release: Yes** = finished (closed as completed) since the last `vX.Y.Z` tag, so the next release ships it. An open task is No until it is finished, and one that an earlier release shipped is No too.

**Closed tasks** are in the table too, after the open ones, the latest first. **Status** is Open, Done, or Not done (closed as "not planned" or as a duplicate); its filter also has "Closed (all)".

**Change the status** (#513): choose **Done** or **Not done** to close the issue on GitHub, or **Open** to reopen it. It saves at once and changes nothing else on the issue. A message below the table says what was done, with an **Undo** until your next change or reload.
- By keyboard, each arrow key press on a closed dropdown saves (Down from Open is Done, again is Not done). Press N for Not done at once, or Alt+Down to open the list and choose there.
- The milestone and the priority of a closed task are locked: reopen it to change them.
- GitHub sets the closing day. If you reopen an old task and close it again (also with Undo), it counts as closed today, so a Done one shows "This release: Yes".
- If the status was changed on GitHub since the table was loaded, the page doesn't overwrite it: the row shows the real one and a message says so.

**Created** is the day the issue was opened, on your computer's clock. Click the column name to see the oldest first; its filter has "Last 7 days", "Last 30 days" and "Over 30 days". **Closed** works the same way for the day it was closed.

**Overview** (the second tab) counts the open tasks: per milestone by priority, and per milestone by type. Click a number to see those tasks. A third table counts the PRDs per milestone, with links. It reads the list in [prd/README.md](prd/README.md) on `dev`, so a PRD is counted once its pull request is merged, under its main milestone only.

**Triage from the table.** Giving a task a milestone and a priority is the triage: when a task has both after your choice, the page also removes its `needs-triage` label in the same change, so the agents may start it. A row that waits for triage says what is still missing ("choose a priority"); one that already has both shows **Mark as triaged**, one click that removes only that label. Choosing "— none —" never puts the label back. A task that someone else opened says "by <their name>" under its title: anyone can open an issue in a public repository, so look at it on GitHub before you triage it.

**Start with this** (#385). A row that says "This dev cycle: Yes" has a "Start with this" switch. On, it puts the label `do-first` on the issue and the row says "Starts the next cycle"; off, it removes the label. Nothing else on the issue changes. An untriaged S1 bug ("Yes, S1: fixed immediately") has no switch: the agents fix it immediately anyway.
- Several tasks may be marked: the next cycle builds them first, highest priority first, then goes on in its usual order. The agents take the label off when the task's PR is merged (or when they have to park the task). The rule is in [DEVELOPMENT.md §4](DEVELOPMENT.md#what-gets-worked-on-in-order).
- The marked rows are on top of the table, and the "This dev cycle" filter has "Yes, start with this". A marked task that is "No" (for example, moved to a later milestone) says the agents skip it and offers "Remove the mark".
- The label `do-first` should be created on GitHub the first time you switch a task on (not confirmed). If GitHub refuses, the page says so: create the label once (Issues → Labels → New label, name `do-first`) and switch again.

**Types.** `ui`, `bug` or `feature` from the label (a task with the label `ui` shows as ui even if it is also a bug); otherwise from the title ("fix: …" is a bug, "feat: …" a feature, and "docs: …", "refactor(x): …", "test: …", "ci: …", "chore: …", "ui: …", "Analysis …" are what they say); anything else is a chore. The label `ui` doesn't exist on GitHub yet: create it there the first time you want it.

This page is a tool for running the project, not part of the phone app: it is in English only and made for a desktop screen, so the app's rules "English and Hebrew together" and "360 px first" don't apply to `tools/`. Its tests (`tests/e2e/test_task_table.py`) run against a simulated GitHub; agents never use a real token.

### Project dashboards (Grafana)
Four dashboards in Grafana Cloud show how the project runs, by UTC day: agent tokens, code changes, free-tier use and how the app is used, production and staging apart (#376, [PRD 0004](prd/0004-376-project-dashboards.md)). Only you see them. What each number means: [PROJECT_METRICS.md](PROJECT_METRICS.md). The numbers live in a `metrics` schema in the **staging** database; production gets nothing new.

**Once, after #379 is merged into `dev` (about 15 min).** Agents can't do these steps: they need your Supabase and Grafana accounts.

1. **Make the SQL** (your PC, in the repository after `git pull` on `dev`): `uv run baby-sleep metrics-staging-sql`. It prints two new passwords first: save both in your password manager (`metrics_collector`, `metrics_grafana`); they aren't shown again. Below them is the SQL. It holds only each password's hash (a SCRAM verifier), so the passwords never reach Supabase's query history or logs.
2. **Run it on staging** (never production): Supabase → the **staging** project → SQL Editor → paste everything the command printed below the passwords → Run. The last result is a check: it lists anything either login could reach beyond its limits, and should be **empty** ("Success. No rows returned"). If it shows rows, stop and paste them into the PR. Rows for `extensions.pg_stat_statements` or `pg_stat_statements_info` (if any) are Postgres's own statistics view, not app data, and it hides other logins' queries; paste them anyway, so they can be checked.
   - It creates the two logins, the `metrics` schema (owned by `metrics_collector`) and its first table. `metrics_grafana` may only read `metrics`.
   - Don't add `metrics` to Settings → API → **Exposed schemas**: the app's API never serves it.
   - Running it a second time fails at the first line ("role already exists") and changes nothing.
3. **Find the session pooler's address** (Grafana Cloud reaches databases over IPv4; Supabase's direct address is IPv6 only on the free plan): staging project → **Connect** → **Session pooler**. Note the host (like `aws-0-eu-central-1.pooler.supabase.com`), the port (`5432`) and the user, which reads `postgres.<project-ref>`.
4. **Add the data source in Grafana** (needs your Admin login; the agents' service account can't): `https://tinymonorail3193.grafana.net` → Connections → Data sources → **Add new data source** → PostgreSQL:
   - **Name:** `baby-sleep-metrics` (exactly: the dashboards find their data source by this name)
   - **Host URL:** `<pooler host>:5432` · **Database name:** `postgres`
   - **Username:** `metrics_grafana.<project-ref>` (the pooler's user with `postgres` replaced) · **Password:** the `metrics_grafana` password from step 1
   - **TLS/SSL Mode:** try **`verify-full`** first (encrypted, and Grafana checks it is really Supabase). Supabase → the staging project → Database settings → **SSL configuration** → **Download certificate**; in Grafana set **TLS/SSL Method** to "Certificate content" and paste the file's text into **TLS/SSL Root Certificate**. If "Save & test" then fails with a certificate error (the session pooler may use another certificate), switch to **`require`** (still encrypted, the certificate isn't checked) and clear the certificate field.
   - **Max open connections:** `2` (the login allows 5)
   - **Save & test** → "Database Connection OK".
5. **Look:** Dashboards → folder **Baby Sleep project** → **0. It works (metrics connection)**: it shows the schema version (**1** after step 2; **3** once the collector below has run: 2 for code changes, 3 for agent tokens). "No data" or a red corner means step 2 or 4 needs a look; the red corner's message says which.
6. **Keep the `metrics_collector` password**: it goes into the collector's secret below.

**The daily collector (once, after #380 is merged into `dev`, about 5 min).** A GitHub Actions workflow, **Project metrics (daily, staging)** (`.github/workflows/project-metrics.yml`), runs every day at about 06:10 UTC: it reads the last 35 days of PRs from GitHub and writes the counts to staging's `metrics` schema as `metrics_collector` (what it counts: [PROJECT_METRICS.md](PROJECT_METRICS.md)). Its log shows row counts only.

1. **Build the connection string** from step 3's pooler address, with the collector's login: `postgresql://metrics_collector.<project-ref>:<metrics_collector password>@<pooler host>:5432/postgres?sslmode=require`. If the password has characters such as `@`, `/`, `:` or `#`, write them URL-encoded (`%40`, `%2F`, `%3A`, `%23`). The pooler is needed: GitHub's runners reach the internet over IPv4 only. (`sslmode=verify-full` is stricter, but needs Supabase's certificate file on the runner: not for now.)
2. **Add the secret:** GitHub → the repository → Settings → Secrets and variables → **Actions** → New repository secret → Name **`METRICS_COLLECTOR_DB_URL`**, Secret: the string from step 1.
3. **Run it once:** Actions → **Project metrics (daily, staging)** → **Run workflow** (branch `dev`). After a minute or two it is green and its log says `code changes: N rows written`. Red with "Add the METRICS_COLLECTOR_DB_URL secret" means step 2; "The metrics database failed (OperationalError)" means the string of step 1 (host, user `metrics_collector.<project-ref>`, password).
4. **Look:** Grafana → Baby Sleep project → **2. Code changes** shows the last 30 days (after the dashboard files are copied, which the session that merges #380 does).

**Agent tokens (after #381 is merged into `dev`; nothing to set up).** The same workflow also reads the usage records on issue #344 and writes `metrics.agent_tokens`; its log then has a second line, `agent tokens: N rows written` (0 until the first record is posted). Dashboard **1. Agent tokens** fills from the first nightly cycle that posts its record (a few minutes after it ends); **0. It works** shows **3**. Since #497 a third line follows, `plan limits: N rows written` (the table `metrics.plan_limits`, made by the first run; **0. It works** then shows **6**). Since #510 a fourth, `tokens per task: N rows written` (the table `metrics.task_tokens`; **0. It works** then shows **7**). Cloud sessions are recorded by the nightly cycle.

**Usage by service (once, after #382 is merged into `dev`, about 20 min).** The collector also counts each free tier's use per day, for staging and for **production**: LLM calls and tokens, database size, GitHub Actions run time, Render hours and bandwidth (what each means: [PROJECT_METRICS.md](PROJECT_METRICS.md#usage-by-service-dashboard-3)). It reads each app database with a login of its own, `metrics_reader`, which may read a few columns and nothing else. Until steps 1 to 4 are done the daily run is **red** (the other sources are still written). Agents can't do these steps.

**Before any step: answer questions 8 and 9 of PR #397**, because the answers change the steps. Question 8 (may the production login read rows of its four columns, or only a view of daily totals?) decides **step 1's SQL**: with the view, the SQL below is replaced by another, and running today's first would create a login and a policy that then have to be removed. Question 9 (repository secrets, or a GitHub environment that only `dev` may use?) decides **where step 4's secrets go**.

0. **First, in Grafana, and before step 4:** make sure sharing is off (no public dashboards, no snapshots shared outside; your answer on #388). Where: #388's question 5 named Administration → General (default preferences / feature settings: snapshots, and external or public sharing). The agents couldn't open Grafana's admin screens, so this path isn't verified and the names may differ in your Grafana Cloud version; if it isn't there, search the Administration pages for "public dashboards" and "snapshots". How to see it worked: open any dashboard → **Share**: it no longer offers a public (externally shared) link or "Publish snapshot". Nothing in the code can check this. Merging the PR sends nothing from production: production's counts start only when the secret `METRICS_PROD_READ_DB_URL` exists (step 4), so this step must be done before that one.
   - **What you are giving in step 1** ([PROJECT_METRICS.md](PROJECT_METRICS.md#usage-by-service-dashboard-3), "How the app databases are read"): the login can read those four columns of **every row** of `llm_calls` (when each chatbot answer was given, its model and tokens; no user, baby or text), not only daily totals; like any Postgres login it can see roughly how many rows every table has; and its connection string, as a repository secret, can be used by any workflow on any pushed branch.
1. **Production's login.** On your PC: `uv run baby-sleep metrics-reader-sql prod`. Save the password it prints first (`metrics_reader` (PRODUCTION)). Supabase → the **production** project → SQL Editor → paste everything below the password → Run. It creates the login `metrics_reader`, lets it read four columns of `llm_calls` (`created_at`, `model`, `input_tokens`, `output_tokens`) and adds one row-level-security policy on `llm_calls` for that login only (without it the login would read no row). Nothing else: no table, no view, no other right. The last result is a check and should be **empty**; if it lists rows, stop and paste them into the PR (rows for `extensions.pg_stat_statements…`, if any, are Postgres's own statistics view; paste them anyway).
2. **Staging's login.** `uv run baby-sleep metrics-reader-sql dev`, save its password (`metrics_reader` (STAGING)), and run the SQL in the **staging** project's SQL Editor. The same, plus two columns of `chat_traces` (`created_at`, `error`) for the 429 refusals, which production's login never gets. The check should be empty here too.
3. **Two connection strings**, each through its own project's **session pooler** (project → Connect → Session pooler), like the collector's: `postgresql://metrics_reader.<project-ref>:<password>@<pooler host>:5432/postgres?sslmode=require`. Production's project ref and pooler host differ from staging's.
4. **Two Actions secrets**, after step 0. **Where depends on your answer to question 9:** if you chose the GitHub environment, create them **in that environment** (GitHub → Settings → Environments → `project-metrics` → Environment secrets), never under repository secrets, and only after the workflow has its `environment: project-metrics` line (a small change to PR #397; without it the run can't see them and is red). Otherwise as repository secrets (GitHub → Settings → Secrets and variables → Actions), where any pushed branch's workflow can use them: **`METRICS_PROD_READ_DB_URL`** (production's string) and **`METRICS_STAGING_READ_DB_URL`** (staging's). **Check the project ref in each string before saving:** both logins are called `metrics_reader`, so production's string in the staging secret would work and show production's numbers as `dev` without any error.
5. **Render (optional, your decision in #382's PR).** Three more secrets: **`RENDER_API_KEY`**, a **new** read-only key made like the agents' one ([MCP.md](MCP.md), "Render key"): Render → Account Settings → API Keys → Create API key, name `metrics-collector`, **Clear all**, then grant only **Monitoring: Read** (leave Services off: its Read level also shows environment variable values); and **`RENDER_PRODUCTION_SERVICE_ID`** and **`RENDER_STAGING_SERVICE_ID`**, the `srv-…` in the URL of `baby-sleep` and of `baby-sleep-staging` on Render. Without them the two Render sources are skipped (the run stays green) and the dashboard's Render link is the place to look. A run with a key logs `render bandwidth: N rows written` and `render hours: N rows written`, or a short error such as `Render: GET /metrics/cpu: 403`. Hours are counted from Render's CPU samples, 1 minute each (#410); `render hours: 0 rows written` means Render sent no samples. **If the key is refused (403), leave Render out** (delete the secret; the sources are skipped again). Never add "Services: Read" to make it work: that key could read production's environment variables, and it would sit where any pushed workflow can use it.
   - **Compare the first run with Render's own page before trusting the charts.** After step 6, open Render → Billing (or the workspace's usage page) and compare this month's free instance hours and bandwidth with the dashboard's "Render hours this month" and the bandwidth chart, for the days both cover. Hours are an estimate from 1-minute samples: expect them slightly below Render's (a few percent) for a service that often sleeps and wakes up ([PROJECT_METRICS.md](PROJECT_METRICS.md#usage-by-service-dashboard-3)). Only the days since the first run with a key (and the 6 before it) are in the dashboard. If the numbers are far apart, delete the `RENDER_API_KEY` secret and say so in an issue: the charts stop growing and the link at the top of the dashboard stays.
6. **Run it once:** Actions → **Project metrics (daily, staging)** → Run workflow. Its log adds `llm use (dev)`, `llm rate limits (dev)`, `database size (dev)`, `llm use (prod)` and `database size (prod)`, each followed by `written` (no number: the log is public, and how many rows production has says how often its chatbot is used), then `actions minutes`, `render bandwidth` and `render hours` with a row count (or `skipped`). `FAILED … (METRICS_PROD_READ_DATABASE_URL is not set)` means step 4; `(OperationalError)` means the string of step 3; `(no row-level-security policy lets this login read llm_calls)` means step 1's SQL didn't run whole.
7. **Look:** Grafana → Baby Sleep project → **3. Usage by service** (after the dashboard files are copied); **0. It works** shows **4**. For staging, the day's LLM calls and tokens equal `uv run baby-sleep usage` run with staging's settings that day. One difference is possible in the **provider**, not in the totals: the collector has no LLM settings, so it tells the provider from the model's name; a model whose name it doesn't know is `other` on the dashboard (and has no limit line) where `usage`, with the server's settings, shows it under Groq. Likewise a provider or model name that isn't a short label shows as `other`.

**User interaction (once, after #383 is merged into `dev`, about 5 min; no new secret).** The collector also counts how the app is used per day: new sign-ups, active people, sleeps logged, comments, chat questions and chat answers by step ([PROJECT_METRICS.md](PROJECT_METRICS.md#user-interaction-dashboard-4)). The `metrics_reader` login gets **no new right on any table** for this. Instead the SQL below creates three small functions in each database, in a schema of their own (`metrics_counts`), that return only counts per day, and lets `metrics_reader` call them ([what the login can reach](PROJECT_METRICS.md#what-the-login-can-reach-for-these-counts)). Until you run it, the daily run is red for these sources only ("the counting functions are missing"); everything else is written as before.

1. **Production.** Which command depends on whether you already ran step 1 of "Usage by service" above:
   - **The login exists** (you ran it): on your PC, on an up-to-date `dev` (`git pull` first; an older copy has no `--add`), `uv run baby-sleep metrics-reader-sql prod --add`. It prints no password; the login, its secret and its table rights stay as they are. Supabase → the **production** project → SQL Editor → paste the SQL, from the first line that starts with `--` (the plain sentences above it are for you and fail as SQL) → Run. Run it **in the SQL Editor** (as `postgres`, which owns the app's tables): the functions count with the rights of whoever creates them.
   - **The login doesn't exist yet:** do step 1 of "Usage by service" as written (`metrics-reader-sql prod`, without `--add`): since #383 that SQL makes the functions too. Don't run both.
   - Not sure which? Run `--add`: where the login is missing it stops with "the login metrics_reader does not exist here" and changes nothing.
   - The last result is the check ("everything the login can reach beyond the list") and should be **empty**. A row there names what is wrong: another function the login may call that runs with its owner's rights, someone else who may call the counting functions, a counting function that is missing or not as created (its `search_path`, its owner), a group the login belongs to. (On Supabase this check was not run before the merge; if it lists a function of Supabase's own, tell the agents: it is a finding, not something to ignore.)
   - **Don't add `metrics_counts` to "Exposed schemas"** (Supabase → Settings → API): it must stay out of the Data API.
2. **Staging.** The same with `dev`: `uv run baby-sleep metrics-reader-sql dev --add` (or the full `dev` SQL if the login doesn't exist), in the **staging** project's SQL Editor.
3. **Run it once:** Actions → **Project metrics (daily, staging)** → Run workflow. Its log adds `user interaction (dev)`, `chat answers (dev)`, `user interaction (prod)` and `chat answers (prod)`, each followed by `written` (never a number). What a `FAILED` line means; in each case the other sources are still written and the earlier rows stay:
   - `the counting functions are missing` or `this login may not call the counting functions`: step 1 or 2 wasn't run in that project, or not all of it (one function missing or closed gives the same line).
   - `the counting functions are version N, the collector expects M`: a definition changed in the code since you ran the SQL. Run the `--add` SQL of the current `dev` again in that project (it replaces the functions; nothing else changes).
   - `the counting functions refused to count: row level security hides the app tables from their owner`: the functions were created by a login that can't read the app's tables. Run the `--add` SQL again in the SQL Editor.
4. **Look:** Grafana → Baby Sleep project → **4. User interaction** (after the dashboard files are copied): production first, the **Environment** switch at the top shows staging. The last day shown is **yesterday (UTC)**: only finished days are counted. **0. It works** shows **5**. Staging's demo baby and its accounts are counted like any other, so staging shows at least 1 active person and a few sleeps every day (the daily demo refresh).
5. **Later, when a definition changes** (a PR that changes `reader_counts.sql` says so under "What you need to do"): run `--add` again in both projects, as in the second point of step 3. Such a PR always has a security review: these functions run with `postgres`'s rights.

**Empty dashboards, but the daily run is green or its log ends with `dashboards: FAILED`** (#436). Row level security was switched on for a table of `metrics` (the repository does that for `metrics.plan_limits` and `metrics.task_tokens` only; Supabase's advisor suggests it for the others) and no policy lets `metrics_grafana` read it: Grafana then gets 0 rows and no error. The numbers are safe, they are only hidden. (Green and still empty after step 1: a *restrictive* policy added by hand isn't caught; look for one in Supabase → Authentication → Policies, schema `metrics`.)

1. **Run the collector:** Actions → **Project metrics (daily, staging)** → Run workflow. Every run gives each table that lacks one the policy `metrics_grafana_reads` (read only, for `metrics_grafana` only), then checks. Green: reload the dashboard. Row level security can stay on.
2. **Still red with `row level security hides 'metrics.…' from Grafana` or `Grafana has no SELECT right on 'metrics.…'`:** another login made that table, so the collector can't add the policy and Grafana wasn't given the right to read it (or someone took the right away). **First check what the table holds:** only daily counts belong in `metrics`. If you don't recognise it, or it holds anything about a person, don't run this; find out who made it. Then, in the **staging** project's SQL Editor, for each table named (`some_table` here):

```sql
DROP POLICY IF EXISTS metrics_grafana_reads ON metrics.some_table;
CREATE POLICY metrics_grafana_reads ON metrics.some_table FOR SELECT TO metrics_grafana USING (true);
GRANT SELECT ON metrics.some_table TO metrics_grafana;
```

3. **`the policy of 'metrics.…' failed (…)` or `the check failed (…)`:** the day's rows were written, but that table was busy or the check couldn't finish. Run the workflow again; if it stays, open an issue with that line.

**To take a login away again** (for example when its password may have leaked): `uv run baby-sleep metrics-reader-sql prod --remove` (or `dev`) prints the SQL; run it in that project's SQL Editor and delete the Actions secret. For production it is:

```sql
BEGIN;
ALTER ROLE metrics_reader NOLOGIN;  -- closes the door at once
COMMIT;                             -- ...and for good, even if a line below fails
DROP POLICY IF EXISTS metrics_reader_reads ON public.llm_calls;
REVOKE ALL ON public.llm_calls FROM metrics_reader;
REVOKE ALL ON SCHEMA public FROM metrics_reader;
DROP FUNCTION IF EXISTS metrics_counts.version();
DROP FUNCTION IF EXISTS metrics_counts.interaction_daily(date, date);
DROP FUNCTION IF EXISTS metrics_counts.chat_answers(date, date);
DROP SCHEMA IF EXISTS metrics_counts;  -- (#383) the counting functions go with the login
DROP ROLE metrics_reader;
```

Staging's has two more lines, for `chat_traces`. The last result is a check and should be empty. (`DROP OWNED BY metrics_reader` looks shorter but Postgres refuses it to a login that isn't a superuser, as Supabase's `postgres` isn't.)

**Reading the dashboards from a Claude session (#384).** Sessions that load `.mcp.json` get Grafana's MCP server, read-only: it lists the dashboards and shows their panels and SQL as Grafana has them. Nothing to set up in the cloud; what it can and can't do, and what the `claude-dashboards` token can reach: [MCP.md](MCP.md).

**Changing a dashboard.** The files in `grafana/dashboards/` are the source. A change is a PR; after it merges into `dev`, the session that merged it runs `uv run baby-sleep grafana-dashboards` (or `--dry-run` first to see what would change). A chart you change by hand in Grafana is overwritten at the next copy: to keep it, export its JSON (Share → Export) into the file in a PR, without Grafana's `id` and `version` lines.

---

## Where secrets live (checklist)

| Secret | Password manager | Render env | GitHub secret | Your PC |
|---|---|---|---|---|
| Supabase DB password / `DATABASE_URL` | ✅ | ✅ | – | typed in for the backup before each release (§4) |
| Gmail app password (used by Supabase's SMTP settings; `SMTP_PASSWORD` on Render is no longer read, empty it after the release: [step 5](#5-after-the-release-to-production)) | ✅ | – | – | – |
| App Gmail account + backup codes | ✅ | – | – | – |
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` | public, no need | ✅ | – | – |
| Production Supabase secret key (`SUPABASE_SECRET_KEY`, invitation emails) | ✅ | ✅ | – | – |
| Groq API key (`LLM_API_KEY`), and `LLM_FALLBACK_API_KEY` if used | ✅ | ✅ both services | – | – |
| `BACKUP_PASSPHRASE` (encrypts every backup, old and new) | ✅ | – | – | typed in for each backup (§4) |
| Staging `DATABASE_URL` | ✅ | ✅ staging service | ✅ `STAGING_DB_URL` | only typed in when needed |
| Staging `SUPABASE_URL` | public, no need | ✅ staging service | ✅ `STAGING_SUPABASE_URL` | – |
| Staging Supabase secret key | in Supabase | ✅ staging service (`SUPABASE_SECRET_KEY`) | ✅ `STAGING_SUPABASE_SECRET_KEY` | optional, local `.env` |
| `SENTRY_DSN` | optional | ✅ | – | – |
| Supabase access token for the agents' MCP (`claude-agents-mcp`, [MCP.md](MCP.md)) | ✅ | – | – | – (network secret on the cloud environment `baby-sleep-app`) |
| Render API key for the agents' MCP (`claude-agents-mcp`) | ✅ | – | – | – (network secret on the cloud environment `baby-sleep-app`) |
| GitHub token for the task table ([Task table](#task-table-toolstaskshtml): this repository only, Issues read and write, 30 days) | optional | – | – | the browser you open `tools/tasks.html` in (readable by other local HTML files; if leaked, delete it on GitHub first) |
| Staging `metrics_collector` password (project dashboards, [Project dashboards](#project-dashboards-grafana)) | ✅ | – | ✅ `METRICS_COLLECTOR_DB_URL`, the whole connection string (#380, the daily collector) | – |
| Production `metrics_reader` password (#382: reads four columns of `llm_calls`; #383: may also call the three counting functions, which return daily counts, [described here](PROJECT_METRICS.md#what-the-login-can-reach-for-these-counts)) | ✅ | – | ✅ `METRICS_PROD_READ_DB_URL`, the whole connection string | – |
| Staging `metrics_reader` password (#382) | ✅ | – | ✅ `METRICS_STAGING_READ_DB_URL`, the whole connection string | – |
| Render API key for the collector (#382, optional; a key of its own with Monitoring: Read only, not the agents' MCP key) | ✅ | – | ✅ `RENDER_API_KEY` (and the two service ids, `RENDER_PRODUCTION_SERVICE_ID`, `RENDER_STAGING_SERVICE_ID`) | – |
| Staging `metrics_grafana` password | ✅ | – | – | – (in Grafana's data source `baby-sleep-metrics`) |
| Grafana token for the agents (`claude-dashboards`, Editor) | ✅ | – | – | – (network secret on the cloud environment `baby-sleep-app`) |

A secret that leaked (pasted in a chat, an issue or a screenshot)? Replace it the way [Replace the secrets pasted on 3 Dec](#replace-the-secrets-pasted-on-3-dec-s016) does: a new one, everywhere in its row above, a check, then revoke the old one.

Never commit `.env`. It's in `.gitignore`.
