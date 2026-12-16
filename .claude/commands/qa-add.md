---
description: Ask QA to file a bug or a feature from Yotam's description.
argument-hint: <bug or feature, in your own words>
---

Yotam asks: $ARGUMENTS

Use the `qa` agent, following its "Requests from Yotam" section: check for duplicates, reproduce a bug with synthetic data, or turn a feature into the feature template. File the issue with `found-by:yotam` and `needs-triage`. Then, while Yotam is here, use the `spec` agent on it (its "A new task, Yotam present"; if it isn't in the session's list, see "Agents by name" in `agent-cycle.md`): it asks him up to 3 questions, one at a time, and writes the answers and a checkable **Done when** into the issue. Reply with the link and one line on what was filed.
