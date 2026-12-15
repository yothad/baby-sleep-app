# 0010: Invitation emails go through Supabase only

- **Date:** 2026-12-08 · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted
- **Came from:** #172, PR #177 (docs/SETUP.md "Invitation emails through Supabase")

## Context
Invitations were sent by the app through Gmail SMTP. Render's free plan blocks outgoing SMTP ports, so on Render the emails failed while the app still said "sent" (#172).

## Options
1. **Keep SMTP and find a host that allows it.** Bad: a paid plan or a new service.
2. **A transactional email service.** Bad: a new outside service and account; most useful tiers aren't free for long.
3. **Ask Supabase Auth to send them** ("Invite user" for new addresses, the sign-in link for existing ones), through the app Gmail Supabase already uses. Good: free, no new service. Bad: shares Supabase's hourly email limit with sign-ups and password resets.

## Decision
Option 3. The app keeps its own invitation and link; Supabase only delivers the email. If it can't be sent, the inviter sees "The email couldn't be sent: copy this link…", never "sent". The inviter never learns whether an address already has an account.

## Consequences
- Needs `SUPABASE_SECRET_KEY` on each Render service and the email templates in both Supabase projects (BACKLOG S0.18). Without them, every invitation shows the copy link.
- Without Supabase there's no email fallback; one is in the backlog as "not planned".

## When to revisit
If the shared email limit is reached, or the app moves off Render's free plan.
