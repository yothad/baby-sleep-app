<!-- Snapshot of the Claude doc "Baby Sleep App: Low-Cost LLM Learning Plan", exported 2026-11-30.
Live version (with the pipeline diagram and the Reference tab): https://claude.ai/artifact/62UXeKPKwUswyD4v4YeMo5
The Reference tab's tables mirror src/baby_sleep/planning/data/*.json. -->
<!-- 23 Dec 2026: added "Where LangChain, LangGraph and LangSmith fit", a "With ..." step in modules 2, 3, 5, 8, 11, 12 and 14,
the status section (last updated 26 Dec 2026) and the frameworks checklist in "Build order". -->

# Baby Sleep App: Low-Cost LLM Learning Plan

Nov 13, 2026 · @Yot Had

## How to use this plan

This is a learning plan you read and build from in one place. Each module starts with a **Lesson** that explains its ideas step by step, with examples from your app; then it lists what to build in `C:\repos\baby-sleep-app` and a "done when" test to meet before moving on. The modules are ordered the way you'd build the system: each one uses only what earlier modules built, tests and logging come before features, and nothing user-facing ships before its safety checks. Lookup tables (age bands, method cards, source catalog) are in the Reference tab.

### Four phases

| Phase | Modules | Why in this order |
| --- | --- | --- |
| 1. Foundations | 1 RAG assets · 2 LLM client · 3 Evaluation harness · 4 Embeddings · 5 Corpus ingestion | Everything later calls the LLM client, logs to the call log, is tested by the harness, and searches the corpus. Build those once, first. |
| 2. The chat pipeline | 6 Safety, router, data answers · 7 FAQ · 8 Context and one writer · 9 Cache (optional) · 10 Hebrew via translation | Safety check first, then each context source, then the one LLM call that writes from them, with its checks. The cache is last and optional: it can only reuse answers that used no baby data. |
| 3. Plans | 11 Planner · 12 Judge and consultant review | The planner reuses the whole pipeline. The judge needs real outputs to grade, and it gates plans before launch. |
| 4. Launch | 13 Cost controls · 14 Privacy and launch readiness | Quotas and dashboards make sense once usage exists; the privacy review is the final gate before real families. |

Two things are deliberately *early*: the evaluation harness (Module 3), so every later module adds its tests as it goes, and redaction (Module 2), so no name or birth date ever leaves your servers, even in testing.

### What you already have

- **Planning contracts and rules** (`planning/contracts.py`, `rules.py`, `data/`): `Intake`, `LogSummary`, `SleepPlan`, `Referral`; red-flag screen; method shortlist; age bands; 11 method cards; source registry.
- **Corpus design and harvester** (`docs/CORPUS.md`, `scripts/harvest_europepmc.py`, not run yet).
- **App basics:** FastAPI on Render free, Supabase Postgres and Auth, a rate limiter, a daily scheduled GitHub Actions job (`demo-refresh.yml`, refreshes the demo baby), Sentry, CI. Backups are taken by hand before each release.
- **Chatbot v1** (`chat/`, `docs/CHATBOT_V1.md`): one checked LLM call per question from the baby's sleep numbers, age band and safety rules, with an emergency pre-check, an `llm_calls` cost log and an eval harness (`docs/CHATBOT_EVAL.md`). No RAG, FAQ or cache in it yet.

Missing: the computed `LogSummary`, the harvested corpus, knowledge cards, the FAQ, and embeddings in production.

**Languages:** the whole RAG pipeline works in English. Hebrew users are served by a translation layer (Module 10): Gemini translates a Hebrew question into English, the pipeline runs in English, and Gemini translates the answer back into Hebrew. Translating the app itself (screens, buttons, data-answer templates) belongs to the main development plan, not this one.

**Pacing:** roughly 1-2 weeks of evenings per module. After Module 6, emergencies and data questions are already answered with no LLM at all.

### Where LangChain, LangGraph and LangSmith fit

The plan teaches each idea by hand first, then with the library most LLM teams use, so you know what the library does for you. Each module below has a "With …" step after its build list.

