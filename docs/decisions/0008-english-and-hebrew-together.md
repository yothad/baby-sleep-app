# 0008: English and Hebrew together; English is the default

- **Date:** 2026-12-10 (English only, 2026-12-03) · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted; replaces "English only for now" (3 Dec)
- **Came from:** the Hebrew pass, #44 (CLAUDE.md rule 5, DEVELOPMENT.md §1 rule 6)

## Context
On 3 Dec the app was English only for now, with Hebrew planned as a later pass (`static/i18n.js`). As Hebrew screens arrived, adding English strings first and translating later left screens half-translated and meant a second pass over every PR.

## Options
1. **English first, Hebrew in a later pass.** Good: faster PRs. Bad: half-translated screens; translation debt.
2. **Every new string in `en.json` and `he.json` together.** Good: Hebrew is always complete; each screen is checked in both languages once. Bad: a little more work per PR.

## Decision
Option 2, from 10 Dec: every new user-facing string goes into both locale files in the same PR, never hard-coded, and screens are checked at 360 px in both languages without breaking right-to-left. English stays the default language; Hebrew is used when the person picks it, and the choice is remembered. `i18n.js` still falls back to English for any missing key.

## Consequences
- The reviewer checks both locale files; a test that every English key has a Hebrew one would make this automatic (suggested in the 15 Dec review).
- The chatbot answers in English; Hebrew through translation is Track B (learning plan module 10).

## When to revisit
If another language is added, or Hebrew becomes the default for most families.
