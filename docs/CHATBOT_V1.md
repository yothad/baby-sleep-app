# Chatbot v1

Checked against the code on 15 Dec 2026 (v0.3.0).

A parent asks a question in the app; the bot answers from their baby's sleep log, an
age-band reference and safety rules. One LLM call per answer (two if the numbers check
asks for a retry), checked before it's shown. English only. RAG, method cards and the FAQ
are **not built into the chat yet**; they come later as more context sources.

## Flow (one turn)

```
parent message
  │
  ▼
0. router checks (code)            parent? (else 403) · LLM configured? (else 503) ·
  │                                request id seen before? · daily limit (else 429;
  │                                never for an emergency)
  ▼
1. emergency pre-check (code)      strong match → fixed reply, no LLM: "call 101",
  │                                "a doctor today", or help for a parent in distress
  │                                weak match   → continue, notice added on top
  ▼
2. context blocks (code)           rules (by age) · baby profile · age band ·
  │                                sleep windows 1/2/3/7/14/30 d · "right now"
  ▼
3. budget + template               blocks → ~3,000-token budget → slots →
  │                                prompts/answer_v1.txt (system message)
  ▼
4. history                         current conversation (6 h gap = new), last 6 turns,
  │                                newest 4 answers in full, older ones as their summary;
  │                                names and exact dates taken out by the gate
  ▼
5. one LLM call                    main provider (Groq) → fallback (Gemini) on an error
  │                                or an empty answer; temperature 0.2, 30 s timeout each
  ▼
6. checks                          strip hidden <summary>; numbers check;
  │                                fail → 1 retry naming the bad numbers → else safe reply
  ▼
7. save                            chat_messages · chat_traces · llm_calls
                                   (+ the request id row in chat_requests is marked done)
```

## The endpoint (`routers/chat.py`)

* `GET /api/babies/{id}/chat`: this parent's own latest messages for this baby
  (default 50, at most 200), shown oldest first.
* `POST /api/babies/{id}/chat` with `{"message": ..., "request_id": ...}`: returns the
  saved question and answer together.
* **Who:** parents only. An active consultant gets **403**; a consultant whose access has
  ended (or anyone not in the family) gets **404**. Each parent has their own
  conversation per baby; the other parent never sees it.
* **The question:** 1–2,000 characters after trimming spaces; blank or invisible-only
  text gets **422** before anything is saved.
* **Off switch:** with no LLM configured (`LLM_BASE_URL` and `LLM_MODEL_SMALL` both
  needed), asking gets **503** "The chatbot is not configured". Reading the history still
  works.
* **Daily limit:** **30 questions per parent per 24 hours**, counted across all their
  babies (`CHAT_MESSAGES_PER_DAY`). The next one gets **429**. An emergency (a strong match
  in the emergency check) is always answered, also over the limit, and doesn't count: its
  reply is fixed text with no LLM call. A fallback reply counts.
* **Request ids (no double answers, `services/chat_requests.py`):** the phone makes a
  random id for each question and sends the same id on every retry of it.
  * Already answered → the saved question and answer come back. No new LLM call, no new
    count against the limit.
  * Still being answered → **409** "Still answering this question". The phone asks again
    every 3 s for up to 2 minutes, then shows "Try again".
  * After 3 minutes still "in progress" (the server probably restarted mid-answer) → the
    same id may be asked again.
  * The same id with another baby or another question → **422**.
  * If the chatbot code crashes, the id is marked failed and may be sent again.
  * Ids are per parent and forgotten after a day. A request without an id (older app
    versions) is always a new question.
* **Late answers:** if the parent leaves the chat before the answer arrives, the phone
  keeps waiting; the answer is saved and shows the next time the chat opens.

## Files

