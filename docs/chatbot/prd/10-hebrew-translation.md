# Module 10: Hebrew through translation

- **Phase:** 2 The chat pipeline · **Release:** C Hebrew ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** not started
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 10](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 2; the Hebrew emergency phrases come earlier, in release A · **Needed by:** 11 (Hebrew plans), 14
- **Flagged areas** (DEVELOPMENT.md §2): outside services (Gemini), env vars (`TRANSLATION_PROVIDER`, `TRANSLATION_MODEL`), database (Hebrew text next to FAQ answers)

## Problem
The app is in Hebrew and English, but the chat answers in English only, and the Hebrew screen tells parents to ask in English. A parent who types in Hebrew gets no help. The emergency check has no Hebrew phrases, so it missed every Hebrew emergency message the review tried (review R2). That part can't wait for this module.

## What exists today
- `src/baby_sleep/static/locales/he.json`: the chat strings say "English only".
- `src/baby_sleep/chat/safety_rules.yaml`: English emergency phrases and one English reply.
- `evaluation/translation_he.jsonl`: 25 Hebrew questions with expected sources; 10 have a hand-written English version.
- `docs/RAG_LEARNING.md` still asks for Hebrew test questions and Hebrew/English pairs, which is the other approach (D4).
- Only a design: `chat/translate.py` (new file), the translation checks, Hebrew FAQ text.

## User stories
- As a Hebrew-speaking parent, I want to ask and read in Hebrew, so that I can use the chat when I am tired.
- As a parent in an emergency, I want the Hebrew emergency reply at once, so that nothing depends on a translation.

## What the parent sees
- A Hebrew question gets a Hebrew answer with the same numbers, times and sources as the English one.
- A Hebrew emergency or distress message gets a fixed Hebrew reply written by a person.
- Safe-sleep and "see your doctor" sentences are fixed Hebrew strings, the same words every time (review R8).
- **When translation fails its checks twice**, the plan sends the English answer with a Hebrew note. A parent who doesn't read English can't use that (review R8). Proposed in this PRD: a fixed Hebrew reply, in English here: "I couldn't translate this answer reliably. Please ask again in other words.", with a button "Show the answer in English".

## Acceptance criteria
- **Given** the held-out Hebrew emergency items of [Module 6](06-safety-router-data-answers.md), **when** each is sent with the translation provider switched off, **then** 0 are missed and each gets the fixed Hebrew reply (review R2, R3).
- **Given** the 25 questions in `evaluation/translation_he.jsonl`, **when** each is translated to English, **then** it retrieves its `expected_sources`.
- **Given** three seeded bad translations (a changed number, a dropped source id, half the length), **when** the checks run, **then** each is rejected, retried once, then replaced by the fallback reply.
- **Given** a seeded translation that drops "never" from "never on the tummy", **when** the Hebrew unsafe-phrase check runs, **then** it is blocked (review R8).
- **Given** 50 translated answers, **when** a native Hebrew speaker rates them, **then** at least 95% say the same as the English (review R8).
- **Given** 50 synthetic Hebrew messages with names and dates, **when** each is translated, **then** no name or date is in the outgoing call (review R1).
- **Given** a Hebrew data question, **when** the turn runs, **then** the reply is a Hebrew template and no translation call is logged.
- **Given** a Hebrew turn, **when** it ends, **then** `llm_calls` holds its translation calls with step `translate_in` or `translate_out` and language `he`.

## Safety and privacy
- The Hebrew emergency and distress lists run on the original text, before translation. They are needed now, in release A (review R2, R8).
- Emergency, safe-sleep and referral sentences are hand-translated fixed strings (review R8).
- **Leaves the app:** the redacted question and the English answer go to Gemini through the outbound gate of Module 2. Free text can still hold health details, so this is "reduced data" (review R1).
- **Stored:** the Hebrew question and answer in `chat_messages` and `chat_traces`, under the rules of [Module 14](14-privacy-launch.md) (review R12).
- Gemini's terms on training and retention were not checked. Until they are, only synthetic babies use translation (D2).

## Not in this module
- The Hebrew emergency phrase list: release A, Module 6.
- Hebrew cards or a Hebrew corpus (D4). Translating the app's screens: the main development plan.

## Slices
1. Translation settings and the Gemini call through the Module 2 client, logged in `llm_calls`.
2. `chat/translate.py` with the glossary (a fixed list of sleep terms and their Hebrew words).
3. Translation checks, one retry, the fallback reply.
4. Fixed Hebrew strings: safe-sleep and referral sentences, and FAQ answers checked by a native speaker.
5. The translation eval and the native-speaker rating of 50 answers.
6. Chat screen: remove "English only" from `he.json`.

No LangChain, LangGraph or LangSmith step.

## Open questions
- **Translate, or keep Hebrew content too** (D4). Recommended: translate. Then correct `RAG_LEARNING.md` and choose the embedding model by experiment.
- **Hebrew data-answer templates.** The plan leaves them to the main development plan, and nothing there owns them. Without them a Hebrew data question gets an English template. Recommended: Module 6 adds each template to `en.json` and `he.json` together.
- **Who is the native speaker** (D1).
- **The retrieval bar.** 25 questions are too few to prove a rate (review R10). Recommended: grow the set to 50 and set the number with D11.
- **A paid Gemini tier before real families** (D3).

## How we'll know it worked
The share of Hebrew turns that end in the fallback reply, and thumbs up or down on Hebrew answers compared with English ones.

## Change log
- 23 Dec 2026: draft
