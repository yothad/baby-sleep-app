# Decision records

One file per decision that should still be understood six months from now: a product choice, a design choice, or a rule for how the project is run. Numbered in order: `0001-evaluation-set-scope.md`, `0002-…`. A decision is never edited to say something else: a new record replaces it, and the old one's status says "replaced by NNNN".

- **Template:** [_TEMPLATE.md](_TEMPLATE.md). Chatbot experiments may add the measurement table from [../RAG_LEARNING.md](../RAG_LEARNING.md#decision-record-template).
- **Track** says whose it is: `chatbot` records belong to Yotam's Track B and agents never change them; `app` and `process` records are written by Claude or the agents **when Yotam answers a question that sets a lasting rule** (a `needs-decision` question, a "Needs your OK" answer, or a priorities session), in the same PR that applies the answer.
- Rules in `CLAUDE.md`, `docs/DEVELOPMENT.md` and the agent files state the rule in one line and link the record, instead of retelling the story.
- One-off answers ("use option B in #46") don't need a record.

## Index
<!-- newest last: NNNN · date · track · decision -->
0001 · 2026-12-15 · app · [Keep a leaving family's baby log for research, with consent and without identifying details](0001-keep-baby-logs-for-research.md)