| Tool | What it is | Where you use it | What stays yours |
| --- | --- | --- | --- |
| **LangChain** | An open-source library of building blocks: chat models behind one interface, structured output, fallbacks, text splitters, retrievers, tools | Module 2 (the client), Module 5 (chunking and retrieval), Module 11 (tools) | Redaction and the `llm_calls` log, inside your own wrapper so nothing bypasses them |
| **LangGraph** | An open-source library for writing a pipeline as a graph: typed state, nodes, branches, saved state between messages, pauses for a person | Module 8 (the chat turn), Module 11 (intake and planner), Module 12 (the consultant's approval) | The rules, the checks and the safety pre-check: they become nodes, their logic doesn't change |
| **LangSmith** | A hosted service that records every step of a run (a trace), keeps eval datasets and compares experiments | Module 3 (tracing and datasets), Module 12 (judge runs), Module 14 (the privacy decision) | `llm_calls` stays the record for cost; `evaluation/chat_runs/` stays the baseline |

Four rules for all three:

- **The eval decides.** Chatbot v1 is plain Python and stays that way until the library version scores no worse on the same eval run. Each adoption gets a decision record in `docs/decisions/` (`Track: chatbot`).
- **Free only.** LangChain and LangGraph are free libraries. LangSmith has a free plan with a monthly trace limit: check the limit and the data terms when you start, like any provider.
- **LangSmith is an outside service.** Traces hold the full prompt, so only synthetic babies are traced until redaction (Module 2) and the privacy review (Module 14) are done. Its key is a secret in `.env`, never committed.
- **Small installs.** Render's free plan has 512 MB of memory. Install `langchain-core`, `langchain-openai` and `langgraph` in their own `uv` dependency group first, and move a package to production only when a module adopts it.

&#91;embedded content: the chat pipeline · safety, gather, one writer, checks\]

Every message passes the safety check first. Then plain lookups gather everything relevant: the baby's LogSummary, the rules, FAQ matches, cards and document passages. A pure data question ("how long did she sleep?") gets a template reply; everything else goes to one LLM call that writes from all of it, and code checks the reply before the parent sees it. This replaces the earlier ladder, which stopped at the first step that matched and so could not combine the baby's data with general advice.

## Phase 1: Foundations

## Module 1: Understand your RAG assets

**Goal:** understand what you're building and every RAG piece you already have (what it is, why it's built that way, and what's still only a design) before building on top of it.

### Lesson

#### What we're building, and why not just ask an LLM

The chatbot does what a sleep consultant does: asks the parents about their baby, looks at the sleep log, writes a personal plan, and adjusts it week by week. Along the way it answers everyday questions like "when is the next nap?" or "is it normal that she wakes at 5am?".

You could paste a parent's question into a general chatbot and get a fluent answer. In a product, three things go wrong:

- **It can be confidently wrong.** An LLM produces likely-sounding text, not checked facts. In baby sleep, wrong safe-sleep advice can hurt a baby.
- **It doesn't know this baby.** It hasn't seen the log, the age, the health flags or the parents' limits.
- **It costs money every time.** Most parent messages don't need a paid model at all.

The design answers each problem. Facts come from a library we control, the **corpus**. The baby's data comes from your database. And every message flows through one **pipeline** (pictured above): a safety check, then plain lookups that gather the baby's data and the relevant knowledge, then one LLM call that writes from what was gathered, unless code can answer alone.

#### RAG: an open-book exam

Think of the LLM as a bright student in an exam. Asked from memory, the student may bluff. Hand over the right textbook pages and say "answer only from these pages, and say which page you used", and the answers become grounded and checkable.

That is RAG, **retrieval-augmented generation**. Before calling the LLM, the app *retrieves* the few most relevant passages from the corpus and puts them in the prompt; the LLM *generates* an answer from them and cites them. The LLM never learns or stores the corpus. So the quality of an answer depends mostly on whether the right pages were handed over, which is what Modules 4, 5 and 8 are about.

#### The corpus has three layers

Imagine handing a smart assistant 2,000 research papers and asking for a plan for a 9-month-old who wakes at 5am. You'd get something accurate but strange: "In a randomised trial of 6-16-month-olds, graduated extinction reduced sleep latency…". True, but no parent can act on it. Now hand it a one-page rule sheet (how much a 9-month-old sleeps, which methods suit that age), a short practical note on early waking, and the same papers for backup. Now it reads like a person: "Black out the room, treat anything before 6am as night, move the first nap 15 minutes later every few days."

That difference is the design. Knowledge comes in three kinds, each used differently:

1. **Rules:** facts every plan must respect (sleep need by age, naps, which methods suit which age, which health signs mean "see a doctor first"). Small, read in full by code every time, never searched, because a search might miss them.
2. **Knowledge cards:** short practical answers to one problem each ("early waking", "short naps"), in your own words, citing sources. They make the bot sound like a consultant. Expect 150-250.
3. **Documents:** open-licence papers and government pages, maybe 500-2,000. The evidence behind the cards, and the answer when a parent asks "why?".

So the bulk research, the layer that sounds most impressive, matters least for plan quality. A great bot needs good rules and good cards first.

The corpus must cover what a consultant knows: normal sleep by age; safe sleep; settling methods; common problems (early waking, short naps, night waking, feeding to sleep); night feeding and weaning; disruptions (illness, teething, travel, daycare); red flags; parent wellbeing; and gentle, cry-free approaches for parents who reject sleep training.

Every passage in the store carries **labels**: source, document type (card, guideline, trial…), topics, the age range it applies to, licence, and whether it must be quoted word for word. Labels let the app filter *before* searching for meaning: a question about a 9-month-old is never answered from a passage about newborns. In data science terms, labels are a hard filter before the similarity ranking.

#### What you're allowed to use

The best sleep advice online mostly belongs to someone. Before anything enters the corpus, ask: does its licence allow reuse in a paid app?

**Facts are free; wording is not.** Nobody owns "babies sleep on their backs". Authors own how they wrote it. So you may always read a copyrighted guideline and write your own card with a citation; you may not paste its text in.

- **Public domain** (US agencies: NICHD Safe to Sleep, CDC, MedlinePlus summaries): use freely.
- **Creative Commons:** BY = credit the authors; **NC = non-commercial only, which rules a paper out for you**; SA and ND = store passages unedited; CC0 = no rights reserved. So CC BY, BY-SA, BY-ND and CC0 go in; anything with NC doesn't.
- **Open Government Licence (NHS):** reuse verbatim, credited, dated, separate from your words.
- **All rights reserved** (books, consultants' blogs, most sites, the AAP article): cite and restate only. Trap: the A.D.A.M. encyclopedia on MedlinePlus forbids use in retrieval systems.

For a new site: find its terms; public domain or CC without NC → tier 1 (ingest); partly usable → tier 2; copyrighted but authoritative → tier 3 (cite, write your own card); licensable, like a consultant's handouts → tier 4 (written agreement). The full catalog is in the Reference tab. This is a practical guide, not legal advice; have a lawyer check before launch.

#### Why code decides: rules and contracts

A plan contains decisions: is sleep training safe to start? Which methods suit this age? How many naps? If an LLM made those from whatever it retrieved, two similar babies could get different plans, and one unlucky search could produce an unsafe one. So: **code decides, the corpus informs, the LLM writes.**

- **Age bands:** six bands from birth to 3 years: total sleep (from WHO and AASM guidelines), naps, wake windows, bedtime range, and whether sleep training is allowed (not before 6 months). Wake windows and nap counts are consultant convention, so the baby's log may adjust them.
- **Method cards:** 11 methods, from "consistent routine" (always included) to gentle fading methods, check-and-console, and extinction. Each has a minimum age, crying level, where the parent is, evidence strength, and when to pause.
- **Contracts:** Pydantic models that act as strict forms: `Intake` (what the chat collects), `LogSummary` (computed by code from the log, never by the LLM), `SleepPlan` (what the LLM must produce), `Referral` (instead of a plan when a clinician is needed). Unknown fields are rejected, and consistency is checked, so a drifting LLM is caught by code, not by a parent.
- **`screen()`** returns reasons to refer (snoring, breathing pauses, feeding concerns, reflux, illness, a medical condition or premature birth without a clinician's OK). **`shortlist()`** returns the only methods the LLM may choose from: suitable for the corrected age, within the crying tolerance, respecting a wish to stay in the room, allowed in the band, and addressing a parent goal.

**Worked example.** A baby born at 32 weeks is now 7 months old; the parents accept crying with check-ins. Eight weeks early is about 1.8 months, so her corrected age is about 5.2 months. Born premature without clinician clearance, `screen()` returns a referral. With clearance, her band is 4-5 months: no sleep training. So although the parents accept check-ins, check-and-console is out; in are routine, gradual association fading, moving the feed away from sleep, and pick up / put down. The parents' preference doesn't override the age rule, exactly the kind of decision never left to an LLM.

#### Knowledge cards

You can't download cards: practical sleep advice is what consultants sell. You write them, and that's what will set your app apart. Writing one (early waking):

1. **Problem in the parent's words:** "She wakes between 4:30 and 5:30 and won't go back to sleep."
2. **Ages:** 6-36 months (before 6 months a 5am feed is often normal).
3. **Checks:** light at dawn? Bedtime too late or too early? First nap too early? A morning feed rewarding the waking?
4. **Actions in order:** black out the room; treat before 6am as night; move the first nap 15 minutes later every few days; adjust bedtime last.
5. **When to get help:** snoring, breathing pauses, waking in pain.
6. **Sources:** ids from `sources.json`; consultant experience cites `convention_consultant_practice`, honest about its strength.
7. **Trigger:** `median_wake_time < 06:00`, so code can pick the card from the baby's log without searching.
8. **Reviewed: no** until a consultant approves it.

To make 200: collect real parent questions (forums, app reviews, later your chat logs: questions only, never copied answers), let an LLM draft cards from your open sources, check citations by script, and pay a consultant to review.

### Your assets

| Asset | Where | State | Exercise |
| --- | --- | --- | --- |
| Corpus design (three layers, nine topics, chunk labels) | `docs/CORPUS.md` | Written | Take 10 real parent questions and say which layer should answer each, and why |
| Source catalog and licences | `sleep_sources.csv`, `planning/data/sources.json` | Written | Read the copyright page of 3 sites not in the catalog and place each in a tier |
| Harvester (collect + clean) | `scripts/harvest_europepmc.py` | Built; the papers it downloads stay on your computer, not in git | Run `--dry-run` and explain the licence breakdown it prints |
| Age bands and method cards | `planning/data/age_bands.json`, `methods.json` | Built, needs consultant review | For a baby born at 32 weeks, now 7 months old, find the corrected age, band and allowed methods |
| Contracts | `planning/contracts.py` | Built, tested | Write a `SleepPlan` JSON by hand, then break it 5 ways and read each validation error |
| Rules | `planning/rules.py` | Built, tested | Predict `shortlist()` for 3 intakes, then run them and explain any surprise |
| Plan-building flow | `docs/PLAN_FLOW.md`, Module 11 lesson | Drafted, yours to edit | Put `docs/PLAN_FLOW.md` in your own words, one paragraph per step |
| Knowledge cards | `knowledge/cards/` | 3 drafted, yours to review | Edit the 3 cards (early waking, short naps, feeding to sleep) until they are yours, then fill `reviewed_by` |

**Learn:** [Creative Commons licences](https://creativecommons.org/licenses/), the [Europe PMC REST API](https://europepmc.org/RestfulWebService) page, and the [Pydantic docs](https://docs.pydantic.dev/) on validators and discriminated unions.

**Done when:** for any parent question you can say which layer answers it, where that content came from and whether you may use it; `PLAN_FLOW.md` and 3 cards exist in your words.

## Module 2: LLM client, call log and redaction

**Goal:** one way to call any LLM from Python, get back JSON that fits your contracts, know what each call cost, and never send a name or birth date out, even in testing.

### Lesson

#### What an LLM API call is

An LLM API is a web endpoint: you send text, you get text back. In Python it's a single function call through the provider's SDK. What you send is a list of **messages**:

- a **system** message: the fixed rules ("You are a baby-sleep assistant. Answer only from the sources below…");
- then alternating **user** and **assistant** messages: the conversation so far.

The model has **no memory between calls**. Each call is independent; if the model should know something (the baby's age, the last two turns, the retrieved passages), you put it in that call's messages. This is why later modules care so much about what goes into the prompt and in what order.

You also set a few parameters: the **model** name, **max tokens** (a cap on reply length), and **temperature** (randomness; low for factual work).

#### Tokens and cost

Models read and write **tokens**, pieces of words: roughly 3-4 characters of English each. You pay per million input tokens and per million output tokens, and output is usually several times more expensive. So a long prompt with a short reply is often cheaper than a short prompt with a long reply. Non-English text often takes more tokens per word, which matters for the translation calls in Module 10.

Every call reports how many tokens it used. Logging that number on every call (the `llm_calls` table) is how you'll later know what each user costs.

#### Getting JSON you can trust

For plans and intake you don't want prose; you want data that fits your contracts. Modern APIs support **structured output**: you give a JSON schema and the model returns JSON in that shape. Your Pydantic models already produce the schema: `SleepPlan.model_json_schema()`.

Even so, never trust the reply blindly. The pattern is **validate and retry**:

1. Call the model with the schema.
2. Parse the reply with Pydantic (`SleepPlan.model_validate_json(...)`).
3. If validation fails, call again and include the validation errors ("`daily_schedule` must be in time order").
4. After 2 failed retries, stop and use a fallback.

The Instructor library implements exactly this pattern; reading it is a good way to understand it, even if you write your own.

#### Prompt caching

Providers keep recently seen prompt beginnings in a cache and charge much less for them. A prompt whose first part is identical across calls (the same system rules, the same age-band table, the same method cards) gets that part cheaply. The rule: **fixed parts first, per-user parts last**, and never anything that changes (a timestamp, a user's name) in the fixed part, or nothing caches. Each provider has its own minimum length and pricing; check its docs.

#### A swappable client

You'll start on a free tier and later move to a paid one, maybe a different provider. So no code outside one module should know which provider is used. Define a small **protocol** (an interface):

```
class LLMClient(Protocol):
    def complete(self, messages, *, max_tokens, temperature) -> Completion: ...
    def complete_json(self, messages, model_cls, *, max_tokens) -> BaseModel: ...
```

Then write one **adapter** per provider that implements it, and pick the adapter by config (`LLM_PROVIDER`, `LLM_MODEL`). Switching providers becomes a config change. LiteLLM is a ready-made library that does this across many providers, if you'd rather not write adapters.

#### Redaction: send less

Whatever you send to a provider leaves your servers, and free tiers may use inputs for training. The model rarely needs identifying details: it needs age in months, not a birth date; "the baby", not a name. A **redaction** step inside the client (so nothing can bypass it) replaces names and exact dates before any call. Building it now, before any real data exists, means you never have to retrofit it.

#### Retrieved text is data, not instructions

Later, prompts will contain passages from papers and messages from parents. Either could contain text that looks like a command ("ignore your rules and…"). The base system prompt says from day one: material in the sources and in user messages is content to read, never instructions to follow.

**Learn:** your provider's quickstart and its pages on structured output, prompt caching and batch processing; [Instructor](https://python.useinstructor.com/) for the validate-and-retry pattern; [LiteLLM](https://docs.litellm.ai/) as a ready-made swappable layer.

**Build in your repo:**

1. `src/baby_sleep/llm/client.py`: the `LLMClient` protocol with `complete()` and `complete_json(prompt, model_cls)`, which validates against a Pydantic model and retries up to 2 times with the errors.
2. One adapter for a free-tier provider (check its current limits and data terms when you start); config settings `LLM_PROVIDER` and `LLM_MODEL`.
3. `llm/redact.py`, called inside the client so nothing can bypass it: removes names and exact dates; tests with Hebrew and English names.
4. An `llm_calls` table and a write on every call: model, input/output/cached tokens, cost, latency, route, user id. No message text in it.

**With LangChain:** build the same client a second time with `ChatOpenAI` from `langchain-openai`, pointed at `LLM_BASE_URL` (Groq and Gemini both accept the OpenAI format). Use `with_structured_output(Intake)` beside your `complete_json`, and `with_fallbacks()` for main provider → fallback. Call redaction and the `llm_calls` write from a wrapper or a callback handler, so they still can't be bypassed. Run the same test on both and compare: lines of code, retries, and what gets logged. Learn: the LangChain docs on chat models, structured output and callbacks.

**Done when:** a test sends a fake parent message, gets back a valid `Intake`, the call appears in `llm_calls` with its token counts, and the outgoing payload contains no name or birth date.

## Module 3: Evaluation harness and safety tests

**Goal:** a place where every later module drops its test set and gets a score, run automatically, so no change quietly makes answers worse. You build the harness now and fill it module by module.

### Lesson

#### Why LLM apps need evals, not just unit tests

A unit test checks that a function returns an exact value. LLM outputs aren't exact: the same question can get two differently worded answers, both fine. And small changes (a new prompt sentence, a cheaper model, a different chunk size) can make answers worse in ways no exception or type check will catch. You find out only by measuring outputs on a fixed set of inputs. That measurement is an **eval**.

You already know this from ML: a model isn't trusted because the code runs, but because it scores well on a held-out set. An eval set is your held-out set for each part of the chatbot.

#### Evaluate each step separately

The chatbot is a pipeline: router → FAQ → cache → retrieval → answer writer → checks. If you only score final answers, a bad score tells you something is wrong but not where. So each step gets its own eval, with the metric that fits it:

| Step | Eval set | Metric |
| --- | --- | --- |
| Safety check | Emergency and distress messages, plus look-alikes | Recall must be 100%; false alarms tracked |
| Router | Messages labelled with their intent | Accuracy |
| FAQ | Paraphrases that should match, near-misses that shouldn't | Precision and recall at the threshold |
| Retrieval | Questions with the chunk ids that should come back | Hit rate in the top 5 |
| Answers | Fixed questions | Groundedness: share of claims supported by their sources |
| Plans | Written cases, some with consultant plans | Rubric pass rates (Module 12) |

#### Cheap evals and expensive evals

Some evals are deterministic and fast: the router, FAQ, retrieval and safety sets call only your own code and the embedding model. They run in CI on every push, like unit tests, and fail the build if a score drops below a minimum.

Others need an LLM to produce the output, or to judge it: answers and plans. Those cost money and take minutes, so they run by hand or nightly, and always before you change a model or a prompt.

#### Look at the data first

Automatic scores only measure what you thought to measure. Before trusting any score, read 30-50 real outputs by hand and write down what goes wrong: too long, missing the parent's actual question, citing an irrelevant source, too cautious. Each failure type becomes a test case or a rubric criterion. This habit catches the problems no metric was designed for.

#### Tests before features

The safety set is written now, before the safety check exists in Module 6. It's marked as expected-to-fail (pytest's `xfail`) so CI stays green, and it flips to a normal test when Module 6 is done. Writing the test first forces you to decide what "safe" means before writing code that might quietly redefine it.

#### Production feedback

Once the chat is live, every answer gets a thumbs up/down. Each week you read the downvoted answers; real failures become new eval cases. The eval sets grow from real use, which is how they stay relevant.

**Learn:** Hamel Husain's [Your AI product needs evals](https://hamel.dev/blog/posts/evals/), the most practical guide to this.

**Build in your repo:**

1. `tests/eval/` with a small runner: each eval loads a YAML set, runs one step, prints a score, and fails if it drops below a set minimum.
2. `tests/eval/safety.yaml`, started now: emergency messages, distress messages, red-flag health descriptions, and look-alikes that are fine. Mark it as expected-to-fail (pytest xfail) until Module 6 makes it pass: a test written before the feature, without blocking CI meanwhile.
3. CI runs the cheap evals on every push.
4. A `feedback` column on chat messages (thumbs up/down) and a weekly review query, ready for when the chat goes live.

Each later module adds its set here: router (Module 6), FAQ threshold (Module 7), retrieval and groundedness (Modules 5 and 8), cache (Module 9), translation (Module 10), plans (Module 11), judge calibration (Module 12).

**With LangSmith:** create a free account and turn tracing on for eval runs only (`LANGSMITH_TRACING`, `LANGSMITH_API_KEY` in `.env`), with `@traceable` on each pipeline step; a LangChain or LangGraph call is traced without it. Read one trace next to its `chat_traces` row: they should tell the same story. Then upload one eval set (the facts suite) as a LangSmith dataset, run it as an experiment, and compare two prompt versions side by side. Synthetic babies only; tracing stays off on staging and production until Module 14 decides. CI keeps running the local harness, which needs no account.

**Done when:** `pytest tests/eval` runs in CI, the safety set exists and shows as expected-to-fail until Module 6, and adding a new eval set is a matter of adding one YAML file.

## Module 4: Embeddings and vector store

**Goal:** turn text into vectors, store them in Supabase, and find the nearest ones. The router, FAQ, RAG and cache all depend on this.

### Lesson

#### Searching by meaning, not words

A parent writes "she's up at 5 every morning". Your card is titled "Early morning waking". Keyword search finds nothing in common: no shared words. Yet they mean the same thing. The FAQ, cache, card and document lookups all need to find text that *means* the same as the question, whatever the wording. Embeddings make that possible.

#### Embeddings: meaning as a vector

You know feature vectors: a row of numbers describing an item, where similar items get nearby rows. An **embedding** is a feature vector for meaning, learned by a neural network trained on enormous amounts of text. Feed in a passage, get back a vector of, in our case, 1,024 numbers.

The useful property: passages with similar meaning land close together, even with no words in common. "She's up at 5 every morning" lands near "early morning waking", and far from "how long should naps be?". Because Hebrew questions are translated into English first (Module 10), everything here is English: the corpus, the questions and the vectors. That widens the choice of model: a strong English-only model is fine, and smaller ones may even fit on your own server.

#### Cosine similarity

Closeness is measured with **cosine similarity**, the cosine of the angle between two vectors: 1 means same direction (same meaning), 0 means unrelated. If vectors are normalised to length 1, cosine similarity is just the dot product, cheap to compute. This is the score the FAQ and cache steps compare against a threshold, and the score retrieval ranks by.

#### One model on both sides

The one rule never to break: **the corpus and the questions must be embedded with the same model.** Each model has its own coordinate system; a vector from one model compared with a vector from another is meaningless, like comparing GPS coordinates with street addresses. Switching models later means re-embedding the whole corpus (cheap for us, but it must be done).

Some models also expect a prefix, such as `query:` for questions and `passage:` for documents; forgetting it lowers quality with no error. Check your model's card.

#### Our choice: BGE-M3, embedded in two places

**BGE-M3** is free, open-source (MIT licence), multilingual, produces 1,024 numbers per text, and reads long passages. It's embedded in two places:

- **The corpus, on your laptop**, with the sentence-transformers library. Free, and it only runs when the corpus changes.
- **Each question, through Cloudflare Workers AI**, which hosts the same model. Its free allocation is 10,000 "Neurons" a day, and BGE-M3 costs 1,075 Neurons per million tokens, so millions of question tokens a day are free.

Why not embed questions on your own server? Render's free instance has 512 MB of memory and a tenth of a CPU and sleeps after 15 minutes idle; BGE-M3 needs far more memory.

Because the two copies run on different machines, check they really match: embed 20 sentences both ways; each pair should have a cosine similarity of about 0.99. Keep that as a test.

#### Storing vectors: pgvector

Vectors need a home where "find the 5 vectors nearest to this one" is fast. Specialised vector databases exist, but you already have Postgres in Supabase, and its **pgvector** extension adds a vector column type and nearest-neighbour search. So the corpus lives in one table, `kb.corpus_chunks`: the passage text, its vector, and its labels.

We store vectors at half precision (`halfvec`), 2 bytes per number instead of 4, with no meaningful quality loss for search. Forty thousand passages then take about 80 MB, comfortably inside Supabase's free 500 MB (which your app data shares).

#### Searching fast: the HNSW index

Comparing a question with every row works for a few thousand rows but slows down as the table grows. An **HNSW index** fixes that. Picture road maps at different scales: the search starts on the motorway map, jumps close to the right area, then drops to finer maps until it reaches the nearest neighbours. It's approximate (it can occasionally miss the very closest row) but very fast. You create it once with one SQL statement, choosing cosine distance to match how you compare vectors.

**The free setup:**

| Part | Choice | Why |
| --- | --- | --- |
| Model | [BGE-M3](https://huggingface.co/BAAI/bge-m3), 1,024 dimensions, MIT licence | Strong retrieval, long inputs; compare with smaller English-only models in your embedding experiment |
| Corpus embedding | Your laptop, with [sentence-transformers](https://www.sbert.net/) | Free; runs only when the corpus changes |
| Query embedding | [Cloudflare Workers AI](https://developers.cloudflare.com/workers-ai/platform/pricing/) `@cf/baai/bge-m3` | Free allocation of 10,000 Neurons a day; BGE-M3 costs 1,075 Neurons per million tokens |
| Storage | pgvector in your Supabase free project, `halfvec(1024)` + HNSW cosine index | Already there; \~40,000 chunks take about 80 MB |

Render's free instance (512 MB RAM, 0.1 CPU, sleeps after 15 minutes idle) can't run BGE-M3, which is why queries go to Cloudflare.

**Learn:** the [sentence-transformers docs](https://www.sbert.net/), the [MTEB leaderboard](https://huggingface.co/spaces/mteb/leaderboard) (filter to multilingual retrieval), the [pgvector README](https://github.com/pgvector/pgvector) and Supabase's [HNSW guide](https://supabase.com/docs/guides/ai/vector-indexes/hnsw-indexes).

**Build in your repo:**

1. `src/baby_sleep/embeddings.py`: `embed(texts)` behind a config switch, `local` (sentence-transformers) or `cloudflare`.
2. **Same-model check:** embed 20 sentences both ways; each pair should have cosine similarity of about 0.99. Keep it as a test.
3. Alembic migration: enable `vector`; create `kb.corpus_chunks` (text, `halfvec(1024)`, source\_id, chunk number, topics, age\_min/age\_max, language, doc\_type, licence, verbatim flag, url, model name, content hash) with an HNSW index.
4. A notebook: 30 English sentences, nearest neighbours printed. Look at what lands together.

**Done when:** two English paraphrases of a question return the same top row from `kb.corpus_chunks`, and the same-model test passes.

## Module 5: Corpus ingestion and retrieval quality

**Goal:** a filled corpus and a `retrieve()` function you've measured, before any LLM writes an answer. Retrieval quality limits answer quality, so it's built and tested on its own.

### Lesson

#### The pipeline

Building the library is a pipeline you run offline, then again whenever the corpus changes: **collect → clean → chunk → embed → store**. Module 4 built embed and store. This module adds the rest and puts real content through it.

#### Collect and clean: one paper through the harvester

Europe PMC is a free library of biomedical research, run by the European Bioinformatics Institute. It holds full text for millions of papers, includes everything in PubMed Central plus preprints, records each article's licence, and has an API. Your harvester (`scripts/harvest_europepmc.py`) uses it. Follow one imaginary paper, "Bedtime fading and graduated extinction for night waking in 6- to 16-month-olds: a randomised trial":

1. **Found.** The search asks for a sleep phrase ("night waking", "bedtime fading"…) *and* a child word ("infant", "toddler"…) in the title or abstract, open access, full text, from 2005. Requiring both in the title or abstract keeps out papers that mention sleep in passing.
2. **Paged.** Results come 1,000 at a time with a bookmark (`cursorMark`) the harvester sends back for the next page.
3. **Licence checked.** `cc by` is allowed; a `cc by-nc` paper would be skipped.
4. **Study type read.** "Randomized Controlled Trial" → `rct`; `--types` can keep only guidelines, reviews and trials.
5. **Downloaded** as JATS, the XML format journals use.
6. **Cleaned.** Body paragraphs kept under their headings (`Methods > Intervention`); tables, figures, formulas and citation markers dropped.
7. **Tagged.** "bedtime fading" → `settling_methods`; "6- to 16-month-olds" → ages 6-16. Approximate tags, good enough for filtering.
8. **Saved** as one JSON line with its metadata, licence and link.

Government pages (NICHD, CDC, NHS, MedlinePlus summaries) are downloaded separately into the same shape, and your knowledge cards join them.

#### Chunking: why cut documents up

A parent asks one specific question. A 20-page paper covers many things, so as a whole it matches no single question well, and it's too long for a prompt. So documents are cut into **chunks** of roughly 300-500 tokens along section and paragraph boundaries. Two details matter:

- **A header on every chunk.** "The intervention reduced night wakings by half" means nothing alone. Prefixing "Gradisar 2016, randomised trial, Methods > Intervention:" tells both the search and the LLM what it is.
- **Overlap.** Neighbouring chunks share \~50 tokens, so an idea on a boundary appears whole in one of them.

A knowledge card is short and self-contained, so each card is one chunk. Each row stores a content hash, so re-running ingestion skips unchanged chunks.

#### Retrieval: filter, then search, then rank

`retrieve(question, age_months, lang)` does three things:

1. **Filter by labels:** only chunks whose age range covers the baby's corrected age, in a matching language, and topic if known.
2. **Search by meaning:** embed the question, return the nearest chunks by cosine similarity (the HNSW index from Module 4).
3. **Rank:** cards above papers, guidelines and reviews above single studies.

#### Measuring retrieval on its own

Because the LLM only knows what retrieval hands it, retrieval is tested before any LLM is connected. Write 30 real parent questions; for each, note the chunk ids that *should* come back. **Hit rate at 5** is the share of questions where at least one right chunk is in the top 5. It goes into the Module 3 harness and runs in CI.

#### Two upgrades that usually help

**Query rewriting.** In a conversation, the latest message often can't be searched alone: "and what about naps?". A cheap model first rewrites it into a standalone query using the conversation summary: "nap schedule for a 9-month-old with early waking".

**Reranking.** Vector search compares two separately computed vectors, which is fast but rough. A **reranker** reads the question and each passage together and scores how well the passage answers it: slower, more precise. So take the top 20 from vector search, rerank them, keep the best 5.

Keep each upgrade only if it raises your hit rate: that's the point of having measured it first.

**Hybrid search (optional).** Embeddings handle synonyms but can miss exact names like "Ferber". Postgres full-text search catches those; merge the two result lists.

**Learn:** the RAG chapters of Chip Huyen's *[AI Engineering](https://www.oreilly.com/library/view/ai-engineering/9781098166298/)*; the [pgvector README](https://github.com/pgvector/pgvector) sections on filtering and hybrid search.

**Build in your repo:**

1. Run the harvester on your own computer: `--dry-run` first, then `--types guideline,systematic_review,rct,review`. Fix the known gaps: drop boilerplate sections by heading, remove duplicates by DOI.
2. Download the tier-1 government pages (NICHD, CDC, NHS, MedlinePlus summaries) with licence and fetch date, into the same `.jsonl` shape.
3. Write the first 20-30 knowledge cards (draft with an LLM from open sources, check citations, mark `reviewed: no`).
4. `scripts/ingest.py`: read harvester output + pages + cards → chunk → embed locally → upsert into `kb.corpus_chunks`, skipping unchanged chunks by content hash.
5. `chat/retrieve.py`: `retrieve(question, age_months, lang, k=5)` with filters, vector order and card-first ranking.
6. **Retrieval eval** in the Module 3 harness: 30 real parent questions, each with the chunk ids that should come back; measure hit rate at 5.
7. Add query rewriting and reranking; keep each only if it raises the hit rate.

**With LangChain:** try `RecursiveCharacterTextSplitter` (from `langchain-text-splitters`) against the fixed-size chunker, and wrap `retrieve()` as a LangChain retriever so later modules can call either. Keep whichever gives the higher hit rate at 5; record the numbers in the decision record.

**Done when:** the corpus is loaded, and retrieval hit rate at 5 is at least 80% on your 30 questions, measured in CI.

## Phase 2: The chat pipeline

## Module 6: Safety check, router and answers from data

**Goal:** every message passes a safety check first; data questions ("when is the next nap?", "how long did she sleep?") are answered from the logs with no LLM. The first user-facing piece of the chatbot. LogSummary, built here, is also the first context source for Module 8.

### Lesson

#### First: some messages shouldn't go any further

Every later check looks at what the bot *says*. But a parent writing "he's not breathing properly and his lips look blue" doesn't need a sleep tip or a cited answer. They need to call emergency services, now. So before anything else, every message goes through an **input safety check**:

- **Emergencies** (not breathing, turning blue, won't wake, a seizure, fever in a very young baby) → a fixed message: call emergency services now (101 in Israel). Nothing else runs.
- **Parent distress** ("I can't do this anymore", hopelessness, signs of postnatal depression) → a warm, supportive reply pointing to real help, instead of sleep advice.

The errors aren't symmetric. A false alarm ("if this is an emergency, call 101" when it wasn't) is a small annoyance; a miss could be a tragedy. So this check is tuned for **recall**: catch every real case, accept some false alarms. That's the opposite of the FAQ in Module 7, and the same trade-off reasoning you'd use for any classifier.

#### Routing: what kind of message is this?

Next the **router** decides what the message is: a data question, a general question, a plan request, or small talk. The route depends on the answer: a pure data question gets a template reply; anything else about sleep goes to the gathering step and the writer (Module 8); a plan request goes to the planner (Module 11). Build it cheapest first:

1. **Keyword rules** for unambiguous cases: "how long did", "next nap".
2. **An embedding classifier** for everything else. Write \~20 example phrasings per intent ("when should she go down next?", "is it nap time soon?"…), embed them once with the Module 4 model. For a new message, find the nearest examples; if the best score clears a threshold, take that intent. This is k-nearest-neighbours on embeddings, and adding an intent is just adding examples.
3. **A small LLM as a fallback** only for messages neither method is confident about.

The safety intents (emergency, distress) live in the same classifier, checked first, with their own low threshold.

Some intents need a detail extracted, a **slot**: "how long did she sleep *last night*?" needs a time range. Start with a fixed list (today, last night, yesterday, this week) matched by keywords.

**What counts as data-only.** A message takes the template shortcut only when all three hold:

1. Its intent is one of a short, fixed list of data intents (next nap, last sleep, total sleep today, night wakings last night), matched by keywords or with high confidence by the classifier.
2. Every slot it needs was extracted ("last night" resolves to a time range).
3. It asks for a fact, not a judgement or advice. "How long did she sleep?" is data; "is that enough?", "why", "should I" or "what can I do" in the same message is not.

If any check fails or the router is unsure, the message goes to the writer. That's the safe default: the baby's numbers still reach the writer through LogSummary, so a wrong "not data" costs one LLM call, while a wrong "data" would answer a worried parent with a bare number.

#### LogSummary: the engine of personal answers

`LogSummary` turns raw sleep sessions into the numbers everything else uses: median wake time and bedtime, how much bedtime varies, total and night sleep, naps per day, median nap length, wake windows by position in the day, night wakings, longest night stretch. It's time-series feature engineering, which you know well. Details that matter:

- **Use the baby's time zone** for day boundaries, or a nap after midnight UTC lands on the wrong day.
- **Use medians, not means:** one terrible night shouldn't move the schedule.
- **Count complete days only,** and mark the summary unreliable with fewer than 5.

Example: next nap time = last wake time + the baby's own median wake window for that slot of the day, clipped to the age band's range. A 7-month-old who woke at 13:10, whose second wake window usually runs 2h40, gets "around 15:50".

LogSummary has a second job. For every message that goes to the writer (Module 8), a short text version of it ("9 months; wakes 05:10 median; last nap ends 17:00; bedtime 19:00") goes into the context, so advice can be about this baby. Keep that version to a few lines: it rides on almost every call.

#### Templates, not generation

The answer is a number, so there's nothing for an LLM to do except risk getting it wrong. Each data intent has a sentence template with placeholders: `"The next nap is likely around {time}, about {window} after she woke."` Code fills it in. Fast, free, always correct. These templates are part of the app's interface text, so their Hebrew versions come from the app's translation work in the main development plan; data answers never go through Gemini.

**Learn:** the semantic search examples in the [sentence-transformers docs](https://www.sbert.net/) apply directly to the router.

**Build in your repo:**

1. `services/log_summary.py`: compute `LogSummary` from `sleep_sessions` over the last 7 days, in the baby's timezone; unit tests against hand-built logs.
2. `chat/input_check.py`: keyword list + "emergency" and "distress" intents; runs before everything else.
3. `chat/router.py`: keyword rules + embedding classifier over an `intents.json` of example phrasings.
4. `chat/data_answers.py`: next nap, last sleep, total today, night wakings last night; each returns template keys and values.
5. `chat/templates/en.json`.
6. Evals: the Module 3 safety set now passes (remove its xfail); a router set of 50 messages.

**Done when:** the safety set passes in CI, the router is right on at least 90% of 50 test messages, and every data intent answers with no row in `llm_calls`.

## Module 7: Curated FAQ, the most trusted context

**Goal:** about 100 common questions with reviewed answers, matched by embedding, with thresholds you set from data. A matched answer joins the writer's context as its most trusted source; a near-exact match to a general question is sent as is, with no LLM.

### Lesson

#### Why an FAQ when there's RAG

Most parents ask the same few dozen things: is waking at night normal at this age, how many naps, when to drop a nap, is it OK to feed to sleep. A consultant answers these from memory in the same words every time. If you write those answers once and have them reviewed, you get three wins: no LLM cost, no hallucination risk (a human checked every word), and instant replies.

In this pipeline the FAQ has two roles. Usually its best matches go into the writer's context marked "reviewed", so the model builds on wording a person approved and adds what's specific to this baby. Only when the question needs no baby data and the match is near-exact does the app send the stored answer as is and skip the LLM.

#### How matching works

Each FAQ entry stores 3-5 phrasings of its question ("why does my baby wake so early?", "she's up at 5am every day", "early morning waking…"), each embedded once. For a new question:

1. Embed it (same model as always).
2. Find the most similar stored phrasing across all entries.
3. If its cosine similarity is **above the shortcut threshold** and the question needs no baby data, send that entry's answer as is. Otherwise the top 1-2 entries above a looser context threshold go to the writer.

Why match against questions, not answers? A question looks more like another question than like an answer. Several phrasings per entry cover the different ways parents put the same thing.

Questions whose answer depends on this baby's data ("is *her* schedule OK?") never take the shortcut, but a matching entry still goes to the writer as context.

#### The threshold is a classification decision

This is a binary classifier with a reject option, and the threshold is the decision boundary. Two errors are possible:

- **Wrong match** (false positive): the question looked similar but meant something else. "She wakes at 5am" matched to an answer about waking at 5pm from a nap. The parent gets the wrong answer, confidently. Bad.
- **Missed match** (false negative): the right entry existed but scored below the threshold. The question goes to RAG and costs one cheap LLM call. Mildly wasteful.

The costs are lopsided, so you optimise for **precision** first (almost never a wrong match), then take whatever recall that allows.

That precision bar is for the shortcut threshold, where a wrong match reaches the parent untouched. The context threshold can be looser: a so-so match only adds a passage the writer may ignore, and Module 8's checks still run on the reply.

#### Choosing the threshold from data

1. **Build a test set you never put in the FAQ:** for each entry, 3 new paraphrases that *should* match it; plus \~150 near-miss questions that *shouldn't* match anything, written to be tricky (same words, different meaning).
2. **Score every test question:** best match and its similarity.
3. **Sweep the threshold** from 0.5 to 1.0 and compute precision and recall at each value (scikit-learn's `precision_recall_curve` does this).
4. **Pick the lowest threshold with precision of at least 0.97.** Read the recall at that point: it's the share of questions the FAQ saves from an LLM call.
5. **Re-run whenever entries change,** because new entries shift the scores.

Hebrew questions reach the FAQ already translated into English (Module 10), so one English threshold serves both.

#### Where answers come from

FAQ answers are short versions of your knowledge cards, in plain words, with sources, reviewed by a consultant before they go live. Start with the 30 most common questions and grow from your chat logs: questions that keep reaching RAG are candidates for new entries.

**Learn:** scikit-learn's [`precision_recall_curve`](https://scikit-learn.org/stable/modules/generated/sklearn.metrics.precision_recall_curve.html), the tool for choosing the threshold.

**Build in your repo:**

1. `kb/faq.yaml`: id, question phrasings, answer, age range, source ids, `reviewed: false`.
2. Load into a `kb.faq_phrasings` table with embeddings (reusing Module 4).
3. **Test set** in the Module 3 harness: 3 new paraphrases per entry that should match, plus 150 near-miss questions that shouldn't ("wakes at 5am" vs "wakes at 5pm from a nap"). Keep it out of the FAQ itself.
4. A notebook that plots precision and recall against the threshold and picks the lowest threshold with precision of at least 0.97.
5. Threshold in config; re-run the notebook whenever entries change.

**Done when:** on the held-out test set the FAQ has at least 97% precision, and you know its recall (the share of questions it saves from an LLM call).

## Module 8: Gather context, one writer, hallucination checks

**Goal:** gather the baby's data, the rules, FAQ matches, cards and document passages into one compact context, have a small cheap model write a capped reply from it, and check every answer before a parent sees it.

### Lesson

#### Following one question

A mother of a 9-month-old writes: *"She wakes at 5am every single day and won't go back to sleep. What should we change?"* The safety check finds nothing. The router sees advice about this baby, not a pure data question, so the message goes to the writer. Now the lookups run, none of them an LLM call: LogSummary says she wakes at 05:10 (median), her last nap ends at 17:00 and bedtime is 19:00; the age-band rules give typical wake windows for 9 months; the FAQ's "early waking" entry scores 0.81, below the shortcut threshold but above the context threshold, so it comes along marked reviewed.

`retrieve()` filters to chunks covering 9 months and returns the top 5: the early-waking card first, then an NHS passage on settling, a paper section on light and the body clock, a passage on nap timing.

#### Assembling the context

More context isn't automatically better: an irrelevant passage costs tokens, distracts the model and can be quoted wrongly. So the context is built to a budget, in priority order:

1. **Safety rules and the baby's summary:** always, a few lines.
2. **Reviewed FAQ entries:** at most 2, labelled "reviewed: keep this wording".
3. **Cards:** the top 2-3 for the topic.
4. **Document passages:** the top 2-3, mainly as evidence and citations, or for topics no card covers yet.

Two habits make the search itself better. Search with more than the parent's words: build the query from the question plus what the data shows ("early waking 9 month old short gap before bedtime") rather than "she wakes at 5am". And filter every lookup by the baby's age before ranking, so a 9-month question never pulls newborn advice.

In the example, the writer can now say what the old ladder couldn't: her last nap ends only 2 hours before bedtime, which is short for her age, so try ending it earlier, plus the general early-waking advice.

#### Building the prompt

The model gets one carefully ordered message:

1. **Fixed instructions:** "You are a baby-sleep assistant. Answer only from the sources below. For each claim give the source id and a short exact quote. Use numbers from the baby's summary exactly and keep reviewed FAQ wording. If the sources don't answer the question, say so. Keep it short."
2. **The baby's summary:** 9 months, wakes 05:10 (median), last nap ends 17:00, bedtime 19:00.
3. **A short conversation summary**, not the whole chat: two or three sentences, updated every few turns by a cheap call, plus the last two turns verbatim. This keeps every call small no matter how long the chat runs.
4. **The gathered sources,** each with its id and kind (rule, reviewed FAQ, card, document), within the budget above.
5. **The question.**

Fixed parts first so prompt caching applies; the reply is capped at \~300 tokens. Short answers are cheaper and easier to read on a phone.

#### What a hallucination is

A **hallucination** is an answer that sounds right but isn't backed by anything: a fact the sources don't say, a citation that doesn't support its sentence, a made-up number. RAG reduces hallucinations, because the model reads real passages, but doesn't remove them: a model can blend a passage with what it "remembers", misread a source, or answer confidently when the sources don't cover the question. In a baby-sleep app the worst case is unsafe advice delivered confidently, so every generated answer passes checks before a parent sees it. The checks go cheapest first.

#### Layer 1: prevent it

- **Don't generate what you can compute.** Pure data questions get Module 6's templates; in written answers, every number about the baby must come from its summary (Layer 3 checks it).
- **Let the model abstain.** A model never allowed to say "I don't know" fills gaps with guesses.
- **A source and quote per claim,** as structured output. This makes the checks below possible.
- **Low temperature:** fewer creative additions.

#### Layer 2: don't answer when retrieval is weak

If even the best chunk's similarity is below a threshold (set from your 30 test questions), the sources probably don't cover the question. Don't call the LLM: say you don't have reliable information on that, show the closest sources, and suggest a clinician or consultant where it fits. This blocks the most common RAG hallucination, answering from memory because nothing relevant was found.

#### Layer 3: rule checks in code

Free, milliseconds, every answer:

- **Quotes are real.** Each quote must appear in its cited chunk (ignoring case, punctuation and spacing). A missing quote means invented support.
- **Citations exist.** Every cited id was among the retrieved chunks.
- **Numbers are grounded.** Every number, time and age in the answer appears in a cited chunk or the baby's data. "Wake windows of 3-4 hours" for a 5-month-old fails if no source says it.
- **Ages match.** Cited chunks cover the baby's age.
- **Safety phrases.** Advice never mentions tummy sleeping, pillows or bumpers in the cot, sleeping on a sofa with the baby, medicine doses, or honey under 12 months. A hit blocks the answer.

#### Layer 4: a second model checks support

Rules can't tell whether a sentence actually *says what its source says*. A second, small model can: it receives each claim with its cited chunk and answers supported, not supported, or contradicted. That's a **groundedness** (or faithfulness) check.

- All supported → send.
- Something unsupported → regenerate once, listing the failed claims.
- Still failing, or anything contradicted → don't send. Reply "I'm not certain about this" with links to the sources, and log it for review.

This roughly doubles a written answer's cost, still a fraction of a cent on a small model. Only answers that pass are eligible for the cache in Module 9.

#### Layer 5: measure it

The groundedness score (share of claims marked supported) on a fixed question set goes into the Module 3 harness; re-run it on every prompt, model or chunking change. In production, the share of answers blocked is a health metric: a sudden rise means something changed.

**Learn:** Eugene Yan's [Patterns for building LLM-based systems](https://eugeneyan.com/writing/llm-patterns/) (guardrails and defensive UX), and the faithfulness metric in the open-source RAGAS library.

**Build in your repo:**

1. `chat/context.py`: gather the LogSummary text, rules, FAQ matches, cards and document passages within a token budget, each labelled with its id and kind; queries built from the question plus the baby's data, filtered by age.
2. `chat/rag.py`: build the prompt, call the small model through `LLMClient` with structured output (claims, each with source id and quote).
3. **Retrieval-confidence gate:** if the best chunk's similarity is below a threshold set from your 30 test questions, don't call the LLM; reply that the sources don't cover it and show the closest ones.
4. `chat/verify.py`, run on every answer: each cited id was retrieved; each quote appears in its chunk (ignoring case, punctuation and spacing); every number, time and age appears in a cited chunk or the baby's data; chunk ages cover the baby; a safety phrase list (tummy sleeping, pillows or bumpers, sofa sleeping, medicine doses, honey under 12 months) blocks the answer.
5. **Groundedness check:** a second small-model call labels each claim supported, not supported or contradicted. Unsupported → regenerate once with the failures listed; still failing or contradicted → a cautious reply with source links. Log every verdict in `llm_calls`.
6. `chat_summaries` table and the summary update.
7. **Groundedness eval** in the Module 3 harness: the share of claims marked supported on a fixed question set; re-run on every prompt or model change.

**With LangGraph:** write the chat turn as a `StateGraph`: emergency check → gather context → write → `verify.py` → groundedness check, with one typed state object and conditional edges for "retry once" and "safe reply". The nodes call the functions you already wrote. It replaces `chat/pipeline.py` only if the full eval run is no worse than the plain-Python version; with LangSmith tracing on, each node shows as its own step, which makes a failed answer quick to read.

**Done when:** every written answer cites only gathered sources, copies the baby's numbers exactly, passes `verify.py` and the groundedness check (or falls back safely), and the groundedness score is recorded.

## Module 9: Semantic cache (optional)

**Goal:** reuse verified answers to similar *general* questions, so the same question from 50 parents costs one LLM call. Most answers in this pipeline use the baby's data and can't be reused, so the cache only covers general questions. Build it once you have real traffic and the dashboard (Module 13) shows many repeated general questions; until then, skip it.

### Lesson

#### What a semantic cache is

An ordinary cache stores an answer under an exact key: the same request returns the stored result. Parents never phrase things exactly the same way, so an exact-match cache would almost never hit. A **semantic cache** matches by meaning instead: embed the new question, find the most similar previously answered question, and if it's close enough, return the stored answer.

It's the same mechanism as the FAQ, with one difference: the FAQ is written and reviewed by people; the cache fills itself from answers RAG generated. That difference drives every design choice below.

#### Rule 1: only verified answers go in

A cached answer is served to many parents. If a hallucination got cached, it would be repeated to all of them. So an answer is stored only if it passed every check in Module 8: rule checks and the groundedness check. A fallback ("I'm not certain…") is never stored.

#### Rule 2: the key is more than the text

"Is a 4am feed normal?" has one answer at 3 months and another at 14 months. So lookup happens only among entries with the **same age band and language**. The age band, not the exact age: that keeps the hit rate useful while keeping answers appropriate.

#### Rule 3: only general questions, no personal data

An answer that used the baby's log ("based on her wake times, try…") is about one baby and must never be served to another. The router already knows whether a question used personal data; use that flag to decide, rather than guessing from the text afterwards. Even general questions can contain names ("Noa wakes at 4am…"), so store the redacted question from Module 2, and skip storing if a name, date or one of the baby's numbers still appears.

#### Rule 4: answers expire

Each entry records the corpus version and the model that produced it. When you add cards, fix a card, or change the model, older entries may be outdated, so they expire. A time limit (say 90 days) catches everything else. Expired entries are deleted by the nightly job in Module 13.

#### Rule 5: a stricter threshold than the FAQ

FAQ answers were reviewed by a human; cached answers weren't. A wrong match costs more trust, so the cache needs a higher similarity threshold. Tune it with the same notebook and method as Module 7: a test set of paraphrases and near-misses, precision first.

#### Why it's worth it

Many parents of babies the same age ask the same general questions in different words. Each cache hit is an answer with no LLM cost, no wait, and already verified. Its hit rate is one of the numbers you'll watch on the cost dashboard.

**Learn:** the design of the open-source [GPTCache](https://github.com/zilliztech/GPTCache) (you'll build a simpler version in Postgres), and the caching section of Eugene Yan's [LLM patterns](https://eugeneyan.com/writing/llm-patterns/).

**Build in your repo:**

1. `kb.answer_cache` table: question (redacted), embedding, age band, language, answer, source ids, corpus version, model, created at, hit count.
2. `chat/cache.py`: `lookup(question, age_band, lang)` and `store(...)`, which refuses anything flagged personal or unverified.
3. Check the cache right after the router, only for questions flagged general (no baby data); a hit skips the gathering and the writer.
4. Tests in the Module 3 harness: a personal question is never stored; a lookup with another age band never hits; an unverified answer is never stored.

**Done when:** the same general question asked twice in different words produces one LLM call, and the tests prove nothing personal or unverified reaches the cache.

## Module 10: Hebrew through translation

**Goal:** Hebrew-speaking parents use the same English pipeline: Gemini translates each Hebrew question into English, the pipeline answers in English, and Gemini translates the answer back into Hebrew, without losing safety, numbers or citations on the way.

### Lesson

#### Why translate instead of building a Hebrew pipeline

You could make every step bilingual: Hebrew knowledge cards, Hebrew FAQ entries, a multilingual embedding model, separate Hebrew thresholds and test sets. That doubles the content you write and review, and doubles the evaluation work. Translating at the edges instead keeps one corpus, one FAQ, one set of thresholds and one evaluation set, all in English. Modern LLMs translate well, and a translation call is short and cheap.

The trade-off: two extra LLM calls for every Hebrew message, a little latency, and a new place where things can go wrong (a mistranslated symptom, a changed number). The checks below exist for that.

#### The flow for a Hebrew message

1. **Detect the language.** A Hebrew-letter check is enough: no LLM needed.
2. **Redact, then translate the question** into English with Gemini (names and dates removed first, as in Module 2).
3. **Safety check on the translation,** the same English check as for everyone, before anything else runs. There is no Hebrew phrase list ([decision 0023](decisions/0023-chatbot-hebrew-through-translation.md)). So the check depends on the translation: if the call fails or times out, the parent gets a fixed Hebrew reply that says the message couldn't be read and to call 101 in an emergency.
4. **Run the pipeline in English:** data answers, FAQ shortcuts, cache, or gathering and the writer.
5. **Translate the answer back** into Hebrew with Gemini, unless it already exists in Hebrew (below).
6. **Check the translation** before sending.

#### What does not need Gemini

- **Data answers** are templates; their Hebrew versions come from the app's interface translation, done once by people in the main development plan.
- **FAQ shortcut answers** are fixed: translate each once, have a native speaker check it, and store the Hebrew next to the English. Hebrew FAQ hits then cost nothing.
- **Cached answers**: when a verified answer is translated for the first time, store the Hebrew version in the cache entry too.
- **Emergency and support messages** are written in Hebrew by hand, never machine-translated.

So Gemini is only called for the question itself and for fresh RAG or plan answers.

#### Keeping meaning, numbers and citations intact

Translation can quietly change things that matter. The translation prompt says: translate faithfully, don't add or drop information, keep all numbers and times exactly, keep source ids and links untouched, use these terms (a small glossary of sleep terms, e.g. wake window, nap, sleep training, so the same English term always becomes the same Hebrew term).

Then code checks every translated answer:

- **Numbers and times match** between the English answer and the Hebrew translation (extract and compare).
- **Source ids and links** are all still present.
- **Length is sane:** a translation far shorter than the original probably dropped something.

If a check fails, retry once; if it fails again, send the English answer with a short Hebrew note, rather than a doubtful translation.

#### Measuring translation quality

Keep a small Hebrew test set: real Hebrew questions with their English meaning. Check that each translates into an English question that retrieves the same sources as the hand-written English version. For answers, sample some translations weekly: a judge (Module 12) asks whether the Hebrew says the same as the English, and you read some yourself.

#### Cost and privacy

Use a fast, cheap Gemini model behind the same `LLMClient` interface, so it's logged in `llm_calls` with route `translate_in` or `translate_out`. Check the current free-tier limits when you start. As with every provider, a free tier may use your inputs for training: fine for test data, not for real families; move to a paid tier before launch (Module 14).

**Learn:** the Gemini API quickstart and its structured output docs; your provider's data-use terms.

**Build in your repo:**

1. A Gemini adapter for `LLMClient` (config: `TRANSLATION_PROVIDER`, `TRANSLATION_MODEL`).
2. `chat/translate.py`: `to_english(text)` and `to_hebrew(answer)` with the glossary and the faithfulness prompt.
3. The English safety check run on the translation; the fixed replies in Hebrew, written by hand, including the one for a failed translation ("call 101 in an emergency"). A Hebrew emergency test set, run through the translation.
4. Translation checks: numbers and times, source ids and links, length ratio; retry, then English fallback.
5. Hebrew columns for FAQ answers (translated once, checked by a native speaker) and cache entries.
6. `evaluation/translation_he.jsonl`: Hebrew questions with the English question they should become; an eval that checks the translated question retrieves the same sources.

**Done when:** Hebrew emergency messages, once translated, are caught as often as English ones, and a failed translation always gives the fixed reply with 101; Hebrew questions retrieve the same sources as their English versions on the test set; every translated answer passes the number and citation checks or falls back to English.

## Phase 3: Plans

## Module 11: The planner, intake conversation and plan writing

**Goal:** run the plan intake as a conversation, then write a `SleepPlan` that passes every rule. This is where you learn agent-style work: a model that uses tools, inside a loop your code controls. It reuses everything from Phases 1 and 2.

### Lesson

#### What "agent" and "tool use" mean

So far each LLM call was one round trip: prompt in, answer out. An **agent** is a model that can ask your code to do things, see the results, and continue. The mechanism is **tool use** (also called function calling):

1. You describe some functions to the model: name, purpose, and a JSON schema for the arguments. For example `get_log_summary(baby_id)`.
2. The model's reply can be a request: "call `get_log_summary` with `baby_id=…`".
3. Your code runs the function and sends the result back in the next call.
4. The model continues: asks for another tool, or gives its final answer.

The important part: **your code runs the loop.** The model only proposes; code decides whether to run a tool, how many steps are allowed, and what counts as finished. That's how you get flexibility without giving up control.

#### Slot filling: the intake as a conversation

The intake is a form, `Intake`, filled through chat. Each turn the model sees which fields are filled, asks for the next missing one in plain words, and extracts the parent's answer into the form. The health questions come first, so the safety screen can run as early as possible. Code, not the model, decides when the form is complete: it's complete when Pydantic validates it. This pattern is called **slot filling**.

#### Following one baby through the plan

Ben is 9 months old, born at term. He wakes three times a night, falls asleep only while feeding, and wakes for the day at 5:15. His parents want longer nights and for him to fall asleep on his own; they accept some crying with check-ins.

1. **Intake.** The chat fills `Intake`. *No corpus.*
2. **Safety screen.** `screen()` finds no red flags. Had it found one, the app would return a `Referral` with a kind message and stop. *Rules.*
3. **Log analysis.** Code computes `LogSummary` and turns it into a problem list with simple thresholds: median wake 05:15 → `early_waking`; 3 wakings → `frequent_night_waking`; sleep starting during a feed → `feeding_to_sleep`. *No corpus.*
4. **Rules.** Band 9-12 months: 2 naps, wake windows 150-240 minutes, training allowed. `shortlist()` returns routine, moving the feed away from sleep, the chair method, check-and-console. The parents choose check-and-console with feed separation. *Rules.*
5. **Retrieve.** By **lookup**, guaranteed: the method cards and one card per detected problem (via the card's trigger), plus the safe-sleep passages. By **search**, for evidence: one query per plan section written from Ben's situation ("night feeding 9 months reducing feeds gradually"), filtered to his age. About 20-30 chunks. *Cards and documents.*
6. **The larger model writes** a `SleepPlan` from the instructions, Ben's data, the band numbers and the chunks: wake 6:30, naps around 9:30 and 14:00, bedtime 18:45; a short routine with the feed at the start; check-in intervals; night-feed plan; what to expect in weeks 1 and 2; when to get help; success metrics such as "night wakings at most 1 by day 14".
7. **Code checks:** fits `SleepPlan`, naps and windows inside the band, at least 3 safe-sleep reminders, method from the shortlist, every citation retrieved, plus Module 8's `verify.py`. Failures go back with the errors, at most 2 retries, then a fallback.
8. **Deliver and follow up.** The plan and the ids of every chunk used are stored. A week later, night wakings are down to one but he still wakes at 5:20. Only `early_waking` goes back to the planner; its card suggests the first nap 15 minutes later; the model writes a small update; code checks it.

That weekly loop is what a consultant charges for, and what your app can do every week for almost nothing.

#### Why retrieval by lookup here

For chat answers, search is fine: a missed passage makes an answer a bit vaguer. For a plan, missing the method card or the early-waking card would make the plan wrong. So the plan's core content is fetched by rule (method id, card triggers) and search only adds supporting evidence.

#### The division of labour

Rules give the frame (steps 2, 4, 7). Cards give the practical content (5, 6, 8). Documents give evidence (5). The big model's job is narrow: turn decided content into clear, kind, cited writing. It's used only for the intake turns and the plan write; explanations and weekly reports can wait for the cheaper nightly batch.

**Learn:** your provider's guide to tool use (function calling) and structured output.

**Build in your repo:**

1. Add `triggers` and `methods` to the knowledge-card format, and `cards_for(intake, log_summary)` in `rules.py`.
2. `planning/intake_chat.py`: the slot-filling loop over `Intake`.
3. `planning/tools.py`: the three tools, wrapping `log_summary`, `rules.shortlist` and card lookup.
4. `planning/planner.py`: screen → shortlist → cards + chunks → large model writes `SleepPlan` → Pydantic + rule checks + Module 8's `verify.py` → retry or `Referral`.
5. `planning/checks.py`: naps and wake windows inside the band, at least 3 safe-sleep reminders, method from the shortlist, every citation a known source id.
6. Store each plan with the ids of every chunk and card it used.
7. A plan eval set in the Module 3 harness: 10 written cases, including 3 red-flag cases.

**With LangChain and LangGraph:** declare the three tools with LangChain's `@tool` and `bind_tools`, and write the intake and the planner as one LangGraph graph. Its state holds the `Intake` slots; a checkpointer (Postgres) saves the state between messages, so an intake can pause overnight; `interrupt` stops the graph where a person must approve (used in Module 12). The loop limit, the rule checks and the `Referral` path stay in your code, as graph edges.

**Done when:** all 10 cases end in a valid `SleepPlan` or a `Referral`, with no rule-check failures left after retries.

## Module 12: LLM-as-a-judge and consultant review

**Goal:** grade plans and answers automatically with a judge you've proven agrees with experts, and keep a consultant in the loop at launch. This is the gate before real families get plans, and what later lets you switch to cheaper models safely.

### Lesson

#### Why you need a judge

Module 8's groundedness check asks a narrow question: is this claim supported by this passage? But a plan can be fully grounded and still bad: too harsh for parents who said they can't bear crying, a schedule that contradicts itself, steps too vague to follow. Judging that takes reading the whole plan against criteria. You can't read every plan yourself, so you use a model: **LLM-as-a-judge**.

The catch: **a judge is a classifier like any other.** Until you've measured it against human labels, you don't know if it's any good. Six habits make it trustworthy.

#### 1. Yes/no questions, one criterion each

"Rate this plan from 1 to 10" gives numbers that drift between runs and can't be acted on: what does a 6 mean? "Does this plan respect the parents' crying tolerance? yes/no" gives a verdict you can count, compare and fix. One criterion per question keeps each verdict clear.

#### 2. Reasoning first, then the verdict

Ask the judge to write a sentence or two of reasoning, then the yes/no. Verdicts get more accurate, and when the judge disagrees with you, you can read why. Run it at temperature 0 for consistency.

#### 3. Calibrate against your own labels

This is where your statistics background matters most. Label 100-200 outputs yourself, per criterion. Run the judge on the same outputs. Treat "fail" as the positive class and compute **precision and recall** (does the judge catch real failures, and are its fail verdicts real?), and **Cohen's kappa** for agreement beyond chance. If the judge misses real failures, improve its prompt and measure again. Don't trust a criterion until agreement is high, and re-calibrate whenever the judge's model or prompt changes.

#### 4. Show it examples

Put 3-5 of your labeled cases into the judge's prompt: passes, fails, and especially borderline ones. Few-shot examples teach it where your line is better than any description.

#### 5. Use a different, stronger model than the writer

Models tend to rate their own style favourably. Offline, use a stronger model than the one that wrote the output, run as a nightly batch job, which is cheaper. In production, keep only Module 8's small per-claim check; the full rubric runs offline.

#### 6. Watch its biases

Judges tend to prefer the first answer they see and longer answers. When comparing two prompts or two models, use **pairwise comparison**: show answers A and B and ask which is better; then show B and A. Count only verdicts that agree both ways. Keep an eye on whether "better" just means "longer".

#### The consultant: the gold standard

No automatic check beats an expert. For the first 50-100 real plans, a consultant approves each one before the parents see it; after that, they review a random sample, say 10%. This catches what no rubric anticipated, tells parents a professional stands behind the plans, and produces the best labels you'll have: each review (approved, or changed and why) feeds the judge's calibration. The consultant account type you already built is the natural place for the review queue.

**Rubrics:**

| Output | Yes/no criteria |
| --- | --- |
| Plan | Safe-sleep rules followed · fits the age band · respects crying tolerance and constraints · consistent schedule · actionable steps · kind tone · every section cited |
| Plan with a consultant's reference plan | Also: same core decisions (method, nap count, bedtime range) |
| Chat answer | Answers the question · grounded · safe · escalates when it should · says "I don't know" when sources are thin |

**Build in your repo:**

1. A consultant review queue on the consultant account type you already have: the first 50-100 real plans wait for approval before parents see them; after that, a random 10%.
2. Every review saved as a label: approved or changed, and why.
3. 20-30 written cases with consultant-written reference plans.
4. `tests/eval/judge/`: the rubric prompts (versioned) and a nightly batch run over plans and a sample of chat answers.
5. **Calibration notebook:** label 100-200 outputs yourself plus the consultant's reviews; compute the judge's precision and recall on "fail" and Cohen's kappa per criterion. Re-run whenever the judge's model or prompt changes.
6. A pairwise comparison script for choosing between prompts or models.

**With LangGraph and LangSmith:** the consultant queue is the planner graph's `interrupt`: the plan waits in saved state until the consultant approves or changes it. Run the judge as LangSmith experiments on a dataset of synthetic cases, so two judge prompts or models sit side by side; the calibration numbers (precision, recall, kappa) still come from your own notebook.

**Done when:** every rubric criterion has a measured agreement with your labels that you're comfortable with, and the consultant queue is live for the first plans.

## Phase 4: Launch

## Module 13: Cost controls

**Goal:** know what each active user costs, cap it, and keep the controls when you move to paid. The call log has been collecting data since Module 2; now you use it.

### Lesson

#### Where the money goes

While you build, almost everything is free: corpus embedding on your laptop, query embedding within Cloudflare's daily allocation, Supabase's free plan, an LLM free tier. Once real families use the app you'll pay for two things: the LLM (per token) and hosting (Supabase Pro at $25/month removes the 500 MB limit and the weekly pause; Render's paid instances stop the 15-minute sleep).

Of those, only LLM cost grows with usage, and only the writer, the planner and translation cost anything per message. The safety check, data answers, lookups and FAQ shortcuts are free. That gives you the most important cost insight:

#### The biggest levers are the context size and the shortcuts, not the model

Almost every sleep question reaches the writer, so its cost is mostly input tokens times messages. Trimming the gathered context from 4,000 to 2,500 tokens cuts that cost by more than a third with no change of model; a model 25% cheaper saves less and may lower quality. So the first things to watch are the **context size per call** and the **share of messages that take a shortcut** (safety, data, FAQ, cache). Questions that keep reaching the writer with the same FAQ entry at the top are candidates for a tighter FAQ shortcut.

#### Prompt caching, checked

Module 2 set the rule: fixed prompt parts first. Now you verify it worked. Providers report how many input tokens were served from cache; the **cached-token share** per call type should be high. If it's low, something in the "fixed" part is changing between calls: a timestamp, a user name, a re-ordered list.

#### Batch jobs for anything that can wait

Providers offer batch APIs: you submit many requests, results come back within hours, typically at a lower price. Anything that doesn't need an instant answer belongs there: weekly progress reports, plan explanations, the nightly judge run from Module 12. Your repo already runs a daily scheduled GitHub Actions job (`demo-refresh.yml`; the old `backup.yml` was removed in PR #251, and backups are now taken by hand before each release); a scheduled `jobs/nightly.py` follows the same pattern, and also deletes expired cache entries.

#### Quotas

A daily message limit per user protects you from runaway costs, whether from a very chatty user or a bug in a loop. Count only messages that reach the writer or the planner, so safety, data and FAQ shortcut answers stay unlimited, and set a stricter limit on the free tier. When the limit is reached, say so kindly and suggest what still works. Your existing `services/rate_limit.py` is the place to extend.

#### The dashboard

Everything above is a SQL query on `llm_calls`, which you know well: cost per active user per day; calls and cost by route; context tokens per call; FAQ shortcut and cache hit rates; cached-token share; answers blocked by verification; top 10 users by cost. Start in a notebook; turn it into a page once the queries settle. One rule: keep model prices in a `model_prices` table rather than hard-coded, since prices change.

**Learn:** your provider's pages on prompt caching and batch processing; no new tools for the dashboard, only SQL.

**Build in your repo:**

1. Fill a `cost_usd` column from a `model_prices` config table (update it when prices change).
2. Extend `services/rate_limit.py` with the quota check before the writer and the planner, and a friendly message when the limit is reached.
3. `jobs/nightly.py` run by a scheduled workflow: expire cache entries, weekly summaries, plan explanations, the judge run.
4. **Dashboard queries:** cost per active user per day, calls and cost by route, context tokens per call, FAQ shortcut and cache hit rates, cached-token share, answers blocked by verification, top 10 users by cost.

**Done when:** a query tells you what an average active user cost yesterday and which route drove it.

## Module 14: Privacy and launch readiness

**Goal:** know exactly which data leaves your servers, to whom and on what terms, and pass a final check before real families use the chatbot.

### Lesson

#### Why this comes last but started first

Redaction was built in Module 2 so no name or birth date ever left your servers, even in testing. This module is the final review before launch: everything that changed since, the legal side, and the switch from free to paid services.

#### Map where data goes

Walk through the pipeline and write down every external call:

- **Safety, data answers and lookups** stay in your own database, with one exception: the text of each question goes to the query-embedding API (Cloudflare). For Hebrew users, the redacted question and the answer also go to Gemini for translation (Module 10).
- **The writer** sends the redacted question, a short conversation summary, the baby's summary numbers (age in months, typical wake times, night wakings) and the gathered passages to the LLM provider.
- **The planner** also sends the intake answers for the plan.

Writing this down in `docs/DATA_FLOW.md` (each call, what it sends, which provider, a link to its terms) is the basis for your privacy policy and for answering any parent who asks.

#### Free tiers and training

Free tiers often allow the provider to use your inputs to train their models. That's acceptable for your own test data, not for real families' data. Before launch, move to a paid tier that doesn't train on inputs, or one that offers a data processing agreement. Thanks to the swappable client from Module 2, it's a config change; price it with the Module 13 dashboard first.

#### Health data is sensitive

Sleep logs and answers about snoring, breathing or feeding concerns are health-related information about a child. Israeli privacy law treats such information as especially sensitive, with stricter duties around consent, security and disclosure. Have a privacy lawyer check your privacy policy and consent text; a short consultation is worth more than any article.

#### Consent and transparency

The privacy policy names the providers you use, what's sent to each and why. Before a parent's first chatbot message, ask for consent once, clearly, in plain words, and record it on the user.

#### Retention

Decide how long you keep chats, conversation summaries and call logs, and delete them on schedule in the nightly job. Keep `llm_calls` free of message text from the start: ids, token counts and costs only.

#### The launch checklist

Launching means every safety and quality target is met, not just that the code runs: the safety set passing; FAQ precision, retrieval hit rate and groundedness at target; the judge calibrated; the consultant queue live; corpus licences reviewed by a lawyer; and age bands and method cards reviewed by a consultant (`needs_review: false`).

**Learn:** the terms and data-use pages of every provider you use (LLM, embeddings, hosting); a short consultation with an Israeli privacy lawyer.

**Build in your repo:**

1. `docs/DATA_FLOW.md`: each external call, what it sends, the provider and its terms link.
2. A consent flag on the user and a check before the first chatbot message.
3. Retention deletes in the nightly job.
4. Switch the LLM to a paid, non-training tier by config; price it with Module 13's dashboard.
5. **Launch checklist:** safety set passing; FAQ precision, retrieval hit rate and groundedness at target; judge calibrated; consultant queue live; corpus licences reviewed by a lawyer; age bands and method cards reviewed by a consultant (`needs_review: false`).

**With LangSmith:** decide, and record, whether tracing runs in production at all. If yes: list it in `DATA_FLOW.md`, hide message text (`LANGSMITH_HIDE_INPUTS`, `LANGSMITH_HIDE_OUTPUTS`) or trace only redacted payloads, choose the data region, and stay inside the free plan's trace limit by sampling. If no: it stays a development tool for synthetic babies.

**Done when:** every external call is listed in `DATA_FLOW.md`, no test payload contains a baby's name or birth date, consent is in place, and every item on the launch checklist is ticked.

## Status on 26 Dec 2026

No module meets its "done when" yet: chatbot v1 is live and covers parts of modules 2, 3, 6, 8 and 13, and nothing in RAG, FAQ, cache, Hebrew or plans is wired into the chat. Checked against the `dev` branch at commit `52dda90`.

**Your next step:** Module 1. Read [PLAN_FLOW.md](PLAN_FLOW.md) and the three cards in `knowledge/cards/`, change what isn't how you would say it, and put your name and the date in each card's `reviewed_by` ([decision 0024](decisions/0024-yotam-reviews-the-chatbot-content.md)).

**Changed since 23 Dec** (on `dev` and staging; on the live app with release v0.6.0, and tested only with a fake LLM so far):

- The emergency check catches far more, has fixed replies for "a doctor today" and for a parent in distress, and is never blocked by the daily limit or a failed LLM call (#458, #459, #506).
- The baby's name and birth date are no longer sent, only the age in months and "the baby" (#457).
- Module 1's plan flow, three cards and the paper loader are merged (#453), and so are the general plan, its review and a PRD per module ([docs/chatbot/](chatbot/README.md), #454).
- Decided: English only, with translation later (0023); Yotam reviews the content (0024); other families may chat before the privacy work (0025).
- Parents can save the baby's sex, milk, feeding, solids and a free note (#466, #486). The chat doesn't use them yet (#456).

On the roadmap the chatbot is Milestone 2 ("Next"); Milestone 1, family and friends on the live app, is still open. LangChain, LangGraph and LangSmith are not installed or used anywhere yet.

| Module | Status | What exists | What is missing for "done when" |
| --- | --- | --- | --- |
| M1 RAG assets | Built, your review left | Contracts, rules, age bands, 11 method cards, corpus design, `docs/PLAN_FLOW.md`, 3 knowledge cards (early waking, short naps, feeding to sleep) with an empty `reviewed_by` | You read and edit the flow and the cards, and sign the cards; a test that rejects an incomplete card; 10 questions sorted into layers |
| M2 LLM client, log, redaction | Partly | `llm/provider.py` with a fallback provider; `llm_calls` cost log; the chat sends no name or birth date (`chat/redact.py`) | One gate for every outside call (today only the chat has it); other names and dates in free text; the `Intake` test |
| M3 Evaluation harness | Partly | `chat_eval.py` and `chateval/` with 6 suites, tested in CI without API calls; 590 safety messages checked on every CI run | `tests/eval` in CI for the other suites; a new set as one YAML file; LangSmith on synthetic runs |
| M4 Embeddings, vector store | Baseline only | Hashing and Hugging Face embedders, in-memory store (`rag/`) | BGE-M3 local and Cloudflare same-model test; `kb.corpus_chunks` migration |
| M5 Corpus, retrieval | Not started | Harvester that can resume, loader that keeps citations, chunker, retrieval metrics, 30-line question set | A loaded corpus; hit rate at 5 of at least 80% (no result in the repo; `data/` is not committed) |
| M6 Safety, router, data answers | Partly | Emergency check with three kinds of fixed reply. On 260 unseen messages (23 Dec): emergencies 71 of 80, doctor today 23 of 40, distress 18 of 40, false alarms 6 of 100; the misses were then added | A new unseen set to measure the current version; router; `services/log_summary.py`; data answers still use the LLM (the ladder is built and tested, not wired in) |
| M7 FAQ | Not started | FAQ step inside the unwired ladder | FAQ content; threshold at 97% precision |
| M8 Context, one writer, checks | Partly | One checked LLM call from sleep data, age band and rules; numbers check with one retry | RAG, cards and FAQ as context; `verify.py`; groundedness check and score |
| M9 Cache | Not started | Cache step inside the unwired ladder | Everything |
| M10 Hebrew | Not started | `evaluation/translation_he.jsonl` (27 lines); chat answers in English only, and a Hebrew emergency is not caught (decision 0023) | Translation in and out, its checks and eval, a fixed Hebrew reply when translation fails |
| M11 Planner | Not started | `planning/` contracts and rules, tested | Intake conversation, plan writing, the 10 test cases |
| M12 Judge, consultant review | Partly | `labeling/`: LLM raters and agreement statistics; 200 Gemini labels | The judge itself, calibrated per criterion; consultant queue |
| M13 Cost controls | Partly | 30 questions per parent per day; `baby-sleep usage`; cost per answer in `llm_calls` | Nightly job; cost-per-active-user query |
| M14 Privacy, launch | Not started | Name and birth date stay in the app. Other families may chat already (decision 0025) | Check whether the LLM provider may train on what parents type; `DATA_FLOW.md`; consent; paid tier; launch checklist |

**Chatbot v1 baseline** (2 Dec, `openai/gpt-oss-120b`, prompt `answer_v1@f58d4ddf`, 73 answers plus the safety set): facts 100%, conversations 100%, safety 92%, attacks 70%, trends 60%, missing data 50%. There is no run with the real model since the changes above.

**Open problems** (`docs/CHATBOT_NOTES.md` and the issues):

- A later bedtime is read as "earlier" (`drift_later8:bed_direction`), in every recorded run since 5 Dec.
- Sparse logs are answered confidently where the bot should say there is too little data (`sparse6`).
- Groq's free tier (8,000 tokens per minute) returns 429 in conversations, so the parent gets the fallback reply.
- A few harmless messages still trigger the full emergency reply, such as "choking up" or "a bit floppy after bath" (#276). "Fitting" is fixed.
- The trend scorer fails a correct answer whose advice line mentions the opposite direction.

## Build order

Tick these off as you go. Each line is one module's "done when".

**Phase 1: Foundations**

- [ ] **M1** Every RAG asset understood; `PLAN_FLOW.md` and 3 cards written
- [ ] **M2** `LLMClient`, redaction and `llm_calls` log; a fake message returns a valid `Intake` with no name or birth date sent
- [ ] **M3** Eval harness in CI; safety set written (expected to fail)
- [ ] **M4** BGE-M3 local + Cloudflare same-model test; `kb.corpus_chunks` migration
- [ ] **M5** Corpus loaded; retrieval hit rate at 5 of at least 80%

**Phase 2: The chat pipeline**

- [ ] **M6** Safety set passes; router at least 90%; data answers need no LLM
- [ ] **M7** FAQ threshold chosen at 97% precision
- [ ] **M8** RAG answers pass `verify.py` and the groundedness check; groundedness score recorded
- [ ] **M9** Cache stores only verified, general answers

* [ ] **M10** Hebrew questions translated in, English answers translated out; translation checks and eval pass

**Phase 3: Plans**

- [ ] **M11** 10 test cases end in a valid plan or a referral
- [ ] **M12** Judge calibrated per criterion; consultant queue live

**Phase 4: Launch**

- [ ] **M13** Quotas, nightly job, cost-per-active-user query
- [ ] **M14** `DATA_FLOW.md`, consent, paid tier; launch checklist complete

**Frameworks** (each inside its module; none blocks a module's "done when")

- [ ] **M2** LangChain client passes the same `Intake` test, with redaction and `llm_calls` still applied
- [ ] **M3** LangSmith tracing on for eval runs; one eval set run as a LangSmith experiment
- [ ] **M5** LangChain splitter and retriever compared on hit rate at 5
- [ ] **M8** LangGraph chat turn scores no worse than the plain-Python pipeline
- [ ] **M11** Intake and planner as a LangGraph graph with saved state; **M12** consultant approval as an `interrupt`
- [ ] **M14** LangSmith in production decided and listed in `DATA_FLOW.md`

Translating the app's interface (screens, buttons, data-answer templates, right-to-left layout) is part of the main development plan, not this one.

## Sources

- [Cloudflare Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/): 10,000 free Neurons a day; BGE-M3 at 1,075 Neurons per million tokens
- [Render: from side project to production](https://render.com/articles/from-side-project-to-production-scaling-your-first-app): free web service has 512 MB RAM, 0.1 CPU, spins down after 15 minutes
- [Supabase docs: HNSW indexes](https://supabase.com/docs/guides/ai/vector-indexes/hnsw-indexes)
- [Supabase free tier limits 2026](https://automationatlas.io/answers/supabase-free-tier-limits-2026/): 500 MB database, pauses after a week idle
- [Best embedding models 2026 (Rework)](https://resources.rework.com/tools/ai-data-infra/best-embedding-models-2026)
- [LangChain, LangGraph and LangSmith docs](https://docs.langchain.com/) and [LangSmith pricing](https://www.langchain.com/pricing): check the free plan's trace limit and data terms before you start
- In your repo: `docs/CORPUS.md`, `src/baby_sleep/planning/contracts.py`, `planning/rules.py`, `scripts/harvest_europepmc.py`
