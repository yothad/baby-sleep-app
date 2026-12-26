# 0001: Keep a leaving family's baby log for research, with consent and without identifying details

- **Date:** 2026-12-15 · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted (the legal check is open: #269)
- **Came from:** the account deletion PRD ([prd/0001](../prd/0001-39-account-deletion.md), #39), PR #268

## Context
When a family deletes its account, the simple answer is to delete everything. But real sleep logs are what the app needs to learn from (for example #37, choosing "stable" thresholds from real data), and a baby's sleep times without its name say little about the family.

## Options
1. **Delete everything.** Good: the clearest privacy promise. Bad: the data is lost for research.
2. **Keep the log without identifying details, if the parent agreed at sign-up.** Good: data for research, with a clear yes from the parent. Bad: two new columns, a sign-up question, and "anonymous" is weak while there are few families.
3. **Always keep it, and only say so in the privacy policy.** Good: the most data. Bad: the weakest consent; parents may not expect it.

## Decision
Option 2. At sign-up, an unticked checkbox asks whether the baby's sleep times may be kept for research if the family leaves; it can be changed in Settings, and existing users are asked once. When the last parent of a baby deletes their account, the baby's log is kept if they agreed: the name, the exact birth date (month and year stay), notes, comments, chat and memberships are removed. Otherwise the baby is deleted.

## Consequences
- Columns `users.research_consent_at` and `babies.anonymised_at`; anonymised babies are left out of the app, the demo refresh and the usage report.
- The privacy policy (#40) must explain research use and backups.
- With only a few families, removing the name doesn't make a log truly anonymous, so consent is the real safeguard.

## When to revisit
When #269 reports what Israeli privacy law, GDPR and Google Play require; before strangers use the app (Milestone 4, Google Play); or if the research data is ever published or shared.
