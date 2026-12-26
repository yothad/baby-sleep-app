# 0014: When a parent ends a consultant's access, only a parent can give it back

- **Date:** 2026-12-15 · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted; to be built in #8 (Milestone 7, the consultant)
- **Came from:** #8 (QA), the APP_LOGIC review

## Context
A consultant's access has an end date. Parents or the consultant may change it, and a consultant whose date ran out may extend it again (the sign-up plan wanted that, so a consultant can carry on without asking). But the same works after a parent taps **End access now**: the consultant taps **Extend** and sees the family again, and the parents aren't told.

## Options
1. **Keep as is.** Good: no work. Bad: a parent's deliberate "end now" means nothing.
2. **Remember that a parent ended it; after that only a parent can extend.** Good: the parent's choice holds; the consultant keeps the "Access ended" entry in their client list. Bad: one new column.
3. **"End access now" removes the consultant, like Remove.** Good: no new column. Bad: the consultant loses the entry and the history of the family in their list.
4. **The ended consultant can only ask; a parent approves.** Good: friendly. Bad: needs a request flow and a way to tell the parents.

## Decision
Option 2. "End access now" ends access for the consultant too: they can no longer extend their own access for that family. A parent can still set a new date, or invite them again. A date that simply ran out still lets the consultant extend, as today.

## Consequences
- A new column on the membership (e.g. `ended_by_parent_at`), set by "End access now" and cleared when a parent sets a new date. A migration and an access change: a flagged change (plan under "Needs your OK").
- `services/family.update_consultant_access` refuses the consultant's own extension with 403 and a clear message (English and Hebrew); the app hides **Extend** for that family and says "A parent ended your access".
- Tests: the failing test in #8, plus "a parent can restore it" and "a date that ran out can still be self-extended".
- [APP_LOGIC.md](../APP_LOGIC.md) §2 changes when it's built.

## When to revisit
If consultants need a way to ask for access back (option 4).
