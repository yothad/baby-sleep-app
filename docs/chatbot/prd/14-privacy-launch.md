# Module 14: Privacy and launch readiness

- **Phase:** 4 Launch · **Release:** A Safe v1 (the privacy minimum) and Launch (the final review) ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** not started
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 14](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 2 for part 1; all other modules for part 2 · **Needed by:** every release that real families use
- **Flagged areas** (DEVELOPMENT.md §2): database (consent, retention), deleting data, env vars, outside services, who can see what

## Problem
The plan puts privacy last, but chatbot v1 is already live. It sends the baby's name and birth date to the LLM provider and stores the full question and prompt (review R1). There is no consent step and no list of where data goes. The review proposes to split this module in two: a **privacy minimum** before any other family chats, and the **final launch review** at the end. This split is a proposal (D12).

## What exists today
- `src/baby_sleep/chat/sources.py` builds a profile line with the baby's name, birth date and timezone, and it is part of the prompt.
- `chat_traces` stores the question, the messages sent and the raw answer. Deleting a baby deletes its chat messages and traces. Deleting a user leaves them, unlinked (`docs/CHATBOT_V1.md`).
- PRD `0001-39-account-deletion.md` (in `docs/prd/`) covers chat messages and traces. Its columns are not in `models.py` yet.
- Not in the repo: `docs/DATA_FLOW.md` (new file), any consent field or check, any retention delete, a privacy policy screen. The roadmap lists the policy (#40) and deletion (#39) as open in Milestone 1.
- All 11 method cards and 6 age bands are marked `needs_review: true`.

## User stories
- As a parent, I want to be told once, in plain words, what is sent and to whom, and to agree before my first question.
- As a parent, I want my chat text deleted when I leave.
- As the builder, I want the launch checklist to be tests, so that "ready" is not an opinion.

## What the parent sees
Proposed wording, to be checked by a lawyer.
- Before the first question, one screen: "The sleep assistant sends your question and your baby's sleep numbers (age in months, sleep times) to an AI service to write an answer. It does not send your baby's name or birth date. What you type may include health details. [Read more] [I agree] [Not now]".
- After "Not now": the chat input stays closed, with "You can turn the assistant on in settings." A line stays visible: "In an emergency, call your local emergency number."

## Acceptance criteria
**Part 1, privacy minimum (release A)**
- **Given** 50 synthetic messages with Hebrew and English names and dates, **when** they pass through the chat, **then** a scan of `chat_traces` and of every outgoing call finds no name and no date (review R1, pass bar 14).
- **Given** a parent without recorded consent, **when** they post to the chat, **then** the API returns 403, makes no outside call and saves no message (review, pass bar 14).
- **Given** an eval run, **when** it ends, **then** every outside host that was called is listed in `docs/DATA_FLOW.md`; a test compares the two lists (review R1).
- **Given** chat messages, traces and summaries older than the retention period, **when** the delete job runs, **then** they are gone (plan; `chat_traces` added by review R12). The number of days is D11.
- **Given** a deleted account, **when** deletion ends, **then** none of that user's chat text remains, and the same holds for each later store: intake state, plans, cache, review queue (review R12).
- **Given** the production provider, **when** release A is tagged, **then** a decision record in `docs/decisions/` names the provider, the tier and the terms page read, and `DATA_FLOW.md` links to it (D3).

**Part 2, final launch review**
- **Given** the launch checklist, **when** one command runs it, **then** each item passes or fails by a test or an eval floor with a number taken from that module's PRD (review R11).
- **Given** method cards, age bands, knowledge cards and FAQ entries, **when** the checklist runs, **then** each is reviewed or is served with the label "not professionally reviewed" (plan: cards and bands; review R7 adds knowledge cards and FAQ).
- **Given** LangSmith, **when** the launch review is done, **then** a decision record says whether it runs in production, and `DATA_FLOW.md` matches.

## Safety and privacy
- Call the result "reduced data", not "anonymous": free text can still hold health details (review R1).
- Leaves the app, to be confirmed line by line in `DATA_FLOW.md`: the question, a short summary and sleep numbers to the LLM provider; the question text to the embedding provider (from [Module 4](04-embeddings-vector-store.md)); question and answer to the translation provider (from [Module 10](10-hebrew-translation.md)); traces to LangSmith for synthetic babies only.
- Stored: the consent date on the user; chat messages and traces until the retention period ends. Reader: Yotam, on production.

## Not in this module
- The outbound gate and redaction: [Module 2](02-llm-client-redaction.md). This module checks them.
- Running the nightly deletes and pricing the paid tier: [Module 13](13-cost-controls.md).

## Slices
1. `docs/DATA_FLOW.md` and the host-list test. (Release A)
2. Consent: the screen, the date on the user, the 403. (Release A)
3. Retention and deletion for chat messages, traces and summaries. (Release A)
4. Provider decision record and the config change. (Release A)
5. The launch checklist as one command. (Launch)
6. Lawyer review of policy, consent text and corpus licences; consultant review recorded. (Launch)
7. Required: the LangSmith production decision record. Optional: turning tracing on in production.

## Open questions
- D2, decided 26 Dec 2026: other families may chat before part 1 is done (decision 0025).
- Are a paid LLM tier, a lawyer and a consultant allowed? Recommended: yes, each as a recorded exception (D3).
- Retention days (D11). D1 is decided: Yotam reviews cards and FAQ entries (decision 0024).
- Should an emergency message from a parent without consent still get the emergency reply? It needs no outside call. Recommended: yes.

Needs checking outside the repo (from the review; nothing here is asserted):
- Whether real families can chat on production today.
- Groq, Gemini, Cloudflare and LangSmith terms: training on inputs, retention, region, data-processing agreement.
- Israel's Privacy Protection Law (Amendment 13) and GDPR: consent for a child's health data, transfers abroad, whether a formal assessment is needed.
- Whether "no derivatives" and "share alike" licences allow chunk headers, restating and translation; how CC BY credit is shown.

## How we'll know it worked
Part 1: the scan finds 0 names and 0 dates, and the count of chat users without consent is 0. Part 2: the checklist command prints all items passed.

## Change log
- 23 Dec 2026: draft
