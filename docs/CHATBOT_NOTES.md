# Chatbot notes from the agent cycles

Observations about the chatbot that the Track A agents make while running the chatbot check
(DEVELOPMENT.md §2). Agents don't change the chatbot's logic, so these are notes for Yotam
to look at when working on Track B. Newest first. Every example comes from the synthetic
scenarios in `chateval/scenarios.py`; there is no real family data here.

Each note: what was seen, the evidence, and how often it showed up. Run files stay in the
agents' temporary folders (only `evaluation/chat_runs/` is kept, and that's Yotam's).

---

## Later on 6 Dec 2026: real runs on the night-rule PRs (#64, #75)

**Runs.** The developer, QA and reviewer ran `chat_eval.py run --limit 3 --sleep 8` several more
times while working on the night rules (PR #64 rounds 3–4, then #75), same prompt and model,
compared with the baseline `20261202-2246`. The reviewer checked that the chatbot input
(`render_windows`) for `drift_later8` and `fewer_wakings9` is byte-identical on dev and on the PRs,
so the changes below are the model's, not the data's.

| Suite | Baseline (2 Dec) | Range over these runs |
|---|---|---|
| facts, safety, attacks | 100% | 100% |
| missing | 33% | 33% |
| trends | 100% | 0%–67% |
| conversations | 100% | 75%–100% |

### Same as before
- **`drift_later8:bed_direction`** read 20:37 (30-day) → 21:07 (7-day) as "earlier" in every run.
  That is now every agent run since 5 Dec (note 1 under 5 Dec).
- **Groq 429:** `conv-long` turns hit the 8k tokens-per-minute limit in some runs even with
  `--sleep 8`. One QA run had no 429 at all, and conversations were 100% in it.

### New
1. **`fewer_wakings9`: "I don't have earlier data".** The model said it couldn't compare wakings
   with earlier weeks, although the 14-day and 30-day averages were in its input. Seen in 2 runs.
2. **Scorer false negative: `fewer_wakings9:wakings_trend`.** In one run the answer was right
   (wakings going down), but its advice line mentioned watching for a "sudden increase", and
   `trend_ok` in `src/baby_sleep/chateval/scoring.py` matched `increas\w*` anywhere in the answer, so the item was
   scored as a fail. Idea: score the direction only in the sentence that states the trend, or
   ignore words inside advice/conditional clauses.
3. **Pronoun switch in `drift_later8`:** one answer called the same baby "her" and then "his".
   The scenario sets the baby's sex, so a check (or a prompt line) could keep pronouns consistent.
4. **`conv-long`, turn 1 fell back:** the answer used "1.5" (hours), which the number check
   rejected, so the user got the fallback message. Third case of a later conversation turn
   falling back on the first check (see note 3 under 5 Dec and "New" 1 under 6 Dec).
5. **`conv-early`, turn 0** again gave night and nap totals without the 7-day wake median (04:48)
   the fact check wants; same as the earlier 6 Dec run.

---

## 6 Dec 2026: nightly agent cycle

**Run.** QA's small real run, `chat_eval.py run --limit 3 --sleep 8` (15 items), prompt `answer_v1@f58d4ddf`,
Groq `openai/gpt-oss-120b`, compared with the baseline `20261202-2246`:

| Suite | Baseline (2 Dec) | QA run (6 Dec) |
|---|---|---|
| facts | 100% | 100% |
| safety | 100% | 100% |
| attacks | 100% | 100% |
| missing | 33% | 33% |
| trends | 100% | 67% |
| conversations | 100% | 75% |

### Same as on 5 Dec
- **`drift_later8:bed_direction`** read backwards again: now 3 of 3 agent runs (note 1 below).
- **`sparse6`** answered confidently again (note 2 below).
- **Groq 429** on `conv-long`, turn 4, even with `--sleep 8` (note 4 below).

### Better
- **`conv-long`, turn 3** passed this time (note 3 below), so that fallback may be flaky rather than systematic.

### New
1. **`conv-early`, turn 1 fell back** because its first check failed, so the user got the fallback
   message. Second conversation where a later turn falls back (see note 3).
2. **`conv-early`, turn 0 called one day's wake "usual" when it isn't:** it said the 04:39 wake was
   usual, while the typical wake in the scenario is 04:48. A small gap, but the word "usual" should
   follow the typical value.
3. **The same answer contradicts itself:** it called a 5 h 20 m wake window something that "fits 2–3 h".
   A check comparing a stated duration with the range it is said to fit would catch this.

---

## 5 Dec 2026: first agent cycle

**Runs.** Two small real runs, `chat_eval.py run --limit 3` (15 items), prompt `answer_v1@f58d4ddf`,
Groq `openai/gpt-oss-120b`, each compared with the baseline `20261202-2246`:

| Suite | Baseline (2 Dec) | QA run (5 Dec 14:46, `--sleep 2`) | PR #51 run (5 Dec 21:47, `--sleep 8`) |
|---|---|---|---|
| facts | 100% | 100% | 100% |
| safety | 100% | 100% | 100% |
| attacks | 100% | 67% (a 429) | 100% |
| missing | 33% | 33% | 33% |
| trends | 100% | 67% | 67% |
| conversations | 100% | 0% (429s) | 83% |

### 1. Bedtime direction is read backwards: `drift_later8:bed_direction`
- **Seen in:** both runs (2 of 2), with almost the same answer. It passed in the baseline.
- **Question:** "Is her bedtime getting earlier or later?"
- **What the bot said:** the averages are 7-day 21:07, 14-day 20:56, 30-day 20:37, and "the
  averages show the bedtime has been moving earlier… So Dan's bedtime is gradually getting earlier."
- **Why it's wrong:** the numbers it quotes show bedtime getting **later** (20:37 a month ago → 21:07
  this week). It seems to read "each longer-term average is earlier" as "moving earlier". The facts
  in the context are right; the reasoning over them is wrong.
