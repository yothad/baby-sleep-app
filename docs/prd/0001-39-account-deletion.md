# 0001: Account deletion

- **Issue:** #39 · **Milestone:** Milestone 1, our family and a few friends use it ([ROADMAP](../product/ROADMAP.md)); the public web link (slice 4) is for Milestone 6, Google Play
- **Status:** draft (15 Dec 2026), waiting for Yotam's answers to the open questions
- **Flagged areas** (DEVELOPMENT.md §2): deleting data · database (one new column, `babies.anonymised_at`) · who can see what · Supabase (an outside service).

## Problem
Once real families use the app, anyone must be able to leave and take their data with them. Today there is no way to do this: Yotam would have to delete rows by hand on production. It's also a privacy promise the privacy policy (#40) has to make, and Google Play requires it (in the app and through a web link) before the app can be listed.

## User stories
- As a **parent**, I want to delete my account, so that the app no longer holds my details or my baby's sleep log.
- As a **parent who shares a baby with the other parent**, I want to delete my account without deleting the log my partner still uses.
- As a **consultant**, I want to delete my account when I stop using the app, without taking away what I wrote to the families.
- As **anyone**, before I delete, I want to know exactly what will be deleted and what stays, and have the chance to download the log first.
- As **Yotam**, I want to keep the sleep log of a baby whose family left, without anything that says who the baby is, so that it can be used for research (e.g. #37, "stable" thresholds from real data).

## What happens to each kind of data

| Data | When the person deletes their account |
|---|---|
| Their login (Supabase Auth user) and `users` row: email, name | **deleted** |
| Their memberships (`baby_members`) | **deleted** |
| A baby where they are the **last parent** | **kept for research, without anything that identifies it** (Yotam, 15 Dec; Q1 on consent): see the next table. Nobody can open it in the app any more, the consultant included |
| A baby that still has **another parent** | **stays**; the sleeps they logged stay, without their name |
| Comments they wrote on a baby that stays | **stay**, shown as written by "a deleted user" (Q2) |
| Chat questions they asked about a baby that stays | **deleted** (Q3) |
| Pending invitations they sent | **revoked** |
| `llm_calls` cost rows | **stay, unlinked** (they hold no question or answer text; already the rule in `models.py`) |
| Production backups on Yotam's PC | **stay until rotated out** (the newest 5 are kept), then gone (Q7) |

**A baby kept for research** (the last parent left):

| Kept | Removed |
|---|---|
| Sleep start and end times, night/nap, where/how tags, how each sleep ended, the daily stats | the baby's name (replaced by "Research baby") |
| The timezone (the sleep day depends on it) | the exact birth date: only the month and year stay (age is what matters for research) |
| `anonymised_at`: when it was anonymised; such babies are left out of the app, the demo refresh and the usage report | sleep notes (free text can name people) |
| | all comments, chat messages and traces, invitations, "Was this right?" dismissals |
| | every membership, so no one can open it |

## Acceptance criteria
- **Given** a parent who is the only parent of a baby (and agreed to research use, Q1), **when** they delete their account, **then** the baby keeps only what the research table lists, nothing on it names the baby or the family, the consultant of that baby gets 404 on it, and the person can't sign in any more.
- **Given** the same parent who did **not** agree to research use, **when** they delete their account, **then** the baby and all its data are deleted.
- **Given** two parents of one baby, **when** one deletes their account, **then** the other parent still sees the whole log, including the sleeps the deleted parent logged, and the deleted parent's comments show as "a deleted user".
- **Given** a consultant following two families, **when** they delete their account, **then** both families keep their logs and the consultant's comments, and the consultant's memberships are gone.
- **Given** a parent of two babies, one shared and one not, **when** they delete their account, **then** only the unshared baby leaves the app (kept for research or deleted, Q1), and the screen said so before they confirmed.
- **Given** the delete screen, **when** it opens, **then** it lists by name which babies leave the app and which stay, says what is kept for research, and offers "Download the log first" (the existing export).
- **Given** a deletion where a baby's log will be deleted, **when** the person confirms, **then** they must type the word shown on the screen first (Q5).
- **Given** the demo account, **when** someone tries to delete it, **then** it's refused with a message, and nothing changes (Q6).
- **Given** Supabase can't be reached, **when** the person confirms, **then** nothing is deleted, and they see "Please try again later" (Q8).
- **Given** someone who isn't signed in, **when** they call the delete endpoint, **then** they get 401; nobody can delete another person's account.
- Every new string is in `en.json` and `he.json`; the screens work at 360 px in both languages.

## Not in this feature
- Deleting only one baby while keeping the account (could be a later feature).
- Removing the other parent or a consultant from a baby (that's the family screen's job).
- A grace period or "undo" after deletion (Q4).
- Deleting data from backups straight away (Q7).
- A tool for exporting or analysing the research data (its own feature, when there is enough data).

## Screens and wording
1. **Settings → "Delete my account"** (at the bottom, in red).
2. **What will happen:** the table above, in plain words, with the person's babies by name: "Leaves the app: Noa's log (you're her only parent). Her sleep times can be kept for research, without her name or anything that says who she is. Will stay: Ari's log (Dana still uses it)." The research choice (Q1), and a "Download the log first" link per baby that leaves the app.
3. **Confirm:** "Delete my account". If a log will be deleted: type `DELETE` (in Hebrew: `מחיקה`) first.
4. **Done:** signed out, a short "Your account was deleted" page.

## Data and privacy
- One endpoint, `DELETE /api/me`, for the signed-in person only; no admin route.
- The deletion runs in one database transaction; the Supabase Auth user is deleted through Supabase's admin API with the existing `SUPABASE_SECRET_KEY` (no new setting).
- The server log records that an account was deleted, with the user id only: never the email or names.
- The privacy policy (#40) explains all of this, including research use and backups.
- **"Without its name" is not fully anonymous while there are only a few families:** Yotam knows them, and exact sleep times plus a timezone and birth month could point to a baby. That's why the parent's agreement (Q1) matters more than the anonymising. Before strangers use the app (Milestone 3 and later), check what privacy law asks for research use of children's data.

## Slices
1. **The rules, no screen:** the migration adding `babies.anonymised_at` (add only), a `services/account_deletion.py` service and `DELETE /api/me` that apply the tables above, babies with `anonymised_at` left out everywhere, and API tests for every role and case in the acceptance criteria. Supabase faked in tests.
2. **The Supabase login:** delete the Supabase Auth user, the order of the steps and what happens when Supabase fails (Q8).
3. **The screen:** Settings → Delete my account, the "what will happen" list, export links, confirmation, English and Hebrew, e2e test.
4. **The web link** (Milestone 6, Google Play): a public `/delete-account` page that signs the person in and shows the same flow.

## Open questions
Each has the recommended option. Answer on this PR ("Q3: option B").
- **Q1, agreeing to research use** (decided: the baby's log is kept for research, Yotam 15 Dec; open: how the parent agrees). *Recommended:* **ask on the delete screen**, as a choice that starts unticked: "Keep Noa's sleep times, without her name, for research". Ticked → kept as in the research table; unticked → deleted. Simple, asked at the moment it matters, and a clear yes. Alternatives: (B) ask at sign-up (a new column on `users`, and existing users need asking once); (C) always keep, with only the privacy policy saying so: most data, but the weakest consent, and parents may not expect it.
- **Q2, comments on a baby that stays:** keep them, shown as "a deleted user". *Recommended:* keep (the other people's conversation still makes sense; it's also what the database already does). Alternative: delete the person's comments too.
- **Q3, chat questions about a baby that stays:** *Recommended:* delete them; they're the person's own words, and the other parent didn't ask them. Alternative: keep them with the baby.
- **Q4, undo:** *Recommended:* none; deletion is immediate and final, made safe by the clear list and the export link. Alternative: a 7-day grace period (needs a new column and a nightly job: much bigger).
- **Q5, confirmation:** *Recommended:* type `DELETE` / `מחיקה` only when a baby's log will be deleted; a plain confirm button otherwise.
- **Q6, demo and test accounts:** *Recommended:* refuse for accounts that are members of a demo baby (`is_demo`), so the demo can't be broken from the app.
- **Q7, backups:** *Recommended:* say in the privacy policy that deleted data stays in the encrypted backups on Yotam's PC until the newest 5 roll past it. Alternative: delete it from backups by hand on request.
- **Q8, Supabase fails:** *Recommended:* delete the Supabase login first, then the database rows. If Supabase fails, nothing is deleted and the person tries again. If the database step fails after Supabase succeeded, the rows are left with no way to sign in, and a CLI command (`baby-sleep delete-account <user id>`, run by Yotam) finishes the job.

## How we'll know it worked
- Yotam deletes a test account on production with each role and checks, in Supabase and the database, that nothing of it is left.
- No support requests asking "how do I delete my account".

## Change log
- 15 Dec 2026: draft (Claude), from issue #39.
- 15 Dec 2026: a last parent's baby is kept for research without its identifying details instead of deleted (Yotam).
