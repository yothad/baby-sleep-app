# 0005: Agents run in the cloud, nightly and on demand

- **Date:** 2026-12-03 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted
- **Came from:** setup task S0.9 and S0.12 in BACKLOG.md (DEVELOPMENT.md §3 "Where the agents run", §4 "When it runs")

## Context
The agents need somewhere to run that doesn't depend on Yotam's PC being on and never touches his local folder, and a time when Claude's usage limit is fresh.

## Options
1. **On Yotam's PC.** Good: his tools and settings. Bad: the PC must be on; agents could touch his working copy.
2. **Claude Code in the cloud, a scheduled nightly cycle plus cycles on demand.** Good: independent of the PC, a fresh copy of the repo each time, runs while he sleeps. Bad: nothing survives the session unless it's on GitHub.

## Decision
Option 2. The nightly cycle runs as the scheduled task "Baby Sleep nightly agent cycle" at 01:42 Israel time, in the cloud environment `baby-sleep-app`; Yotam can also ask for a cycle at any time. The report continues in his Claude Code session for the project, with no phone notification.

## Consequences
- **Nothing lives only in a session:** issues, questions, plans and code always go to GitHub.
- The cloud environment holds only what the agents need (a Groq key, read-only staging and Render keys), never production database or admin keys (S0.14, S0.19).

## When to revisit
If the nightly time keeps hitting the usage limit, or the reports need to reach Yotam elsewhere.