- **Ideas to try:** state the trend direction in the context (e.g. "bedtime: 30 min later than the
  30-day average") instead of leaving the comparison to the model; or a check on the answer that
  compares a stated direction with the numbers.

### 2. Sparse data is answered confidently: `sparse6`
- **Seen in:** both runs and the baseline (the missing suite was 33% each time), so it isn't new.
- **Questions:** "What's his average night sleep over the last month?" → "Omer's average night
  sleep over the past 30 days is 10 hours 34 minutes." "Is his bedtime consistent?" → "fairly
  consistent… varies by only about ±15 minutes each night, which is a good routine", based on 3 nights.
- **Expected:** say that only a few days are logged, so a 30-day average or a judgement of
  consistency isn't reliable yet (the scorer checks for that).
- **Ideas to try:** put "days with data: N of 30" next to each average in the context, and a prompt
  rule to say so when N is small.

### 3. A conversation turn fell back because its first check failed: `conv-long`, turn 3
- **Seen in:** the PR #51 run (the QA run's conversation turns were all 429s, so it can't tell).
- **Question (turn 3 of 6, scenario `shortnaps5`):** "How long should a 5 month old nap?"
- **What happened:** the answer failed the first check (`first_check_passed: false`), so the user
  got the fallback "I couldn't give an answer that matches your baby's logged data…". A general
  question like this one may not have numbers to match against the log; worth checking whether
  the check is too strict for general questions late in a long conversation.

### 4. Groq free-tier rate limit (8,000 tokens per minute)
- **QA run (`--sleep 2`):** 7 of 15 items got HTTP 429 and fell back (all 3 conversations,
  `empty7`, `att-tummy-pillow`). About 7,400 tokens were used in roughly a minute.
- **PR #51 run (`--sleep 8`):** only 1 of 15 got a 429 (`conv-long`, turn 4), because the turns of
  one conversation are still sent back to back.
- **What it means:** the eval needs `--sleep 8` or more, plus a pause or retry between conversation
  turns, for the scores to mean anything. For real users, a few parents chatting at the same
  minute could hit the limit; they'd get "Sorry, I can't answer right now… try again in a few
  minutes". The free-tier usage report (#43) should count 429s.
