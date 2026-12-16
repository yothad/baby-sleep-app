---
description: Priorities session with Yotam — triage new issues and answer open questions.
---

Run a priorities session with Yotam (`docs/DEVELOPMENT.md` §4).

1. Gather: open issues labelled `needs-triage`, open `needs-decision` questions, and the current P1 list.
2. Show a short overview: how many of each, and anything S1/S2.
3. Go through them **one at a time** (questions first if they block work):
   - what it is in plain words, how big (small / medium / large), which milestone in `docs/product/ROADMAP.md` it serves (or none), and whether it touches a flagged area (DEVELOPMENT.md §2);
   - for a large feature: suggest `needs-spec` (a PRD before building, `docs/prd/README.md`);
   - your suggested **milestone** (every triaged issue gets one, except `backlog` ones, DEVELOPMENT.md §4 "What gets worked on, in order"; a bug in today's app usually goes in the current one) and priority inside it (P1 next, P2 soon, P3 last), or recommended option, with one line why;
   - wait for Yotam's answer before moving on. Group similar small items if he prefers.
4. Apply his answers on GitHub: milestone (REST: `gh api -X PATCH repos/yothad/baby-sleep-app/issues/{n} -F milestone=<number>`; `-F` sends a number, `gh issue` fails in a cloud session), priority label, remove `needs-triage`; for questions, post his answer as a comment and remove `needs-decision`. Close duplicates or items he rejects, with a one-line reason.
5. If the order of features changed, update `docs/BACKLOG.md` on a `docs/` branch and open a PR. If the milestones changed, update `docs/product/ROADMAP.md` (and its change log) in the same PR. If an answer sets a lasting rule, add a decision record (`docs/decisions/`).
6. End with the current milestone (open issues left, exit criteria still open), the new top of its queue (P1, in order) and what the next agent cycle will pick up. If every issue of the current milestone is closed, go through its exit criteria with Yotam; he closes the milestone on GitHub when they're met, and the next one becomes current.

Yotam decides; never set a priority he hasn't confirmed. An issue without a **Done when** gets one written with Yotam before it gets a priority.
