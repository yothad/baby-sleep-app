# Sign-up, invitations and comments

> **The original plan (Dec 2026), kept for its funnels and reasons.** The rules as built today are in [APP_LOGIC.md](APP_LOGIC.md) §1–§3 and §9; where they differ, APP_LOGIC wins. Decision records not built yet (e.g. [0012](decisions/0012-consultants-invite-first-parent-only.md), [0014](decisions/0014-parent-end-access-is-final.md)) describe the future rule; until they're built, APP_LOGIC is the current behaviour.

## Decisions (made while you were away; easy to change)

| Topic | Decision |
|---|---|
| Identity | **Supabase Auth**, email + password with email confirmation. Google sign-in can be switched on later in Supabase. The old built-in login is removed. |
| Existing accounts | Existing users **sign up again with the same email**; the app links them to their existing account and data automatically (once the email is confirmed). |
| Account types | Chosen at sign-up: **Parent** or **Sleep consultant**. Decides the home screen; the actual permissions come from each membership's role. |
| Members per baby | Max **2 parents** and **1 active consultant** at a time. |
| Consultant end date | Required when a consultant is added or invited (default: 8 weeks from today). **Parents and the consultant** can both change it. Parents can also **end access now**. After the date the consultant can't see the family's data, but the family stays in their client list as "Access ended". |
| Who can invite whom | Parent → partner (parent) or consultant. Consultant → parents of a family they work with. |
| Invites | Email with a single-use link, valid **14 days**. The inviter can also copy the link (handy for WhatsApp later). Only an account signed in with the invited email can accept it (#478, Yotam's decision on 25 Dec 2026): another email is refused with a message saying which email to log in with. Before #478, whoever was logged in accepted it (the token was the proof). |
| Comments | Every member (parents and consultant) can comment **on a sleep** or in the baby's **general notes**. Authors can delete their own comments. A consultant whose access ended can't read or write. |
| Data ownership | Parents always keep all data. Removing or expiring a consultant never deletes anything. |
| Billing | Not built. Consultants are a first-class account type, so a future plan or subscription attaches to them. |
| Language | English. |

## Funnels

**A. Parent signs up alone**
Sign up (choose "Parent") → confirm email → log in → "Add your baby" (name, birth date) → main screen → dismissable "Invite your partner / consultant" card.

**B. Partner joins (parent invites parent)**
Email "Yotam invited you to Gili's sleep log" → open link → invite page shows who invited them and to what → sign up (email prefilled) or log in → accepted → main screen for that baby.

**C. Consultant brings a family**
Sign up (choose "Sleep consultant") → client list (empty) → **Add family**: baby name, birth date, end date, parent email(s) → parents get invites → they join via funnel B.

**D. Parent invites a consultant**
Family screen → **Invite consultant** (email + end date) → consultant opens the link → sign up as consultant (preselected) or log in → the family appears in their client list.

## Data model changes (migration 0003)

- `users`: `auth_id` (Supabase user id, unique), `account_type` (`parent` | `consultant`). The old `password_hash` column became optional here and was dropped later (#132).
- `babies`: `created_by_id`.
- `baby_members`: `access_until` (consultants only), `added_by_id`.
- `invitations` (new): baby, email, role, `token_hash` (SHA-256; the raw token only goes into the link), `access_until`, `invited_by_id`, `expires_at`, `accepted_at`, `accepted_by_id`, `revoked_at`.
- `comments` (new): baby, optional sleep, author, body, timestamps.
- Row Level Security switched on for the new tables (blocks Supabase's REST API, like the others).

## API

| Method | Path | Who |
|---|---|---|
| GET | `/api/config` | public: Supabase URL + publishable key for the app |
| GET | `/api/me` | any logged-in user: profile, account type, babies with role and access end date |
| PATCH | `/api/me` | change own display name / account type |
| POST | `/api/babies` | parent (becomes parent) or consultant (becomes consultant, needs `access_until`) |
| GET | `/api/babies/{id}/members` | members: people, roles, end dates, pending invites |
| PATCH | `/api/babies/{id}/members/{member_id}` | change a consultant's `access_until`: parents, or the consultant themself |
| DELETE | `/api/babies/{id}/members/{member_id}` | parent removes the consultant; anyone can leave |
| POST | `/api/babies/{id}/invitations` | parent: parent or consultant; consultant: parent |
| DELETE | `/api/babies/{id}/invitations/{inv_id}` | revoke a pending invite (parents, or the inviter) |
| GET | `/api/invitations/{token}` | public: what the invite is for (baby, inviter, role) |
| POST | `/api/invitations/{token}/accept` | logged-in user |
| GET/POST | `/api/babies/{id}/comments` | members with current access |
| DELETE | `/api/babies/{id}/comments/{comment_id}` | the author |
| (existing) | `/api/babies/{id}/sleep/...` | parents write; consultants read (only while access lasts) |

## Email

Invite emails are sent through **Supabase Auth's "Invite user"** when the server has `SUPABASE_SECRET_KEY` (#172: Render's free plan blocks SMTP ports, so the backend can't reach Gmail itself). Supabase emails our invite link (the email's button signs the person in, they choose a password and their name, then accept). An address that already has a login can't be invited by Supabase, so it gets a Supabase sign-in link to the same invitation instead; both answer "sent", so the answer never reveals whether an address has an account. Our invitation row and token stay the source of truth. Without the secret key (or with an `http://` local Supabase), no invitation email is sent: the backend logs an error and the inviter gets the copy link. There is no SMTP fallback (a fallback that works on Render is in the backlog). The inviter is told "sent" only when the email really went; otherwise they get the copy-link button (also after a consultant's "Add family").

Supabase Auth sends its own emails (confirm sign-up, reset password) through the SMTP settings in the Supabase dashboard.
