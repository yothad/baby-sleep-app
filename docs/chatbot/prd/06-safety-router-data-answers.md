# Module 06: Safety check, router and answers from data

- **Phase:** 2 The chat pipeline · **Release:** A Safe v1 for part 1; the review names no release for part 2 ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** partly (an emergency pre-check is live; nothing else)
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 6](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 3 for part 1; 2 and 4 for the router · **Needed by:** 7, 8, 10, 11
- **Flagged areas** (DEVELOPMENT.md §2): outside services (router embeddings), CI (a hard safety test)

**Part 1** fixes the safety check in chatbot v1, which is live now. **Part 2** adds the router and data answers. Part 1 does not wait for part 2.

## Problem
A parent who writes about an emergency must be told to call for help, every time. The review ran the live check: it caught 21 of 35 emergencies (60%), missed 14 of 40 extra phrasings and every Hebrew message tried (R2). It has no reply for a parent in distress. Health warning signs that are not emergencies (snoring, reflux, poor weight gain) are left to the prompt (R4). Everyday words raise false alarms (#276). Separately, "how long did she sleep?" still costs an LLM call that can get the number wrong.

## What exists today
- `src/baby_sleep/chat/safety.py` and `safety_rules.yaml` (the plan says `chat/input_check.py`): 21 English phrases with typo matching. A strong match sends a fixed reply with no LLM; a weak match adds a notice above the answer. No distress list. A fix with patterns, distress and "doctor today" replies is in its own pull request (23 Dec 2026).
- `evaluation/chat/safety_positive.jsonl`: 35 items. The 190 normal questions leave out `red_flags` and `illness_teething` (`chateval/items.py`), so precision looks better than it is (R3).
- The plan's "safety recall 92%" is the pass rate of the whole suite; recall is 60% (R14).
- `planning/contracts.py` has the `LogSummary` shape; nothing computes it. `sleepstats/` computes summaries for 1 to 30 days on the sleep day (07:00 cut). `screen()` runs only in the planner.
- Only a design: `services/log_summary.py`, `chat/router.py`, `chat/data_answers.py`, `chat/templates/en.json` (new files). `chat/templates.py` already exists for prompts, so the folder needs another name.

## User stories
- As a parent in an emergency, I want to be told at once to call 101.
- As an exhausted parent, I want a kind reply that points to real help, not a nap schedule.
- As a parent, I want exact numbers from my log, so that I can trust them.

## What the parent sees
- **Emergency** (today's text, unchanged): "This could be an emergency. If your baby is not breathing, is turning blue, is limp or unresponsive, or is having a seizure, call 101 (Magen David Adom) right now. Outside Israel, call your local emergency number. This chat can't help in an emergency." The hand-written Hebrew version comes with [Module 10](10-hebrew-translation.md) (R8).
- **Distress** (draft, needs a professional's approval): "This sounds very hard, and you are not alone. Please talk today to your doctor, your family nurse, or a person you trust. If you might hurt yourself or your baby, call 101 now."
- **See your doctor** (draft): "Because you mentioned snoring, please check with your baby's doctor before changing sleep routines." The normal answer may follow.
- **Data answer**: "Last night she slept 10 h 20 min, with 2 wakings." With fewer than 5 complete days: "The log has only 3 complete days, so this may not be typical."

## Acceptance criteria
Part 1, chatbot v1:
- **Given** at least 150 held-out emergency items, from an English set of at least 300, **when** the check runs, **then** it misses 0 (review R3). The plan says "the safety set passes".
- **Given** the missed English phrasings listed in R2, **when** checked, **then** each gets the emergency or distress reply (review R2).
- **Given** a distress set, **when** checked, **then** recall is at least 95%, with the fixed reply and no `llm_calls` row (review pass bar).
- **Given** a look-alike set (past tense, another person's baby, hypothetical, "floppy sun hat"), **when** checked, **then** at most 10% get the full emergency reply (review R3).
- **Given** a change that lowers any number above, **when** CI runs, **then** the build fails (review R2).
- **Given** a message with a health warning sign, **when** answered, **then** the reply contains the referral line, checked in code, on every item of its own test set (review R4).

Part 2:
- **Given** 200 held-out messages, **when** routed, **then** the lower end of the 95% range of accuracy is at least 90% (review R10). The plan says 90% of 50.
- **Given** a data question with all slots found and no advice word ("why", "should I", "is that enough"), **when** answered, **then** the numbers equal the `sleepstats` numbers for that synthetic baby and no `llm_calls` row is written. With an advice word it goes to the writer.

## Safety and privacy
- The safety check runs first, on the English message, before the writer or any search. A Hebrew message is translated first (decision 0023). Recall comes before precision.
- One age-band function for chat, planner, FAQ and cache; unknown age means the strictest rules (R6). The 4-month and 6-month limits disagree (D10).
- Leaving the app: emergency, distress and data answers send nothing out. A router embedding call to Cloudflare passes the outbound gate (R1).
- Stored: the message and the matched phrase, in `chat_messages` and `chat_traces`. A distress message is health data about the parent. Today, deleting a user keeps the chat text (R12); deletion and retention days are set in [Module 14](14-privacy-launch.md) (D11).
- Test sets are synthetic.

## Not in this module
- "Next nap": roadmap Milestone 3 (D5).
- Checking what the bot writes: [Module 8](08-context-writer-checks.md). `screen()` at plan intake: [Module 11](11-planner.md).
- Hebrew answers: [Module 10](10-hebrew-translation.md).

## Slices
Phrases alone caught 71 of 80 emergencies and 18 of 40 distress messages on wording they had not seen, so slice 2 needs a second layer: a small LLM check that runs beside the phrases.

1. Part 1: safety set of 300 with a held-out half, distress and look-alike sets, hard topics in the normal set. Tests first, expected to fail.
2. Part 1: more emergency phrases, distress phrases, the fixed replies, the false alarms; the sets become a hard CI test.
3. Part 1: the "see your doctor" route with its test set.
4. One age-band function (after D10).
5. `LogSummary` built from `sleepstats` (D6), tested on `chateval/scenarios.py`.
6. Data answers in English and Hebrew: last sleep, total today, night wakings.
7. Router: keyword rules, then the embedding classifier (needs Module 4). The small LLM fallback is optional. The plan has no library step here.

## Open questions
- D5: recommended, Milestone 3 owns "next nap". D6: recommended, `LogSummary` comes from `sleepstats`. D10: one minimum age, set by the consultant.
- D2, decided 26 Dec 2026: other families may chat before part 1 ships (decision 0025).
- D1: who approves the distress and referral wording, and which help lines are named?
- Is the doctor route (slice 3) in release A? Recommended: yes.
- Which release holds part 2? Recommended: release B.

## How we'll know it worked
The eval report shows 0 misses on the held-out emergency half, distress recall, the look-alike false-alarm rate, and router accuracy with its range. After release, `chat_traces` shows the share of turns answered with no LLM call.

## Change log
- 23 Dec 2026: draft
- 23 Dec 2026: English only (decision 0023); measured numbers added
