# Decision records

One file per decision that should still be understood six months from now: a product choice, a design choice, or a rule for how the project is run. Numbered in order. A decision is never edited to say something else: a new record replaces it, and the old one's status says "replaced by NNNN".

- **Template:** [_TEMPLATE.md](_TEMPLATE.md). Chatbot experiments may add the measurement table from [../RAG_LEARNING.md](../RAG_LEARNING.md#decision-record-template).
- **Track** says whose it is: `chatbot` records belong to Yotam's Track B and agents never change them; `app` and `process` records are written by Claude or the agents **when Yotam answers a question that sets a lasting rule** (a `needs-decision` question, a "Needs your OK" answer, or a priorities session), in the same PR that applies the answer.
- Rules in `CLAUDE.md`, `docs/DEVELOPMENT.md` and the agent files state the rule in one line and link the record, instead of retelling the story.
- One-off answers ("use option B in #46") don't need a record, and code comments that cite an answer ("Yotam on PR #157") stay where they are.
- **Sleep numbers** (the sleep day, the night window, naps, the stats rules) are defined, with the decisions behind them, in [../SLEEP_METRICS.md](../SLEEP_METRICS.md); they aren't repeated here.

## Index

| # | Date | Track | Decision |
|---|---|---|---|
| [0001](0001-keep-baby-logs-for-research.md) | 2026-12-15 | app | Keep a leaving family's baby log for research, with consent and without identifying details |
| [0002](0002-agents-plan-and-build.md) | 2026-12-05 | process | Agents plan and build; questions go under "Needs your OK" |
| [0003](0003-agents-merge-into-dev.md) | 2026-12-05 | process | Agents merge their own PRs into `dev` when nothing needs Yotam |
| [0004](0004-alternate-bug-and-feature.md) (superseded by 0017) | 2026-12-05 | process | The loop alternates a bug and a feature |
| [0005](0005-agents-run-in-the-cloud.md) | 2026-12-03 | process | Agents run in the cloud, nightly and on demand |
| [0006](0006-weekly-release.md) | 2026-12-06 | process | A weekly release agent; Yotam merges the release with a merge commit |
| [0007](0007-ci-minutes.md) | 2026-12-15 | process | Keep the rules that save GitHub Actions minutes |
| [0008](0008-english-and-hebrew-together.md) | 2026-12-10 | app | English and Hebrew together; English is the default |
| [0009](0009-typical-ranges-in-production.md) | 2026-12-10 | app | Show the typical ranges for age in production, as they are |
| [0010](0010-invitations-through-supabase.md) | 2026-12-08 | app | Invitation emails go through Supabase only |
| [0011](0011-backups-by-hand.md) | 2026-12-14 | process | No automatic backups; back up by hand before each release |
| [0012](0012-consultants-invite-first-parent-only.md) | 2026-12-15 | app | A consultant may invite a parent only while the family has no parent |
| [0013](0013-own-domain.md) | 2026-12-15 | app | The app gets its own domain before Google Play, paid by Yotam |
| [0014](0014-parent-end-access-is-final.md) | 2026-12-15 | app | When a parent ends a consultant's access, only a parent can give it back |
| [0015](0015-one-milestone-at-a-time.md) | 2026-12-15 | process | One milestone at a time, in order |
| [0016](0016-baby-name-in-examples.md) | 2026-12-15 | app | The name "Gili" stays in existing examples and tests for now; nothing new adds real details |
| [0017](0017-bug-feature-chore-in-turn.md) | 2026-12-15 | process | Bug, feature and chore in turn, inside the highest priority |
| [0018](0018-agent-rules-review-answers.md) | 2026-12-16 | process | Rules and analysis PRs wait for Yotam outside the 2-PR limit; an analyst agent, no chore agent; ask before building when possible |
| [0019](0019-do-first-label.md) | 2026-12-20 | process | Issues labelled `do-first` start the next cycle; Yotam sets the label from the task table |
| [0020](0020-agents-see-production-counts.md) | 2026-12-20 | app | Agents may see production's daily counts, through staging's `metrics` schema |
| [0021](0021-production-login-reach-and-secrets.md) | 2026-12-21 | app | The production metrics login reads four columns of `llm_calls` row by row; its secret is a repository secret |
| [0022](0022-people-counts-through-counting-functions.md) | 2026-12-21 | app | Production's counts of people come from counting functions that return daily counts only; the emergency label is folded; the demo is counted |
| [0023](0023-chatbot-hebrew-through-translation.md) | 2026-12-23 | chatbot | The chatbot works in English only; Hebrew goes through translation, the emergency check too |
| [0024](0024-yotam-reviews-the-chatbot-content.md) | 2026-12-26 | chatbot | Yotam reviews the chatbot's cards, FAQ entries and plans |
| [0025](0025-other-families-may-chat-before-the-privacy-work.md) | 2026-12-26 | chatbot | Other families may use the chat before the privacy work is finished |
