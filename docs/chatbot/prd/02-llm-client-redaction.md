# Module 02: LLM client, call log and redaction

- **Phase:** 1 Foundations · **Release:** A Safe v1 ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** partly
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 2](../../LLM_LEARNING_PLAN.md)
- **Depends on:** none · **Needed by:** every later module; first of all 3, 4, 10 and 14
- **Flagged areas** (DEVELOPMENT.md §2): outside services, env vars, database (if `llm_calls` or `chat_traces` change)

## Problem
Until #457 (24 Dec, live with v0.6.0) the chat sent the baby's name, exact birth date and timezone to the LLM provider on every question (review R1). Now it sends the age in months and "the baby". Redaction means replacing names and exact dates before text leaves the app. The plan also puts redaction inside the LLM client only. Later calls to other services (embeddings in module 4, translation in module 10, LangSmith traces in module 3) would not pass through it.

## What exists today
- `src/baby_sleep/llm/provider.py`: the `LLMProvider` protocol with `complete()`, an OpenAI-compatible provider, a fallback provider and `FakeProvider`. Settings are `LLM_BASE_URL`, `LLM_API_KEY` and model names; the plan's `llm/client.py` and `LLM_PROVIDER` do not exist (review R14).
- `llm_calls` table (`LLMCall` in `models.py`), written in `chat/pipeline.py`. It holds model, tokens, cost, latency and user id, with no question text and no column for cached tokens, which the plan lists.
- `chat_traces` stores the full question and the exact messages sent to the LLM.
- Slices 1-3 are built: `llm/gate.py` is the only code that calls a provider, and `llm/redact.py` swaps known names for placeholders (and back in the answer) and exact dates for "about 3 weeks ago". `evaluation/chat/redaction.jsonl` holds the 50 messages, `tests/test_outbound_gate.py` checks them and names any module that skips the gate, and `chat_traces` stores the messages as sent.
- Not built: `complete_json` with validation and retries, and the `Intake` test (slice 4).

## User stories
- As a parent, I want my baby's name and birth date to stay inside the app, so that no outside company holds them.
- As the builder, I want one gate for every outside call, so that a new service cannot skip redaction by accident.

## What the parent sees
No new screen. If the name is swapped for a placeholder before the call and put back after the reply, the parent still sees "Noa slept 11 hours" (a synthetic baby). If not, replies say "your baby". Privacy text for parents (module 14) may say "reduced data", never "anonymous data", because free text can still hold health details (review R1).

## Acceptance criteria
- **Given** 50 synthetic messages that hold English and Hebrew names and dates, including Hebrew names with an attached prefix letter, **when** each is sent through the chat with a fake provider, **then** no name and no exact date appears in any outgoing payload, and the profile block holds age in months only (review R1, pass bar).
- **Given** the code base, **when** a module makes an outside call (LLM, embeddings, translation, tracing) without the outbound gate, **then** a test fails and names the module (review R1).
- **Given** a fake provider that returns invalid JSON once and valid JSON next, **when** `complete_json` is called for `Intake`, **then** the second call includes the validation errors and a valid `Intake` is returned. After 2 failed retries it returns the fallback, and no exception reaches the parent.
- **Given** 50 synthetic parent messages and the free-tier model, **when** the `Intake` eval runs by hand, **then** at least 95% end in a valid `Intake` within 2 retries (review, pass bar).
- **Given** any LLM call, **when** it ends, **then** one `llm_calls` row holds model, token counts, cost and latency, and no message text.
- **Given** a chat answer, **when** redaction is on and its `chat_traces` row is read, **then** the stored messages are the redacted ones that were sent (review R1), and the facts suite scores no lower than the 2 Dec baseline (100%).

## Safety and privacy
- **Leaves the app today:** to the main and fallback LLM providers (labelled `groq` and `gemini` in `config.py`): the question, the baby's name, birth date, timezone and sleep numbers. Their terms on training and retention could not be checked from the repo.
- **Leaves the app after this module:** the question with known names and exact dates replaced, age in months, sleep numbers, and no timezone name if Yotam agrees (times in the prompt are already local). Health details in free text can still leave (review R1).
- **Stored:** `llm_calls` has no text and outlives a deleted user or baby with the ids cleared. `chat_traces` has text and is deleted with the baby. Deleting only a user keeps the text (review R12); module 14 owns that rule.

## Not in this module
- Consent, `DATA_FLOW.md` and a provider that does not train on inputs: module 14 (privacy minimum).
- The embedding and translation calls: modules 4 and 10, which must use this gate.

## Slices
1. Outbound gate with redaction of the profile block and of known names and dates, wired into chatbot v1 (review R1). Build this first.
2. The 50-message redaction set and the test that fails when a call skips the gate.
3. `chat_traces` stores the messages as sent.
4. `complete_json` with validation and up to 2 retries, plus the `Intake` tests.
5. Bring `llm_calls` in line with the plan (cached tokens), or correct the plan. Flagged: database.
6. Optional (review, "Trim the library work"): a second client with LangChain's `ChatOpenAI`, compared on the same tests. It must call the gate and write `llm_calls`.

## Open questions
- **D2, decided 26 Dec 2026:** other families may use the chat before the gate, consent and such a provider exist (decision 0025).
- **D8:** what happens to `llm/ladder.py` (built, not wired in), and are the libraries required? Recommended: mark the ladder as replaced; libraries are for learning only.
- **Decided 27 Dec 2026:** the parent sees the baby's name in answers, through a placeholder that the app swaps back.
- **Decided 27 Dec 2026:** the gate removes the names the app knows and exact dates. Other people's names still go out; `DATA_FLOW.md` must say so (module 14).

## How we'll know it worked
- A scan of new `chat_traces` rows on staging finds no synthetic baby's name or birth date.
- The facts suite stays at its baseline after the change.

## Change log
- 23 Dec 2026: draft
- 26 Dec 2026: "what exists today" updated to the merged work (#453, #457)
- 27 Dec 2026: slices 1-3 built, two questions decided; typing slips of names and a daily leak check on staging added at Yotam's request
