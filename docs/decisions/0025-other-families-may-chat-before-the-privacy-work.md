# 0025: Other families may use the chat before the privacy work is finished

- **Date:** 2026-12-26 · **Decided by:** Yotam
- **Track:** chatbot
- **Status:** accepted
- **Came from:** decision D2 in [the plan review](../chatbot/REVIEW.md#decisions-for-yotam)

## Context
The review recommended keeping other families out of the chat until three things exist: one gate that every outside call passes through, a consent screen, and a provider that doesn't train on what it receives.

## Options
1. **Wait for all three:** Good: families agree first, and nothing they type is used for training. Bad: no feedback from other families until then.
2. **Allow it now:** Good: feedback now. Bad: families aren't asked for consent, and what they type may be kept or used by the provider. Its terms haven't been checked.

## Decision
Option 2, against the review's recommendation.

## Consequences
- No code change: every parent with a baby in the app can already chat.
- What helps today: the baby's name and birth date aren't sent, only the age in months (#457). Free text can still hold other names and health details.
- The privacy work stays in the plan (Modules 2 and 14); it no longer blocks other families.

## When to revisit
Before Google Play (Milestone 4), or if the provider's terms turn out to allow training on what families type.
