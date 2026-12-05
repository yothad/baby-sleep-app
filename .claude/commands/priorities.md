---
description: Priorities session with Yotam — triage new issues and answer open questions.
---

Run a priorities session with Yotam (`docs/DEVELOPMENT.md` §4).

1. Gather: open issues labelled `needs-triage`, open `needs-decision` questions, and the current P1 list.
2. Show a short overview: how many of each, and anything S1/S2.
3. Go through them **one at a time** (questions first if they block work):
   - what it is in plain words, how big (small / medium / large), and whether it touches a flagged area (DEVELOPMENT.md §2);
   - your suggested priority (P1 next, P2 soon, P3 someday) or recommended option, with one line why;
   - wait for Yotam's answer before moving on. Group similar small items if he prefers.
4. Apply his answers on GitHub: priority label, remove `needs-triage`; for questions, post his answer as a comment and remove `needs-decision`. Close duplicates or items he rejects, with a one-line reason.
5. If the order of features changed, update `docs/BACKLOG.md` on a `docs/` branch and open a PR.
6. End with the new top of the queue (P1, in order) and what the next agent cycle will pick up.

Yotam decides; never set a priority he hasn't confirmed.
