# 0012: A consultant may invite a parent only while the family has no parent

- **Date:** 2026-12-15 · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted; to be built in #15 (Milestone 7, the consultant)
- **Came from:** #15 (QA)

## Context
Today any member with read access may invite a **parent**, consultants included. That's needed when a consultant creates a family and invites its parents. But it also works in a family the parents created, whenever a parent seat is free: a consultant could invite a second address of their own as "parent" and keep permanent access, or add someone the family didn't choose.

## Options
1. **Keep as is.** Good: simplest. Bad: the privacy risk above.
2. **Consultants invite parents only while the family has no parent yet.** Good: keeps the consultant onboarding flow; removes the way to stay in a family for good. Bad: a consultant can't help a single parent invite their partner.
3. **Option 2, and tell the parents whenever someone else invites a parent.** Good: also visible. Bad: more work, needs a notification channel.

## Decision
Option 2. After the first parent joins, only parents invite parents.

## Consequences
- `services/family.create_invitation` refuses a consultant's parent invitation once the family has a parent (with a clear message, English and Hebrew); API tests for both cases. A flagged change (who can see what).
- [APP_LOGIC.md](../APP_LOGIC.md) §2–§3 change when it's built.

## When to revisit
If consultants need to add a second parent for families in practice.
