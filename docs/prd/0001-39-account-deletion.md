# 0001: Account deletion

- **Issue:** #39 · **Milestone:** Milestone 1, our family and a few friends use it ([ROADMAP](../product/ROADMAP.md)); the public web link (slice 5) is for Milestone 4, Google Play
- **Status:** approved by Yotam's answers (15 Dec 2026); in force when PR #268 is merged. What privacy law and Google Play require is researched in #269 and may change this PRD.
- **Flagged areas** (DEVELOPMENT.md §2): deleting data · database (two new columns: `users.research_consent_at`, `babies.anonymised_at`) · who can see what · Supabase (an outside service)
- **Decision record:** [0001 keep a leaving family's baby log for research](../decisions/0001-keep-baby-logs-for-research.md)

## Problem
Once real families use the app, anyone must be able to leave and take their personal details with them. Today there is no way to do this: Yotam would have to delete rows by hand on production. It's also a promise the privacy policy (#40) has to make, and Google Play requires it (in the app and through a web link) before the app can be listed. At the same time, Yotam wants to keep the sleep logs of babies whose family left, without anything that says who they are, for research.

## User stories
- As a **parent**, I want to delete my account, so that the app no longer holds my details.
- As a **parent who shares a baby with the other parent**, I want to delete my account without touching the log my partner still uses.
- As a **consultant**, I want to delete my account when I stop using the app, without taking away what I wrote to the families.
- As **anyone**, before I delete, I want to know exactly what will be deleted and what stays, download the log first, and be able to change my mind for a few seconds after I confirm.
- As a **parent signing up**, I want to choose whether my baby's sleep times may be kept for research if I ever leave, and change that later in Settings.
- As **Yotam**, I want the sleep logs of babies whose families agreed to stay, without anything that says who the baby is, so I can use them for research (e.g. #37, "stable" thresholds from real data).

## Research consent (asked at sign-up)

- **At sign-up**, one checkbox that starts **unticked**: "If I delete my account, my baby's sleep times may be kept for research, without the baby's name or anything that says who they are." A link to the privacy policy (#40) explains it.
- Stored on the person as `users.research_consent_at` (the moment they agreed; empty = no).
- **Settings** shows the choice and lets them change it at any time.
- **People who already have an account** are asked once, the next time they open the app (the same question, the same unticked box; their answer is saved either way, so they aren't asked again).
- **Which parent decides:** the last parent to leave a baby. Their consent at that moment decides whether the baby's log is kept or deleted.
- Consultants aren't asked: they never decide what happens to a baby's log.

## What happens to each kind of data

| Data | When the person deletes their account |
|---|---|
| Their login (Supabase Auth user) and `users` row: email, name | **deleted** |
| Their memberships (`baby_members`) | **deleted** |
| A baby where they are the **last parent**, and they **agreed** to research use | **kept for research, without anything that identifies it** (next table). Nobody can open it in the app any more, the consultant included |
| A baby where they are the **last parent**, and they **didn't agree** | **deleted**, with all its data |
| A baby that still has **another parent** | **stays**; the sleeps they logged stay, without their name |
| Comments they wrote on a baby that stays | **stay**, shown as written by "a deleted user" (Q2) |
| Chat questions they asked about a baby that stays | **deleted** (Q3) |
| Pending invitations they sent | **revoked** |
| `llm_calls` cost rows | **stay, unlinked** (they hold no question or answer text; already the rule in `models.py`) |
| Production backups on Yotam's PC | **stay until rotated out** (the newest 5 are kept), then gone; the privacy policy says so (Q7) |

**A baby kept for research:**

| Kept | Removed |
|---|---|
| Sleep start and end times, night/nap, where/how tags, how each sleep ended, the daily stats | the baby's name (replaced by "Research baby") |
| The timezone (the sleep day depends on it) | the exact birth date: only the month and year stay (age is what matters for research) |
| `anonymised_at`: when it was anonymised. Such babies are left out of the app, the demo refresh and the usage report | sleep notes (free text can name people) |
| | all comments, chat messages and traces, invitations, "Was this right?" dismissals |
| | every membership, so no one can open it |

## Acceptance criteria
- **Given** a parent who agreed to research use and is the only parent of a baby, **when** they delete their account, **then** the baby keeps only what the research table lists, nothing on it names the baby or the family, the consultant of that baby gets 404 on it, and the person can't sign in any more.
- **Given** the same parent who did **not** agree, **when** they delete their account, **then** the baby and all its data are deleted.
- **Given** two parents of one baby, **when** one deletes their account, **then** the other parent still sees the whole log, including the sleeps the deleted parent logged, and the deleted parent's comments show as "a deleted user".
- **Given** a consultant following two families, **when** they delete their account, **then** both families keep their logs and the consultant's comments, and the consultant's memberships are gone.
- **Given** a parent of two babies, one shared and one not, **when** they delete their account, **then** only the unshared baby leaves the app (kept for research or deleted, by their consent), and the screen said so before they confirmed.
- **Given** the delete screen, **when** it opens, **then** it lists by name which babies leave the app and which stay, says whether each leaving baby's log is kept for research or deleted (with a link to change the choice), and offers "Download the log first" (the existing export).
- **Given** the confirmation, **when** the person hasn't typed `delete`, **then** the delete button stays disabled (Q5).
- **Given** the person confirmed, **when** they tap **Undo** within the Undo time, **then** nothing is deleted and they're back on the delete screen. **When** the time passes, **then** the deletion runs. **When** the app is closed or loses the connection during that time, **then** nothing is deleted (Q4).
- **Given** a sign-up, **when** the person doesn't tick the research box, **then** `research_consent_at` stays empty; **when** they change it in Settings, **then** the new choice is saved.
- **Given** an account that existed before this feature, **when** the person next opens the app, **then** they're asked the research question once, and never again after answering.
- **Given** the demo account, **when** someone tries to delete it, **then** it's refused with a message and nothing changes; **and** `baby-sleep demo-refresh` and the demo workflows keep updating the demo as before (Q6).
- **Given** Supabase can't be reached or answers with an error, **when** the deletion runs, **then** nothing is deleted and the person sees "Please try again later"; **given** Supabase answers that the login no longer exists, **then** the deletion goes on (Q8).
- **Given** someone who isn't signed in, **when** they call the delete endpoint, **then** they get 401; nobody can delete another person's account.
- Every new string is in `en.json` and `he.json`; the screens work at 360 px in both languages.

## Not in this feature
- Deleting only one baby while keeping the account (could be a later feature).
- Removing the other parent or a consultant from a baby (that's the family screen's job).
- A grace period after the Undo time (Q4).
- Deleting data from backups straight away (Q7).
- A tool for exporting or analysing the research data (its own feature, when there is enough data).

## Screens and wording
1. **Sign-up:** the research checkbox, unticked, with a link to the privacy policy. **Settings:** the same choice, changeable. **Existing users:** a one-time question when they open the app.
2. **Settings → "Delete my account"** (at the bottom, in red).
3. **What will happen:** the table above, in plain words, with the person's babies by name: "Leaves the app: Noa's log (you're her only parent). Her sleep times will be kept for research, without her name or anything that says who she is [change]. Will stay: Ari's log (Dana still uses it)." A "Download the log first" link per baby that leaves the app.
4. **Confirm:** type `delete` (Yotam, 15 Dec: the same word on Hebrew screens; capital letters don't matter), then "Delete my account".
5. **Undo:** a screen with a countdown and a large **Undo** button, for the app's usual Undo time (`UNDO_MS` in `app.js`, 8 seconds). Only when it ends does the app send the deletion.
6. **Done:** signed out, a short "Your account was deleted" page.

## Data and privacy
- One endpoint, `DELETE /api/me`, for the signed-in person only; no admin route. The Undo time is on the phone: the request is sent only after it ends, so closing the app in time cancels it.
- The database step runs in one transaction; the Supabase Auth user is deleted through Supabase's admin API with the existing `SUPABASE_SECRET_KEY` (no new setting).
- The server log records that an account was deleted, with the user id only: never the email or names.
- The privacy policy (#40) explains all of this, including research use and backups.
- **"Without its name" is not fully anonymous while there are only a few families:** Yotam knows them, and exact sleep times plus a timezone and birth month could point to a baby. That's why the parent's consent matters more than the anonymising. What the law and Google Play require is researched in #269, before strangers use the app (Milestone 3) and before Google Play (Milestone 6).

## Slices
1. **Research consent:** the migration adding `users.research_consent_at` (add only), the sign-up checkbox, the Settings choice and the one-time question for existing users, with tests. Ships first, so the first families can answer before anyone deletes anything.
2. **The rules, no screen:** the migration adding `babies.anonymised_at`, a `services/account_deletion.py` service and `DELETE /api/me` that apply the tables above, babies with `anonymised_at` left out everywhere (the demo refresh included), and API tests for every role and case. Supabase faked in tests.
3. **The Supabase login:** delete the Supabase Auth user before the database rows, and handle its answers (Q8).
4. **The screen:** Settings → Delete my account, the "what will happen" list, export links, typing `delete`, the Undo countdown, English and Hebrew, e2e test.
5. **The web link** (Milestone 4, Google Play): a public `/delete-account` page that signs the person in and shows the same flow.

## Questions and answers
- **Q1, research use:** keep a leaving family's baby log for research, without its identifying details (Yotam, 15 Dec); the parent agrees **at sign-up**, changeable in Settings, existing users asked once (Yotam, 15 Dec). What the law and Google require: #269.
- **Q2, comments on a baby that stays:** keep them, shown as "a deleted user" (Yotam, 15 Dec).
- **Q3, chat questions about a baby that stays:** delete them (Yotam, 15 Dec).
- **Q4, undo:** an Undo button for a few seconds after confirming; after that the deletion is immediate and final (Yotam, 15 Dec).
- **Q5, confirmation:** type `delete` (Yotam, 15 Dec).
- **Q6, demo:** the demo account can't be deleted from the app, and the demo must stay updatable by `demo-refresh` and its workflows (Yotam, 15 Dec).
- **Q7, backups:** deleted data stays in the encrypted backups until the newest 5 roll past it, and the privacy policy says so (Yotam, 15 Dec).
- **Q8, Supabase fails (Yotam, 15 Dec):** a failure doesn't mean the login is already gone: it usually means the request didn't get through (no connection, Supabase down, a timeout, a wrong key), so the login still exists. Delete the Supabase login first, then the database rows. If Supabase answers "this login doesn't exist", it's already gone, so the deletion goes on. Any other failure: nothing is deleted, and the person tries again. If the database step fails after the login is gone, the rows can't be reached by anyone, and a CLI command (`baby-sleep delete-account <user id>`, run by Yotam) finishes the job.

## How we'll know it worked
- Yotam deletes a test account on production with each role, with and without consent, and checks in Supabase and the database that exactly what the tables say is left.
- No support requests asking "how do I delete my account".

## Change log
- 15 Dec 2026: draft (Claude), from issue #39.
- 15 Dec 2026: a last parent's baby is kept for research without its identifying details instead of deleted (Yotam).
- 15 Dec 2026: Yotam's answers: consent at sign-up, Undo after confirming, type `delete`, the demo stays updatable, Supabase login deleted first; privacy research in #269. Approved.
