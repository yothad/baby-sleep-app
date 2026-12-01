# Chatbot v1

A parent asks a question in the app; the bot answers from their baby's sleep log, an
age-band reference and safety rules. One LLM call per answer, checked before it's shown.
English only. RAG, method cards and the FAQ come later as more context sources.

## Flow (one turn)

```
parent message
  │
  ▼
1. emergency pre-check (code)      strong match → fixed "call 101" reply, no LLM
  │                                weak match   → continue, notice added on top
  ▼
2. context blocks (code)           rules (by age) · baby profile · age band ·
  │                                sleep windows 1/2/3/7/14/30 d · "right now"
  ▼
3. budget + template               blocks → slots → prompts/answer_v1.txt (system message)
  ▼
4. history                         current conversation (6 h gap = new), last 6 turns,
  │                                newest 4 answers in full, older ones as their summary
  ▼
5. one LLM call                    Groq (gpt-oss-120b, reasoning low) → Gemini on error
  ▼
6. checks                          strip hidden <summary>; numbers check;
  │                                fail → 1 retry naming the bad numbers → else safe reply
  ▼
7. save                            chat_messages · chat_traces · llm_calls
```

## Files

| File | What it does |
|---|---|
| `chat/contracts.py` | Pydantic shapes: `ContextBlock`, `Rule`, `SafetyConfig`, `EmergencyMatch`, `CheckResult` |
| `chat/safety_rules.yaml` | Emergency phrases, thresholds, fixed replies, rules for the prompt (DRAFT: being researched) |
| `chat/safety.py` | Loads/validates the YAML; phrase + rapidfuzz emergency check; rules by age |
| `chat/prompts/answer_v1.txt` | The system prompt template with `{slots}` |
| `chat/templates.py` | Loads templates, version = name + content hash, fails on missing/extra slots |
| `chat/sources.py` | One function per context block (v2: RAG, cards, FAQ go here) |
| `chat/blocks.py` | Token budget (priority 0 never dropped) and block → slot mapping |
| `chat/history.py` | Which earlier turns go in, summaries for older answers, `<summary>` split |
| `chat/checks.py` | Numbers check (clock times, durations, decimals) with tolerances |
| `chat/llm.py` | Provider chain (main + fallback) from settings |
| `chat/pipeline.py` | The whole turn, and saving traces |
| `routers/chat.py` | `GET/POST /api/babies/{id}/chat` (parents; own conversation; daily limit) |
| `sleepstats/` | Sleep log → daily rows → windows. Decisions: [SLEEP_METRICS.md](SLEEP_METRICS.md) |
| `scripts/chat_eval.py` | Runs the eval questions on synthetic babies, saves a jsonl per run |
| `devtools.py` + CLI | Test user and fake sleep data |

## Decisions (and why)

* **Plain `{slot}` templates, not Jinja2.** Logic stays in tested Python; templates are
  only text. Version includes a content hash, so every trace knows the exact prompt.
* **Rules in YAML, chosen by code.** The prompt only *asks*; the emergency pre-check and
  the numbers check *enforce*. Applied rule ids are saved with every answer.
* **All six windows always in the prompt** (~250 tokens as two compact tables). No date
  parsing needed for "last week / last month"; specific dates come later.
* **Arithmetic in code.** Last wake window, averages etc. are computed, so the model copies
  numbers instead of calculating them, and the check can verify them.
* **Hidden summary line.** The model ends each answer with `<summary>…</summary>`; it's
  removed before showing, stored in `chat_messages.summary`, and used as history for
  answers older than the newest 4. If missing: the answer's first two sentences.
* **Prompt order for caching:** stable parts first (instructions, rules, profile, age
  band), then sleep data and "right now", then history, then the new message. Groq bills
  cached prefix tokens at 50% and doesn't count them against free-tier limits.
* **No streaming.** The answer is checked before it's shown.
* **Numbers check tolerances:** clock ±5 min; durations ±max(5 min, 5%); durations ≤30 min
  allowed as advice steps; plain integers not checked.

## What is stored (for accuracy analysis)

`chat_traces`, one row per answer: question, kind (answer/emergency/fallback), emergency
match, prompt version, provider, model, every block sent (with token estimate), dropped
blocks, rule ids, the full messages, raw answer, retry answer, final answer, summary,
check result, history turns, tokens, cost, latency, errors, and empty `feedback` /
`label` columns for later scoring (by you, or the LLM raters in `labeling/`).

It contains parents' text, so it's deleted with the baby. `llm_calls` keeps cost only.

Example queries:

```sql
-- How often does each prompt version pass the numbers check, and what does it cost?
select prompt_version, model, count(*),
       avg((check->>'passed')::boolean::int) as pass_rate,
       avg(input_tokens) as avg_in, avg(output_tokens) as avg_out, avg(latency_ms)
from chat_traces where kind <> 'emergency' group by 1, 2 order by 1;

-- Which numbers does the model make up?
select question, check->'unknown' from chat_traces
where (check->>'passed')::boolean = false order by created_at desc;

-- Fallbacks and provider errors
select created_at, kind, provider, error from chat_traces where error is not null;
```

## Configuration (.env locally, Render environment in production)

```
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_API_KEY=gsk_...
LLM_MODEL_SMALL=openai/gpt-oss-120b
LLM_REASONING_EFFORT=low
LLM_MAX_OUTPUT_TOKENS=1200
LLM_PRICES={"openai/gpt-oss-120b": [0.15, 0.60]}
# optional fallback
LLM_FALLBACK_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
LLM_FALLBACK_API_KEY=...
LLM_FALLBACK_MODEL=<a current Gemini Flash model id>
```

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

```
uv run python scripts/chat_eval.py --limit 25          # real provider from .env
uv run python scripts/chat_eval.py --fake              # dry run
```

Each question gets a synthetic baby of the question's age with 30 days of fake logs
(problem picked from the question). Output: `evaluation/chat_runs/*.jsonl`, one row per
question: answer, kind, first-attempt check, retry, summary tag written, tokens, latency.

## Known gaps (v1)

* Emergency matching is keywords + typos. A dry run showed "5 week old has a fever and is
  really hard to wake up" is **not** caught; fever in young babies and "hard to wake"
  belong in the safety research task. Snoring with breathing pauses gets the full
  emergency reply, which may be too strong (better: a strong "see a doctor today").
* No citations or documents yet (v2: RAG, cards).
* Plain integers aren't checked ("3 naps").
