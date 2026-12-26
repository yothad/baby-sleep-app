# Chatbot plan: overview

This folder documents the plan for the app's chatbot (Track B). It is the short version: what is being built, in what order, and where each part stands. The lessons and the step-by-step build lists stay in [LLM_LEARNING_PLAN.md](../LLM_LEARNING_PLAN.md).

- **Status:** draft for Yotam, written 23 Dec 2026. Nothing here is approved yet.
- **Who builds it:** Yotam and Claude together. The agents of Track A don't build from these PRDs.

| Document | What it is |
| --- | --- |
| This page | The general plan: goal, architecture, phases, status, order |
| [REVIEW.md](REVIEW.md) | What three review agents found in the plan, with proposed changes and 12 decisions for Yotam |
| [prd/](prd/) | One PRD per module: what it delivers, what the parent sees, and what "done" means |
| [LLM_LEARNING_PLAN.md](../LLM_LEARNING_PLAN.md) | The lessons and build lists (the source for all of the above) |
| [PLAN_FLOW.md](../PLAN_FLOW.md) | The eight steps from intake to weekly follow-up (arrives with [PR 453](https://github.com/yothad/baby-sleep-app/pull/453)) |
| [CHATBOT_V1.md](../CHATBOT_V1.md), [CHATBOT_EVAL.md](../CHATBOT_EVAL.md) | How the live chatbot works and how it is measured |

## What the chatbot is for

A parent asks about their baby's sleep and gets an answer that uses their own baby's logged sleep, the baby's age, and trusted knowledge. Later the same pipeline writes a sleep plan after a short intake conversation, and a consultant reviews the first plans.

Three ideas shape every part:

1. **Code decides, the knowledge informs, the LLM only writes.** Safety checks, age limits, the method shortlist and the checks on every answer are ordinary code. The LLM (large language model) turns the gathered facts into readable sentences.
2. **Three layers of knowledge.** Rules (safety rules, age bands, method cards) are always read in full by code and never searched. Knowledge cards are short hand-written pages on one sleep problem each. Documents are open research papers and public health pages, searched by meaning.
3. **Measure before trusting.** Every part gets a test set and a pass bar before a parent sees its output.

## Architecture

### Today: chatbot v1

![Chatbot v1: a question passes router checks and an emergency pre-check, code builds context blocks from the sleep log, age bands and safety rules, one LLM call writes the answer, and a numbers check allows one retry before a safe reply.](architecture-today.svg)

Every answer is one LLM call written from the baby's own numbers, an age band and the safety rules. Code checks the numbers before the parent sees the answer. There are no documents, cards or FAQ in it yet, and it answers in English only.

### Planned: the full pipeline

![Planned pipeline: translation in, a safety check, a router that answers data questions without an LLM, a gather step that collects the baby's numbers, rules, FAQ, knowledge cards and searched documents, one writer call, checks with one retry, and translation out. Documents are prepared offline.](architecture-planned.svg)

How to read it: green fill means built, a green outline means partly built, a dashed outline means planned. Grey boxes on the right are replies that skip the LLM. An amber edge marks a step of the planned LangGraph graph, and an amber tag marks where a LangChain version is planned.

The shape stays the same as today. What changes:

- **The gather step collects more:** a reviewed FAQ, knowledge cards, and passages from documents, next to the baby's numbers and the rules.
- **Two replies need no LLM:** the emergency reply (built) and answers to plain data questions such as "how long did she sleep?" (planned).
- **Stronger checks:** each quote must appear in its source, each number in the data, and a second small call checks that each claim is supported.
- **Hebrew by translation:** a Hebrew question is translated to English, answered, and translated back.
- **Documents are prepared offline:** harvested, cleaned, cut into chunks, turned into embeddings (lists of numbers that stand for a text's meaning), and stored in Postgres.

### Where the three libraries fit

| Library | What it does | Where the plan uses it |
| --- | --- | --- |
| LangChain | Ready-made building blocks: one interface to chat models, text splitters, retrievers, tools | A second version of the LLM client (Module 2) and of chunking and retrieval (Module 5); tools for the planner (Module 11) |
| LangGraph | Writes a pipeline as a graph of steps with saved state and pauses for a person | The chat turn (Module 8), intake and planner (Module 11), the consultant's approval (Module 12) |
| LangSmith | A hosted service that records every step of a run and compares experiments | Eval runs with synthetic babies (Modules 3 and 12); the production decision is in Module 14 |

Each idea is built by hand first, then with the library, and the library version replaces the plain Python version only if it scores no worse on the same eval run. The review proposes making most of these steps optional: see [REVIEW.md](REVIEW.md), "Trim the library work".

## The 14 modules

"Built so far" is the plan's status on 23 Dec 2026, corrected by the review.

| # | Module (PRD) | What it delivers | Built so far |
| --- | --- | --- | --- |
| **Phase 1: Foundations** | | | |
| 1 | [RAG assets](prd/01-rag-assets.md) | The contracts, rules, method cards, first knowledge cards and the plan flow, understood | Built, in [PR 453](https://github.com/yothad/baby-sleep-app/pull/453); cards not reviewed by a consultant |
| 2 | [LLM client, call log, redaction](prd/02-llm-client-redaction.md) | One way to call any LLM, a cost log, and no name or birth date sent out | Partly: provider and cost log live; no redaction |
| 3 | [Evaluation harness](prd/03-evaluation-harness.md) | A place where every module drops its test set and gets a score | Partly: 7 suites, run by hand; no floors in CI |
| 4 | [Embeddings and vector store](prd/04-embeddings-vector-store.md) | Text turned into numbers, stored in Postgres, searched by meaning | Baseline only: in-memory store |
| 5 | [Corpus and retrieval](prd/05-corpus-retrieval.md) | A loaded corpus and a measured `retrieve()` | Harvester built; corpus being downloaded |
| **Phase 2: The chat pipeline** | | | |
| 6 | [Safety, router, data answers](prd/06-safety-router-data-answers.md) | Every message checked first; data questions answered with no LLM | Partly: emergency check live, with 60% recall |
| 7 | [FAQ](prd/07-faq.md) | About 100 reviewed answers to common questions | Not started |
| 8 | [Context, one writer, checks](prd/08-context-writer-checks.md) | One LLM call that writes from everything gathered, checked before sending | Partly: v1 does this from sleep data only |
| 9 | [Semantic cache](prd/09-semantic-cache.md) (optional) | Reuse of verified answers to general questions | Not started |
| 10 | [Hebrew through translation](prd/10-hebrew-translation.md) | Hebrew questions in, Hebrew answers out | Not started |
| **Phase 3: Plans** | | | |
| 11 | [Planner](prd/11-planner.md) | An intake conversation and a sleep plan that passes every rule | Contracts and rules built; no conversation or plan writing |
| 12 | [Judge and consultant review](prd/12-judge-consultant-review.md) | Automatic grading that agrees with experts; a consultant approves the first plans | Partly: labelling tools |
| **Phase 4: Launch** | | | |
| 13 | [Cost controls](prd/13-cost-controls.md) | Cost per active user, quotas, a nightly job | Partly: 30 questions a day, cost per answer |
| 14 | [Privacy and launch](prd/14-privacy-launch.md) | A list of every outside call, consent, and the launch checklist | Not started |

## Order of work

The learning plan builds the modules in number order. The review found that this puts parent value and some safety work late, and proposes four releases that cut across the modules. This is decision D12 in the review; until Yotam decides, the number order stands.

| Release | What the parent gets | Draws on |
| --- | --- | --- |
| A. Safe v1 | The same chat, with emergencies and distress caught, no name or birth date sent out, consent, and thumbs up/down | Modules 2, 3, and parts of 6 and 14 |
| B. Cards and FAQ | Answers that use knowledge cards and reviewed FAQ entries, with their sources shown | Modules 1, 7, and parts of 8 |
| C. Hebrew | Questions and answers in Hebrew | Module 10 |
| D. Documents | Answers that can also quote research and public health pages | Modules 4, 5, and the rest of 8 |
| Plans | An intake conversation and a reviewed sleep plan | Modules 11, 12 |
| Launch | Open to families beyond the first testers | Module 13 and the rest of 14 |

## What must be true before a real parent sees each part

These gates come from the review and are proposals.

- **Release A** (the review wanted this before more families use the chat; Yotam allowed them earlier, [decision 0025](../decisions/0025-other-families-may-chat-before-the-privacy-work.md)): the emergency check runs before the daily limit; no name or birth date in any outside call; the emergency bar of Module 6 is met on a newly written English set; Hebrew is not offered until Module 10; consent recorded; a provider that does not train on inputs.
- **Before answers use cards, FAQ or documents (releases B and D):** every sent answer passes the quote, number and citation checks or falls back to a safe reply; unreviewed content is not served or is labelled; attacks hidden in documents are not obeyed.
- **Before plans:** every red-flag test case ends in a referral; each rule check has a failing-case test; a consultant approves each of the first plans.
- **Before launch:** every outside call is listed in `DATA_FLOW.md`; quotas and a daily spending cap are tested; age bands and method cards are reviewed by a consultant.

## Open decisions

The review lists 12 decisions (D1 to D12) with a recommended option for each: [REVIEW.md, "Decisions for Yotam"](REVIEW.md#decisions-for-yotam). Decided: D1 (Yotam reviews, [0024](../decisions/0024-yotam-reviews-the-chatbot-content.md)), D2 (yes, [0025](../decisions/0025-other-families-may-chat-before-the-privacy-work.md)) and D4 ([0023](../decisions/0023-chatbot-hebrew-through-translation.md)). The open ones that block the most work:

- **D3:** whether a paid LLM tier, a lawyer and a consultant are allowed as recorded exceptions to the "no paid services" rule.
- **D12:** whether to adopt the releases A to D as the build order.

## How these documents are kept

- A PRD is a draft until Yotam approves it; its status line says which.
- When a decision is made, it gets a record in [docs/decisions/](../decisions/) with `Track: chatbot`, and the PRD's change log gets a line.
- The diagrams are generated images. Their status labels are a snapshot of 23 Dec 2026.
