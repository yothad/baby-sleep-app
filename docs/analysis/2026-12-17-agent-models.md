# Which model and reasoning effort should each agent use?

For #190 (its **Done when** of 17 Dec 2026). Run on 17 Dec 2026. Follows [the token comparison of the two nights](2026-12-17-token-usage-new-vs-old-rules.md) (#302) and uses its data.

## Decision (Yotam, 17 Dec 2026)

Recorded on [#190](https://github.com/yothad/baby-sleep-app/issues/190#issuecomment-7818351828) and applied in PR #343. Yotam departed from the recommendations below in three places:

- **Spec and analyst run on Fable 5.2**, not Sonnet or Opus. Fable is included in Yotam's plan, so it brings no extra charge. Spec is a small share of a night, and both produce documents he reads directly.
- **Release runs on Opus 5.5**, not Sonnet, because Sonnet would save only about 1% of a week.
- **Reviewer and security-privacy try `effort: high`** for about three nights, to be compared with the nights before.

The rest follows this analysis:
- developer on Opus 5.5;
- QA on Sonnet 5.5 at medium effort;
- the orchestrator unchanged until the test in §9;
- no role for Haiku.

## Question

None of the seven agent files in `.claude/agents/` sets `model:` or `effort:`, so every agent runs on whatever model the session that launches it happens to use. Yotam asked (#190, 17 Dec) for a recommended model and reasoning effort per agent, based on the measured token use and not a guess:

- for spec, developer, QA, security-privacy, reviewer, release, analyst, and the orchestrator that runs `/agent-cycle`;
- for each change, what it would save and what the risk is;
- starting idea: the strongest model for developer, reviewer and security-privacy; Sonnet for spec, QA and release; test the orchestrator before switching it.

This document is the analysis. The change itself (the frontmatter lines) is a separate `docs(agents): …` PR by the developer, which Yotam merges.

## Data

| Source | What | How much |
|---|---|---|
| [`messages.csv`](2026-12-17-token-usage-new-vs-old-rules/messages.csv) (#302) | one row per API message: night, role, task label, agent run, input / cache-read / cache-write tokens | 663 messages, 2 nights (15→16 and 16→17 Dec), 27 runs (2 orchestrator, 25 agent runs) |
| [`night_totals.csv`](2026-12-17-token-usage-new-vs-old-rules/night_totals.csv) (#302) | exact totals per night, including output, thinking and the list-price cost the run log records | 2 rows |
| The first comment on #190 | role shares for 5–8 Dec (developer 39%, QA 29%, orchestrator 15%, reviewer 14%, release 2%) | quoted as they are, not recomputed |
| [`review_rounds.csv`](2026-12-17-agent-models/review_rounds.csv) (new, from GitHub REST) | per PR merged into `dev`: review rounds, "changes requested" seen, failed QA re-tests | 123 merged PRs (3–17 Dec), 96 with a recorded review |
| [`qa_issues_by_day.csv`](2026-12-17-agent-models/qa_issues_by_day.csv) (new, from GitHub REST) | issues labelled `found-by:qa` per UTC day | 99 issues, 11 days |
| Claude Code's documentation and Anthropic's pricing page, read on 17 Dec 2026 | which `model:` and `effort:` values the agent frontmatter accepts; list prices | links in the Method section |

Counts only. No transcript text, prompts, family data or secrets are in the CSVs, the script or this document. To classify a GitHub comment the script reads its first line (for example "Review: approve") and saves only the count.

**Left out, and why:**
- **Newer nights from #303.** None are recorded yet (#303 is not merged), so the two nights are all there is.
- **Release and analyst.** Neither ran on these two nights. Release has only the 2% share of 5–8 Dec; the analyst has no measurement at all.
- **Output and thinking tokens per role.** The log has them only as a night total. The Method section says how they are estimated.
- **Production data.** Not needed, not used. No sleep numbers appear here, so nothing from `docs/SLEEP_METRICS.md` applies.

## Method

1. **Find the model the two nights ran on.** The CSVs don't name it. The run log's list cost does, if one price list reproduces it. The script prices each night's exact totals with the list prices of Opus 5.5, Sonnet 5.5 and Fable 5.2 ([pricing page](https://platform.claude.com/docs/en/about-claude/pricing)), with cache writes at the 5-minute price, at the 1-hour price, and mixed.
2. **Tokens per role.** Sum input, cache-read and cache-write tokens per night and role, per run, and per kind of run (the kind comes from the task label: nightly QA pass or re-test, first build or round 2, first review or re-review).
3. **List cost per role.** The input side is exact. The night's output tokens are shared out between the roles in two ways, and both are shown as a range:
   - by each role's number of API messages (every message produces output);
   - by each role's cache-write tokens (new text entering a context).
4. **One change at a time.** Reprice one role on another model, keeping its token counts the same, and express the difference as a share of the night's list cost. Then three combinations.
5. **Effort.** No run compared effort levels, so the effect can't be measured. The script shows how much of the cost is output and thinking (the part effort acts on directly) and what a doubling of a role's output would cost, as an illustration.
6. **Risk baselines.** Review rounds per merged PR and failed QA re-tests, from PR reviews and comments; QA-found issues per day. A reviewer's verdict is a PR review, or a comment whose first line starts with "Review"; the developer's replies ("Review round 2 fixes") are excluded, and two verdicts within 3 minutes count once.
7. **What the frontmatter accepts.** Read from Claude Code's documentation: [Subagents, "Supported frontmatter fields", "Choose a model", "Choose an effort level"](https://code.claude.com/docs/en/sub-agents) and [Model configuration, "Adjust effort level"](https://code.claude.com/docs/en/model-config).

**Choices not made:** no weighting of the two nights (each is shown on its own); no extrapolation to a monthly figure; no estimate of how many tokens a different model would use for the same task, because there is nothing to base it on.

## Results

### 1. Both nights ran on Opus 5.5

| | 15→16 Dec | 16→17 Dec |
|---|---:|---:|
| List cost in the run log | $16.25 | $13.94 |
| Opus 5.5 prices, orchestrator's cache writes at the 1-hour price, agents' at 5 minutes | **$16.25** | **$13.94** |
| Opus 5.5, all cache writes at 5 minutes / all at 1 hour | $14.87 / $18.63 | $13.22 / $16.13 |
| Sonnet 5.5, same mix | $8.13 | $6.97 |
| Fable 5.2, same mix | $28.54 | $23.73 |

Opus 5.5 prices reproduce the logged cost to the cent on both nights, with the main session writing to the 1-hour cache and the agents to the 5-minute cache. So **the baseline is Opus 5.5 for the orchestrator and every agent**. This is an inference from the cost, not a field in the log, but two exact matches leave little room.

The list prices used (USD per million tokens):

| Model (alias) | Input | Cache write 5 min | Cache write 1 h | Cache read | Output |
|---|---:|---:|---:|---:|---:|
| Fable 5.2 (`fable`) | 8 | 10 | 16 | 0.20 | 40 |
| Opus 5.5 (`opus`) | 4 | 5 | 8 | 0.20 | 20 |
| Sonnet 5.5 (`sonnet`) | 2 | 2.50 | 4 | 0.10 | 10 |

Two things follow. Sonnet 5.5 is exactly half of Opus 5.5 on every line, so moving a role to Sonnet saves half of that role's list cost if it uses the same tokens. Fable 5.2 is double Opus 5.5 on everything except cache reads.

### 2. Tokens per agent, per night and per run

Input-side tokens (input + cache read + cache write; 99% of all tokens).

**15→16 Dec** (night: 21.08 M input side)

| Role | Runs | Messages | Input | Cache read | Cache write | Total | Share of night | Per run | Biggest prompt |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| orchestrator | 1 | 33 | 65 | 4.35 M | 0.46 M | 4.81 M | 22.8% | 4.81 M | 382,502 |
| developer | 5 | 126 | 252 | 7.65 M | 0.37 M | 8.01 M | 38.0% | 1.60 M | 157,951 |
| qa | 2 | 77 | 156 | 4.73 M | 0.17 M | 4.90 M | 23.2% | 2.45 M | 119,003 |
| reviewer | 6 | 90 | 180 | 2.71 M | 0.26 M | 2.97 M | 14.1% | 0.49 M | 69,708 |
| spec, security-privacy | no run | | | | | | | | |
| not placed in a role | | | | | | 0.39 M | 1.8% | | |

**16→17 Dec** (night: 21.69 M input side)

| Role | Runs | Messages | Input | Cache read | Cache write | Total | Share of night | Per run | Biggest prompt |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| orchestrator | 1 | 18 | 39 | 4.08 M | 0.24 M | 4.32 M | 19.9% | 4.32 M | 268,116 |
| developer | 4 | 118 | 240 | 7.31 M | 0.28 M | 7.59 M | 35.0% | 1.90 M | 127,761 |
| qa | 2 | 96 | 192 | 5.22 M | 0.17 M | 5.39 M | 24.8% | 2.69 M | 100,243 |
| reviewer | 4 | 63 | 126 | 2.21 M | 0.16 M | 2.37 M | 10.9% | 0.59 M | 67,880 |
| spec | 1 | 27 | 54 | 1.50 M | 0.08 M | 1.58 M | 7.3% | 1.58 M | 77,930 |
| security-privacy | 1 | 15 | 30 | 0.40 M | 0.04 M | 0.44 M | 2.0% | 0.44 M | 44,671 |

The shares are close to the 5–8 Dec ones quoted in #190 (developer 39%, QA 29%, orchestrator 15%, reviewer 14%, release 2%): the developer is still the largest, QA second. The orchestrator's share is higher now (20–23% against 15%). "Biggest prompt" is the largest single request; all are far below the 1 M context window of Opus 5.5 and Sonnet 5.5, so context size does not rule out any model.

**Per kind of run, both nights together:**

| Kind of run | Runs | Mean | Min | Max | Messages per run |
|---|---:|---:|---:|---:|---:|
| orchestrator (one cycle) | 2 | 4.56 M | 4.32 M | 4.81 M | 26 |
| QA nightly pass | 2 | 3.85 M | 3.70 M | 4.00 M | 52 |
| QA re-test of PRs | 2 | 1.30 M | 0.90 M | 1.69 M | 35 |
| developer build | 5 | 2.52 M | 0.34 M | 4.59 M | 35 |
| developer round 2 | 4 | 0.76 M | 0.29 M | 1.70 M | 18 |
| reviewer first review | 6 | 0.70 M | 0.20 M | 1.06 M | 18 |
| reviewer re-review | 4 | 0.29 M | 0.13 M | 0.61 M | 11 |
| spec check (3 issues) | 1 | 1.58 M | | | 27 |
| security-privacy review (2 PRs) | 1 | 0.44 M | | | 15 |

One extra review round (developer round 2 plus a re-review) costs about 1.05 M tokens on average, about 5% of a night. That is the unit the risks below are measured in.

### 3. List cost per agent

![Each role's share of a night: tokens vs list cost](2026-12-17-agent-models/share_by_role.png)

The chart shows each role's share of tokens next to its share of list cost (mean of the nights it ran; the cost bar is the middle of the range below).

| Role | 15→16 Dec: input side | with output | share of the night's cost | 16→17 Dec: input side | with output | share of the night's cost |
|---|---:|---:|---:|---:|---:|---:|
| orchestrator | $4.54 | $5.01–6.24 | 30.8–38.4% | $2.72 | $2.95–3.76 | 21.1–27.0% |
| developer | $3.37 | $4.73–5.16 | 29.1–31.8% | $2.86 | $4.08–4.34 | 29.3–31.2% |
| qa | $1.77 | $2.39–2.87 | 14.7–17.6% | $1.89 | $2.63–3.10 | 18.9–22.2% |
| reviewer | $1.84 | $2.80–3.12 | 17.2–19.2% | $1.24 | $1.93–2.03 | 13.9–14.6% |
| spec | | | | $0.69 | $1.03 | 7.4% |
| security-privacy | | | | $0.30 | $0.49–0.50 | 3.5–3.6% |
| not placed | | $0.09 | | | $0.00 | |

- **The orchestrator costs more than its token share.** It is 20–23% of the tokens but 21–38% of the list cost, because its cache writes are billed at the 1-hour price ($8 against $5) and it writes a lot: 0.46 M and 0.24 M tokens. On 15→16 Dec its first message alone wrote 335,572 tokens, the context the session carried into the night.
- **QA costs less than its token share** (24% of tokens, 15–22% of cost): it mostly re-reads a long context, and cache reads are the cheapest tokens.
- Output is 28.5% and 30.3% of the two nights' list cost ($4.63 and $4.23), so the way it is shared out matters. The two ways of sharing it differ by at most 8 points (the orchestrator on 15→16 Dec).

### 4. One change at a time

![One change at a time](2026-12-17-agent-models/change_by_role.png)

Change in the night's list cost if one role moved off Opus 5.5 and used the same number of tokens. Minus is a saving.

| Role | → Sonnet 5.5, 15→16 Dec | → Sonnet 5.5, 16→17 Dec | → Fable 5.2, 15→16 Dec | → Fable 5.2, 16→17 Dec |
|---|---:|---:|---:|---:|
| orchestrator | −19.2 to −15.4% | −13.5 to −10.6% | +25.5 to +33.1% | +15.3 to +21.1% |
| developer | −15.9 to −14.6% | −15.6 to −14.6% | +19.7 to +22.3% | +18.8 to +20.7% |
| qa | −8.8 to −7.3% | −11.1 to −9.4% | +8.9 to +11.8% | +11.4 to +14.7% |
| reviewer | −9.6 to −8.6% | −7.3 to −6.9% | +13.9 to +15.8% | +10.7 to +11.4% |
| spec | no run | −3.7% | no run | +5.2% |
| security-privacy | no run | −1.8% | no run | +3.0% |

In dollars at list price, per night: QA → Sonnet saves $1.19–1.55; spec → Sonnet $0.51–0.52; the orchestrator → Sonnet $1.47–3.12; developer → Fable adds $2.62–3.63; reviewer → Fable adds $1.49–2.58; security-privacy → Fable adds $0.41–0.42.

**The token count of a night does not change when a model changes**, as far as this data can say: the same 21–22 M tokens are read, by a cheaper or dearer model. So "saving as a share of a night's tokens" is the share of tokens that moves to the cheaper model (next table), and the saving itself only exists in price, or in whatever weight the usage limit gives each model (see "What it doesn't show").

### 5. Combinations

| Scenario | Tokens on another model | 15→16 Dec: $16.25 becomes | 16→17 Dec: $13.94 becomes |
|---|---:|---:|---:|
| **A.** The starting idea, reading "strongest" as Fable 5.2: developer, reviewer, security-privacy on Fable; spec, QA on Sonnet | 75–80% | $20.27–21.26 (**+24.8 to +30.9%**) | $16.40–17.00 (**+17.6 to +21.9%**) |
| **B.** Recommended: developer, reviewer, security-privacy stay on Opus 5.5; spec, QA on Sonnet | 23–32% | $14.82–15.06 (**−8.8 to −7.3%**) | $11.88–12.11 (**−14.8 to −13.1%**) |
| **C.** B plus the orchestrator on Sonnet, only after the test in section 8 | 46–52% | $11.69–12.55 (**−28.0 to −22.8%**) | $10.00–10.63 (**−28.3 to −23.7%**) |

Release is in none of these, because it didn't run. With the 2% token share of 5–8 Dec, moving it to Sonnet would save about 1% of a week's cost.

**Where the numbers argue against the starting idea:**
- **"Strongest" is the question.** The agents already run on Opus 5.5. If "strongest" means Fable 5.2, the starting idea is not a saving: it raises the night's list cost by 18–31%, because the three roles it upgrades are 48–52% of the tokens and Fable's output and cache writes cost double.
- **The largest single saving is the orchestrator**, not any agent (11–19%), which the starting idea rightly leaves for a test.
- **The developer on Sonnet would save the most among the agents (about 15%)**, but it is the role whose mistakes cost rounds: three extra review rounds a night (3 × about 5% of the night's tokens) would use up the saving.
- **Spec, QA and release on Sonnet: the numbers agree with the starting idea.** QA is the cheapest place to save a meaningful amount (7–11%).

### 6. Effort

| | 15→16 Dec | 16→17 Dec |
|---|---:|---:|
| Output tokens (share of list cost) | 231,712 (28.5%) | 211,489 (30.3%) |
| of which thinking | 62,908 = 27.1% of output | 57,814 = 27.3% of output |
| Thinking, share of list cost | 7.7% | 8.3% |

Effort changes how much the model thinks and writes, and how many steps it takes. Thinking is about 8% of a night's list cost, so even switching all thinking off would save at most that directly; the indirect effect (more or fewer tool calls, more or fewer review rounds) can't be estimated from these nights. **The effort level the two nights ran at is not in the log.** If no one set it, it was `medium`, the default of Opus 5.5.

What a higher effort could cost, as an illustration only (if it doubled the role's output, at Opus 5.5 prices; half that on Sonnet 5.5):

| Role | 15→16 Dec | 16→17 Dec |
|---|---:|---:|
| developer | +8.4 to +11.0% of the night | +8.8 to +10.6% |
| qa | +3.8 to +6.7% | +5.3 to +8.6% |
| reviewer | +5.9 to +7.9% | +5.0 to +5.7% |
| security-privacy | no run | +1.4% |

So raising effort is not free: `high` on the reviewer could cost about as much as QA on Sonnet saves. With no measurement of what it buys, this analysis does not recommend raising or lowering any agent's effort (recommendation below).

### 7. Review rounds and QA: the baselines for the risks

| PRs merged into `dev`, by when they were opened | PRs with a review | Mean rounds | More than one round | Rounds: PRs | A failed QA re-test |
|---|---:|---:|---:|---|---:|
| 5–8 Dec | 60 | 1.78 | 35 (58.3%) | 1: 25, 2: 28, 3: 3, 4: 3, 5: 1 | 14 (23.3%) |
| 9–16 Dec, before #292's rules | 34 | 1.71 | 16 (47.1%) | 1: 18, 2: 10, 3: 4, 4: 2 | 6 (17.6%) |
| since 16 Dec 23:42 UTC (new rules) | 2 | 2.00 | 2 (100%) | 2: 2 | 0 |
| all | 96 | 1.76 | 53 (55.2%) | 1: 43, 2: 40, 3: 7, 4: 5, 5: 1 | 20 (20.8%) |

All of this was produced on the models the sessions ran on (Opus 5.5 on the two measured nights). **About 1.7 rounds per PR, about half the PRs needing a second round, and about one PR in five failing a QA re-test** is the level to compare against after any change. 27 of the 123 merged PRs have no recorded review (Yotam's own PRs, release PRs, early ones). A count above 3 means a reviewer came back after Yotam's answers or a rebase; the rule is 3 rounds per hand-over. #190's own count for 5–8 Dec (34 of 50 PRs with more than one pass) used the transcripts and a different definition, so it differs.

Issues labelled `found-by:qa`, by UTC day created: 3 Dec 16, 5 Dec 7, 6 Dec 10, 7 Dec 35, 9 Dec 6, 10 Dec 2, 11 Dec 4, 14 Dec 2, 15 Dec 12, 16 Dec 4, 17 Dec 1 (99 in all). It swings between 1 and 35 a day with what QA was pointed at, so a drop after moving QA to Sonnet would need several nights to stand out.

### 8. Recommendation per agent

**What the frontmatter accepts** (Claude Code documentation, read 17 Dec 2026; this session runs Claude Code 2.1.351):
- **`model:`** takes an alias (`sonnet`, `opus`, `haiku`, `fable`), a full model ID (the documentation's examples: `claude-opus-5-5`, `claude-sonnet-5`), or `inherit`. Left out, the agent runs on the model of the conversation that starts it. On the Anthropic API the aliases now mean Opus 5.5, Sonnet 5.5, Haiku 5.5 and Fable 5.2, and they move when a new version comes out.
- **`effort:`** can be set per agent: `low`, `medium`, `high`, `xhigh` or `max` (all five exist on Opus 5.5, Sonnet 5.5 and Fable 5.2). It overrides the session's level while the agent runs. Left out, an agent on the session's model runs at the session's level; an agent on a *different* model does not get the session's level, and the documentation says to set `effort` to choose it.
- **Thinking** can't be set per agent: agents inherit the session's setting.
- **Order of precedence for the model:** a `model` the orchestrator passes when it starts the agent, then the frontmatter, then the `CLAUDE_CODE_SUBAGENT_MODEL` variable, then the session's model. `.claude/commands/agent-cycle.md` passes none today, and it should stay that way or the frontmatter is ignored.
- **The orchestrator is not an agent file.** It is the main session, so its model is the session's model (`/model`, `--model`, or the scheduled task's setting), not something the rules PR can set in `.claude/agents/`.
- `claude plugin validate .claude/agents` checks that the frontmatter parses.

| Agent | Now | Recommended `model:` | Recommended `effort:` | Saving per night at list price (estimate) | Risk, and what would show it is real |
|---|---|---|---|---|---|
| developer | session's model (Opus 5.5 on the measured nights) | `opus` | none (keeps the session's level, as today) | 0 against the measured nights. Protects against +19–22% when a cycle is started from a Fable session | None against today. Not Sonnet: its 15% saving is used up by 3 extra rounds a night |
| reviewer | same | `opus` | none | 0; protects against +11–16% | None against today |
| security-privacy | same | `opus` | none | 0; protects against +3% | None against today |
| qa | same | `sonnet` | `medium`, written out | **−7 to −11%** ($1.19–1.55) | Missed bugs; a PR passed that should have failed. Signs: PRs with a failed QA re-test fall well below 1 in 5 while the reviewer or Yotam finds more after "QA: passed"; `found-by:qa` issues per nightly pass stay near zero for a week; `found-by:yotam` bugs rise |
| spec | same | `sonnet` | `medium`, written out | **−3.7%** ($0.51–0.52; one night) | A vague **Done when**, so the wrong thing is built. Signs: more "Needs your OK" questions that the spec check should have asked; mean rounds per PR above about 1.7; developer builds growing beyond the 2.5 M mean |
| release | same | `sonnet` | `medium`, written out | about −1% of a week (from the 2% share of 5–8 Dec; not measured here) | A missed problem in the post-release check, or a wrong tidy-up. Its tidy-up PRs still go through QA and the reviewer, and Yotam merges the release PR. Signs: tidy-up PRs needing more rounds; a production problem the check reported as OK |
| analyst | same | `opus` | none | not measured (no run on these nights) | None against today. Kept on Opus because Yotam reads its numbers directly and it runs rarely |
| orchestrator | the session's model | **no change yet**; test Sonnet first | none | **−11 to −19%** if the test passes ($1.47–3.12) | It picks the work, applies the merge conditions and writes the report: a mistake costs more than tokens. See the test below |

Why `opus` is written out for four agents when they already run on Opus: without it they follow the launching session. A cycle or a single agent started from a session on Fable 5.2 runs everything on Fable. That is not hypothetical: the analyst run that wrote this document ran on Fable 5.2. `analyst.md` sets no model, so that came from the session that launched it. Scenario A's numbers are what that costs if it happens on a nightly cycle.

Why `medium` is written out for the three Sonnet agents: on a model other than the session's, the session's effort level does not apply, so the level should be stated. `medium` is Sonnet 5.5's default, so this changes nothing; it only makes the level visible and stable.

**B is the recommendation: about 7–15% less list cost per night (23–32% of the night's tokens move to Sonnet), with the risk limited to spec and QA.**

### 9. How to test the orchestrator before switching it

Do it after the agents' `model:` lines are merged. From then on the session's model changes only the orchestrator, so the test isolates it.

1. **What to run.** Nightly cycles alternating the session model: Opus 5.5 one night, Sonnet 5.5 the next, at least three nights each, with #303 recording each night's totals. Change nothing else in those nights. If a quicker first look is wanted, one on-demand `/agent-cycle` from a session started with `/model sonnet` on an ordinary queue.
2. **What to compare, Sonnet nights against Opus nights:**
   - **Rule-following, checked from the cycle report and GitHub:** the task picked is the one the order rules give (bug, feature, chore in turn; current milestone; priorities); the steps ran in order (spec, build, QA, security review where flagged, review); nothing with "Needs your OK" was merged; the limit of 2 waiting PRs held; labels are right; the report has every section. One clear rule breach on a Sonnet night is enough to stop.
   - **Orchestrator tokens** per night and per PR worked on (baseline: 4.32–4.81 M a night, 18–33 messages), and its list cost.
   - **Downstream effect:** review rounds per PR (baseline about 1.7) and the size of developer builds, because a thinner hand-over to an agent shows up there.
   - **Yotam's corrections:** how often he has to correct the report or redo a step.
3. **Decision rule.** Switch if there is no rule breach in three Sonnet nights and rounds per PR and agent tokens per PR are not visibly worse. Otherwise stay on Opus 5.5.

A cheaper thing to look at first, with no model change: the orchestrator's cost is driven by cache writes at the 1-hour price and by the context the long-lived session carries into each night (335,572 tokens written by its first message on 15→16 Dec). A cycle that starts from a fresh session would not pay for that. This is an observation from the data, not something tested here.

## What it doesn't show

- **Two nights only**, both on Opus 5.5, with different work each night. The ranges above are the spread between two nights and two ways of sharing out output, not confidence intervals.
- **No run on another model was measured.** Every saving assumes the role uses the same number of tokens on Sonnet 5.5 (or Fable 5.2) as on Opus 5.5. A weaker model may take more steps or cause more rounds; a stronger one may take fewer. Because Sonnet is half price on every line, a role would have to use twice the tokens to cancel its saving.
- **Output and thinking per role are not logged**, only night totals, and output is 28–30% of the list cost. The per-role prices are therefore rough: within the ranges shown, at best.
- **Release and analyst have no data** in these nights, and spec and security-privacy have one run each.
- **List price is not what Yotam pays.** The cycles run on a subscription with a usage limit. How that limit weighs a Sonnet token against an Opus or Fable token is not in the documentation read for this analysis, so the list-price percentages may not be the percentages by which the limit is used up. The token count of a night does not change at all.
- **Fable and money.** Claude Code's documentation says Fable usage can bill to usage credits instead of the plan's included limits, depending on the plan and seat, and that a non-interactive run bills without asking. Whether that applies to Yotam's plan can't be seen from here. If it does, putting any agent on `fable` would break the no-money rule (DEVELOPMENT.md §1 rule 8).
- **The baseline model is inferred** from the logged cost, not read from the log.
- **The effort level of the two nights is unknown**, and no effect of effort was measured.
- **The review-round count is from first lines of comments**, whose wording varies between PRs. It may miss a verdict written in an unusual way, or count a reviewer's follow-up note as a round.
- **Aliases move.** `opus` and `sonnet` mean Opus 5.5 and Sonnet 5.5 today. When they move to a new version, the prices and the behaviour change without any edit to the repo.

## Answer

- **The agents already run on Opus 5.5** (the logged cost matches its price list to the cent on both nights).
- **Recommended:** `model: opus` for developer, reviewer, security-privacy and analyst (written out, so they stop following the launching session); `model: sonnet` with `effort: medium` for spec, QA and release; no `effort:` on the Opus agents; the orchestrator unchanged until it is tested.
- **Saving:** about **7–15% of a night's list cost** (QA 7–11%, spec 3.7%, release about 1% of a week). The orchestrator on Sonnet would add 11–19% if it passes the test, for about 23–28% together.
- **Against the starting idea:** if "strongest" means Fable 5.2 for developer, reviewer and security-privacy, the night costs **18–31% more**, not less, and Fable may bill usage credits.
- **Risk:** missed bugs from QA and weaker specs. The baselines to watch are about 1.7 review rounds per PR, about half the PRs needing a second round, and one PR in five failing a QA re-test.

**Still open:**
- (a) Which model "strongest" means, and whether Fable is free on Yotam's plan (his call).
- (b) The effort level the nightly sessions run at, and whether `high` on the reviewer buys anything: needs nights that compare it.
- (c) The orchestrator test (section 9), after the rules PR.
- (d) Measuring the change itself: nights run after the rules PR is merged, recorded by #303.

## How to rerun it

No database is involved. The tables and both charts come from the CSVs:

```
cd docs/analysis/2026-12-17-agent-models
uv run --with matplotlib python agent_models.py
```

To also re-read the review rounds and QA issue counts from GitHub (read-only `gh api` calls; the counts grow as PRs merge):

```
uv run --with matplotlib python agent_models.py --fetch
```

The two token CSVs are #302's; its document says how they were collected. The prices are constants at the top of `agent_models.py`, copied from the pricing page on 17 Dec 2026.