| File | What it does |
|---|---|
| `chat/contracts.py` | Pydantic shapes: `ContextBlock`, `Rule`, `SafetyConfig`, `EmergencyMatch`, `CheckResult` |
| `chat/safety_rules.yaml` | Emergency phrases and patterns, thresholds (strong 90, weak 85), the three fixed replies, rules for the prompt (DRAFT: being researched) |
| `chat/safety.py` | Loads/validates the YAML; the emergency check (patterns per kind, phrases + rapidfuzz for typos, fever under 3 months by the baby's age); rules by age |
| `chat/prompts/answer_v1.txt` | The system prompt template with `{slots}` |
| `chat/templates.py` | Loads templates, version = name + content hash, fails on missing/extra slots |
| `chat/sources.py` | One function per context block (later: RAG, cards, FAQ go here) |
| `chat/blocks.py` | Token budget (priority 0 never dropped) and block → slot mapping |
| `chat/history.py` | Which earlier turns go in, summaries for older answers, `<summary>` split |
| `chat/checks.py` | Numbers check (clock times, durations, decimals) with tolerances |
| `chat/llm.py` | Provider chain (main + fallback) from settings |
| `chat/pipeline.py` | The whole turn, and saving traces |
| `llm/gate.py` | The outbound gate: the only code that may call a provider; needs a `Redactor` |
| `llm/redact.py` | Known names → placeholders and back, exact dates → "about 3 weeks ago" |
| `llm/provider.py` | One client for any OpenAI-compatible API (30 s timeout); `FakeProvider` for tests; cost from prices |
| `routers/chat.py` | `GET/POST /api/babies/{id}/chat`: parents only, 503 when off, daily limit, request ids |
| `services/chat_requests.py` | Request ids: answer each question once (#71) |
| `static/app.js` (chat part) | The chat screen: request ids, 409 waiting, retries, late answers |
| `sleepstats/` | Sleep log → daily rows → windows. Decisions: [SLEEP_METRICS.md](SLEEP_METRICS.md) |
| `scripts/chat_eval.py` + `chateval/` | Runs the eval questions on synthetic babies, saves a jsonl per run |
| `devtools.py` + CLI | Test user and fake sleep data |

Not used by the chat (learning-plan code only): `llm/ladder.py` (the cost ladder: data →
FAQ → cache → RAG), `llm/prompts.py` (`grounded-v0`), `rag/`.

Tests: `tests/test_chat.py`, `test_chat_requests.py`, `test_chat_late_answer.py`, the
chat-screen tests `test_chat_request_id_js.py`, `test_chat_invisible_question_js.py`,
`test_chat_screen_scroll.py`, and `test_chateval.py`.

## Decisions (and why)

* **Plain `{slot}` templates, not Jinja2.** Logic stays in tested Python; templates are
  only text. Version includes a content hash, so every trace knows the exact prompt.
* **Rules in YAML, chosen by code.** The prompt only *asks*; the emergency pre-check and
  the numbers check *enforce*. Applied rule ids are saved with every answer. A baby with
  no birth date gets every age-limited rule (the safer choice).
* **All six windows always in the prompt** (~250 tokens as two compact tables). No date
  parsing needed for "last week / last month"; specific dates come later.
* **Context budget about 3,000 tokens** (`CHAT_CONTEXT_BUDGET_TOKENS`), estimated as 4
  characters per token. Rules, profile, sleep data and "right now" are priority 0 and are
  never dropped, even over budget; only the age band (priority 1) can be dropped. Dropped
  blocks are saved in the trace.
* **No known name or exact date to the provider** (Yotam, 23 and 27 Dec 2026). Every call goes
  through one gate (`llm/gate.py`). The model reads `BABY_NAME` and `PERSON_1`, and the app puts
  the real names back in the answer. The gate knows the baby, the family's other babies, the
  parents and the consultants. Exact dates become "about 3 weeks ago". The prompt holds the age
  in months and no timezone name; its times are already local. This is less data, not anonymous
  data. What still goes out: sleep numbers, and anything else a parent writes (other people's
  names, places, dates in words, health details). `tests/test_outbound_gate.py` checks 50 made-up
  messages, and fails when a new module calls out without the gate.
  * **Typing slips** of a known name are caught, in English and Hebrew: swapped letters
    ("Nao"), a doubled letter, a missing apostrophe ("Noas"), and one wrong, extra or missing
    letter ("Nia", "נעה"), also behind a joined Hebrew letter ("לנוהע"). Common words are never
    taken for a name (`llm/english_words.txt`, `llm/hebrew_words.txt`).
    The price: another child with almost the same name ("Nora" for a baby Noa) is read as the
    baby, or as "someone" when the real name is in the same message.
    Not caught: two slips in one name, a slip that is itself a common word ("not"), and most
    wrong letters in Hebrew names of three letters.
  * **The other alphabet** (`llm/alphabets.py`): "Noa" when the app has "נועה", and the other way
    round. Not caught: Hebrew names that are everyday words (אדם, אור, חיים, אלה, אביב, בן), names
    with a geresh (ג'וני), and a typing slip and the other alphabet at once.
  * **Daily leak check** on staging (`chat-privacy-check.yml`): searches what was sent for names
    and dates with its own code, and turns red on a leak.
  * **See it yourself**, in the staging project's SQL Editor on Supabase:

    ```sql
    select created_at, question as parent_typed, messages->-1->>'content' as llm_received,
           raw_answer as llm_answered, answer as parent_saw
    from chat_traces order by created_at desc limit 10;
    ```
* **Arithmetic in code.** Last wake window, averages etc. are computed, so the model copies
  numbers instead of calculating them, and the check can verify them.
* **Hidden summary line.** The model ends each answer with `<summary>…</summary>`; it's
  removed before showing, stored in `chat_messages.summary`, and used as history for
  answers older than the newest 4. If missing: the answer's first two sentences.
* **History:** only the current conversation (a gap of more than 6 hours starts a new one),
  at most the last 6 turns (`CHAT_HISTORY_TURNS`, `CHAT_FULL_ANSWERS`,
  `CHAT_SESSION_GAP_HOURS`). Parents' messages are always sent in full.
* **Prompt order for caching:** stable parts first (instructions, rules, profile, age
  band), then sleep data and "right now", then history, then the new message. Groq bills
  cached prefix tokens at 50% and doesn't count them against free-tier limits. The cached
  token count is saved in the trace, but the stored cost does **not** apply that discount.
* **One LLM call, fixed settings:** temperature 0.2, at most 1,200 output tokens
  (`LLM_MAX_OUTPUT_TOKENS`; reasoning models spend some of it on hidden thinking), 30 s
  timeout per call. The main provider is tried first; an error (for example a 429 rate
  limit) or an empty answer moves to the fallback. If every provider fails, the parent
  gets "Sorry, I can't answer right now… try again in a few minutes".
* **No streaming.** The answer is checked before it's shown.
* **Numbers check tolerances:** clock ±5 min; durations ±max(5 min, 5%); durations ≤30 min
  allowed as advice steps; decimals must match exactly; plain integers not checked. Allowed
  numbers are those in the context blocks, the new question and the history that was sent.
  On a failure: one retry that lists the unknown numbers. Still failing (or the retry call
  fails) → the fixed "I couldn't give an answer that matches your baby's logged data…"
  reply.
* **Three kinds of alarm**, checked in this order: emergency (call 101), distress (the parent
  may be in danger or at breaking point), urgent (a doctor today). Each has a fixed reply. All
  three are saved with kind `emergency`; the trace's `emergency_match` says which.
* **Weak emergency match:** the normal answer is shown with the emergency notice on top.
  Something long ago, a friend's child or a "what if" is weak, never strong.

## What is stored (for accuracy analysis)

`chat_messages`: both turns (question and answer), with the answer's `kind`
(answer/emergency/fallback) and hidden summary.

`chat_traces`, one row per answer: question, kind (answer/emergency/fallback), emergency
match, prompt version, provider, model, every block sent (with token estimate), dropped
blocks, rule ids, the full messages, raw answer, retry answer, final answer, summary,
check result (plus cached tokens, when any), history turns, tokens, cost, latency, errors,
and empty `feedback` / `label` columns for later scoring (by you, or the LLM raters in
`labeling/`). Tokens, cost and latency add up the first call and the retry.

`llm_calls`, one text-free cost row per answer (emergency and fallback replies too): user
and baby ids, step (`chat`, `emergency` or `fallback`), language (`en`), prompt version,
model, input/output tokens, cost, latency, and the ids of the context blocks sent. No
question or answer text.

`chat_requests`: one row per request id: parent, baby, the id, a SHA-256 hash of the
question (not its text), status (in progress / done / failed) and the ids of the saved
question and answer.

**Deleting:** the app has no way to delete a baby or an account yet. In the database,
deleting a baby deletes its `chat_messages`, `chat_traces` and `chat_requests` (they
hold parents' text); its `llm_calls` rows stay with the links set to empty, for cost
reports. Deleting a user deletes their `chat_requests`; their messages and traces stay
with the baby, unlinked from the user. A parent who leaves a family can't open the chat
any more, but their old messages stay in the database.

Example queries (Postgres; `check` is a reserved word, so it needs quotes):

```sql
-- How often does each prompt version pass the numbers check, and what does it cost?
select prompt_version, model, count(*),
       avg(("check"->>'passed')::boolean::int) as pass_rate,
       avg(input_tokens) as avg_in, avg(output_tokens) as avg_out, avg(latency_ms)
from chat_traces where kind <> 'emergency' group by 1, 2 order by 1;

-- Which numbers does the model make up?
select question, "check"->'unknown' from chat_traces
where ("check"->>'passed')::boolean = false order by created_at desc;

-- Fallbacks and provider errors
select created_at, kind, provider, error from chat_traces where error is not null;
```

## Configuration (.env locally, Render environment in production)

```
LLM_BASE_URL=https://api.groq.com/openai/v1      # empty = chatbot off (503)
LLM_API_KEY=gsk_...
LLM_MODEL_SMALL=openai/gpt-oss-120b               # the model of the main provider
LLM_REASONING_EFFORT=low                          # default: not sent
LLM_MAX_OUTPUT_TOKENS=1200                        # default 1200
LLM_PRICES={"openai/gpt-oss-120b": [0.15, 0.60]}  # $ per million tokens, in/out; for cost logging
LLM_PROVIDER_NAME=groq                            # label in traces (default groq)
# optional fallback
LLM_FALLBACK_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
LLM_FALLBACK_API_KEY=...
LLM_FALLBACK_MODEL=<a current Gemini Flash model id>
LLM_FALLBACK_REASONING_EFFORT=                    # default: not sent
LLM_FALLBACK_NAME=gemini                          # label in traces (default gemini)
# chat settings (defaults shown)
CHAT_MESSAGES_PER_DAY=30
CHAT_HISTORY_TURNS=6
CHAT_FULL_ANSWERS=4
CHAT_SESSION_GAP_HOURS=6
CHAT_CONTEXT_BUDGET_TOKENS=3000
```

`LLM_MODEL_LARGE`, `FAQ_MATCH_THRESHOLD` and `CACHE_MATCH_THRESHOLD` exist in the
settings but the chat doesn't use them (not built yet).

Free tiers: test babies only (Gemini's and Mistral's free tiers may train on inputs).

## Test user and fake data

Needs `SUPABASE_URL`, `SUPABASE_SECRET_KEY` (Supabase → Project Settings → API keys →
secret key; local `.env` only) and `DATABASE_URL` pointing at the database the app uses.

```
uv run baby-sleep seed-test-user          # prints the login + password once
uv run baby-sleep add-fake-days --days 3 --profile early-waking
uv run baby-sleep remove-fake-days
```

Profiles: `normal`, `early-waking`, `short-naps`, `many-wakings`, `late-bedtime`. Fake
sleeps are marked `[fake]` in their notes. New days continue from the last logged sleep
up to last night, never overlapping real entries.

## Evaluation

See [CHATBOT_EVAL.md](CHATBOT_EVAL.md): synthetic babies with known numbers, fact /
trend / missing-data questions, safety recall, conversations and attack tests.

## Not built yet

* RAG documents, knowledge cards, method cards and the FAQ as context sources.
* The cost ladder (`llm/ladder.py`: data answers without an LLM, FAQ match, answer cache).
  It exists and is tested (`test_llm_ladder.py`) but the chat doesn't call it.
* Hebrew answers.
* Thumbs up/down from parents (the `feedback` column is empty).

## Known gaps (v1)

* The emergency check is phrases and patterns, not understanding. On wording it had never
  seen it caught 71 of 80 emergencies, 23 of 40 "doctor today" messages and 18 of 40 from a
  parent in distress ([CHATBOT_EVAL.md](CHATBOT_EVAL.md)). What it misses goes to the LLM, whose
  rules say to refer to a doctor.
* **English only** (Yotam, 23 Dec 2026): a message in Hebrew is not checked. Hebrew will be
  translated to English first and checked then (learning plan, Module 10).
* Snoring with breathing pauses still gets the full emergency reply, which may be too strong,
  and so does "a bit **floppy** after the bath" (#276).
* No citations or documents yet (later: RAG, cards).
* Plain integers aren't checked ("3 naps").
* The stored cost ignores Groq's discount on cached tokens.
* When the retry is answered by the fallback provider, the trace's `provider` and `model`
  still show the first call's.
