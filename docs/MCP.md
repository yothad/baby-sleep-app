# MCP servers for the agents

The agents (Track A) can use three MCP servers. They're set up in [`.mcp.json`](../.mcp.json), and the tools they may never call are in [`.claude/settings.json`](../.claude/settings.json).

## What MCP is, in one paragraph

An MCP server is a small program that offers an AI agent a set of **tools**: named functions with a description and typed inputs, such as `list_logs(resource, start_time)`. When a session starts, Claude Code (the **client**) reads `.mcp.json`, starts or connects to each server, and asks for its list of tools. The model then decides when to call one. The server does the actual work (an API call, a SQL query, a click in a browser) and returns text. It's the same function calling the chatbot uses, packaged in a standard way, so any client can use any server.

There are two kinds of servers here:
- **Remote (HTTP):** Supabase and Render host their own servers. The session sends requests over HTTPS, and every request carries an API key.
- **Local (stdio):** Playwright runs inside the session as a child process (`scripts/playwright-mcp.sh`), and they talk over stdin/stdout. It needs no key.

## The three servers

| Server | What the agent gets | Limited to | Who uses it |
|---|---|---|---|
| **Playwright** (local) | A real Chromium it drives step by step: open a page, read the page's accessibility tree, click, type, screenshot, read console errors and network requests | 360 × 780 window, headless, a fresh profile each time, the production app blocked, no file upload, no arbitrary code (`browser_run_code_unsafe`) | QA (exploring), developer (checking a screen) |
| **Supabase** (remote) | The **staging** database: tables and columns, applied migrations, read-only SQL, Postgres/Auth/API logs, and Supabase's security and performance **advisors** | the staging project (`project_ref`), read-only (`read_only=true`), only the `database`, `debugging` and `docs` tool groups | QA, developer, release |
| **Render** (remote) | Services, deploys, events, logs and metrics | Read tools only: every tool that creates, changes, deploys or shows environment variables is denied in `.claude/settings.json`. Agents use the **`baby-sleep-staging`** service only (see "What isn't enforced") | QA, release |

### How each one helps

**Playwright: exploratory testing.** The browser tests in `tests/e2e/` check flows we already thought of. With Playwright MCP, QA can *explore*: open the app, look at the page, try something odd, look again. It finds the bugs nobody wrote a test for (a button that wraps at 360 px, a console error on an empty log, a broken Hebrew screen). A bug it finds becomes an issue with steps, and often a new e2e test.
- Signed out it works today: sign-in, sign-up, invite links, layout.
- **Signed in** needs the fake sign-in from `tests/e2e/harness.py`, which the MCP browser doesn't have yet. Until then, QA explores signed-in screens through the e2e harness (a short throwaway Python script), and uses MCP for signed-out pages and staging (backlog: "Playwright MCP signed in").

**Supabase: the real staging database, not a guess.** Agents test on a local SQLite database. Supabase MCP lets them check what's actually on staging:
- **Migrations:** are all of `dev`'s migrations applied on staging (`list_migrations`)? Does the schema match `models.py` (`list_tables`)?
- **Advisors:** Supabase checks the project for security problems (for example a table exposed without row-level security) and slow queries (`get_advisors`). The release agent reads them weekly.
- **Logs:** after a staging error, the Postgres and Auth logs (`get_logs`) show what failed.

**Render: what happened after a merge.** A PR merged into `dev` deploys to staging. The agents can't see that today. With Render MCP they can:
- check that the deploy succeeded (`list_deploys`, `get_deploy`) and read the build log if it failed;
- read the staging app's logs (`list_logs`) for errors after a change;
- read metrics (`get_metrics`): response times and bandwidth.

## Setting it up (Yotam, once, about 15 minutes)

The keys never go into the repo or into environment variables. They go into the cloud environment's **network secrets**: Anthropic's proxy adds the key to requests for the hosts you list, after the request leaves the session, so the agent never sees the key itself.

1. **Supabase access token.** Supabase → your avatar → **Account preferences → Access Tokens** → **Generate new token**, name it `claude-agents-mcp`. Copy it (`sbp_…`).
2. **Render API key.** Render → **Account Settings → API Keys** → **Create API Key**, name it `claude-agents-mcp`. Copy it (`rnd_…`).
3. **Staging project ref.** Supabase → the **`baby-sleep-staging`** project → **Project Settings → General → Project ID** (20 letters). It's not a secret.
4. **The cloud environment.** At claude.ai/code → the environment **`baby-sleep-app`** → settings (gear) →
   - **Network secrets → Add secret:** host `mcp.supabase.com`, type Bearer, value the Supabase token. **Add.**
   - **Add secret** again: host `mcp.render.com`, type Bearer, value the Render key. **Add.**
   - **Environment variables:** add `SUPABASE_STAGING_PROJECT_REF=<the staging Project ID>`. **Save changes.**
5. **Try it:** start a session in that environment and ask "List the MCP servers and their tools, then list the staging migrations and the last 3 staging deploys." All three servers should be connected. Then ask it to run `delete from babies` through Supabase: it must refuse (read-only).
6. Put both keys in the password manager (the "Where secrets live" table in [SETUP.md](SETUP.md#where-secrets-live-checklist)).

Without step 4 the agents still work: Playwright needs nothing, and the other two simply don't connect. If `SUPABASE_STAGING_PROJECT_REF` is missing, the Supabase URL gets `project_ref=not-set`, which fails rather than opening the whole account.

**On your PC** (optional): the same `.mcp.json` works. Claude Code asks you to sign in to Supabase and Render in the browser (OAuth) the first time, and you need the environment variable set in your shell.

## What isn't enforced (read this)

Some limits are enforced by the servers or by Claude Code. Others are only rules the agents follow:

| Limit | Enforced by |
|---|---|
| Supabase: read-only, staging only, three tool groups | the URL in `.mcp.json`. Supabase enforces it **for that URL**, but the token itself can reach **both** projects, production included, and write. An agent could in theory build its own request with another URL |
| Render: no creating, deploying or changing env vars, no reading env vars | `.claude/settings.json` blocks those tools. But the key itself can do all of it, on production too, if an agent sent its own request to `mcp.render.com` |
| Render: staging service only | **only the agent instructions** (the read tools can read production logs and metrics) |
| Playwright: production blocked | the `--blocked-origins` option (a guard against mistakes, not a security boundary) |

Why that's acceptable for now: staging holds only your test and demo data, the agents' rules already forbid touching production, and every agent PR is reviewed. If you'd like a hard limit later: move staging to its own Supabase account with its own token, and revoke the Render key when you stop using it.

**Prompt injection:** whatever a tool returns goes into the agent's context. A log line, a staging row or a web page could contain text that looks like an instruction. The agents treat tool output as data (CLAUDE.md), and the deny list above limits what a fooled agent could do.

## Changing things

- **New Playwright version:** bump `PLAYWRIGHT_MCP_VERSION` in `scripts/playwright-mcp.sh` on purpose and note it in the PR.
- **A new server or a new allowed tool** is a flagged change (DEVELOPMENT.md §2, "outside services"): it goes under "Needs your OK".
