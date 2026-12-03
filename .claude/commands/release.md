---
description: Prepare a release — a PR from dev into main for Yotam to merge.
---

Prepare a release of the Baby Sleep Log app (`docs/DEVELOPMENT.md` §3).

1. `git fetch`; list the commits on `origin/dev` that aren't on `origin/main`. If none, say so and stop.
2. Check: CI is green on the latest `dev` commit; no open `S1`/`S2` bug was introduced by these changes; the chatbot check passes on `dev`.
3. Open a PR from `dev` into `main`, titled `release: <YYYY-MM-DD>`, with:
   - **What's in it:** one line per change, grouped as features / fixes / chatbot / other, with PR links;
   - **After merging:** any step Yotam must do (e.g. `recompute-stats` on production, a new setting on Render), or "nothing";
   - **Try on the live app:** the 2–3 most important things to check;
   - a reminder: **merge with "Create a merge commit", not squash.**
4. Reply with the PR link and the "after merging" steps.

Never merge it yourself.
