# 0013: The app gets its own domain before Google Play, paid by Yotam

- **Date:** 2026-12-15 (proposed 5 Dec) · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted; to be done in #41 (Milestone 4, Google Play)
- **Came from:** #41 (priorities session, 5 Dec)

## Context
A Google Play app that wraps a web app is tied to its web address (verified by `/.well-known/assetlinks.json`). Changing the address after publishing is painful. Today the app lives at `baby-sleep-slmp.onrender.com`. The project's rule is "no money" (DEVELOPMENT.md §1 rule 8).

## Options
1. **Own domain** (about $10–15 a year). Good: professional, portable between hosts. Bad: costs money.
2. **Publish on the onrender.com address.** Good: free. Bad: tied to Render and that service name for good.

## Decision
Option 1, before publishing to Google Play: **the one accepted exception to the no-money rule.** Yotam buys and owns the domain; agents never pay for anything.

## Consequences
- #41: the domain on staging and production, Supabase redirect URLs, invitation links and the manifest updated, `assetlinks.json` served, the steps in `docs/SETUP.md`.
- Any other cost still needs its own decision.

## When to revisit
If the app isn't going to Google Play after all.
