# Token use: the new agent rules vs the old ones (one night each)

Part of #291 (follow-up to #190). Run on 17 Dec 2026. Tokens only. One list-price figure appears where marked, because the run log records it.

## Question

PR #292 (merged 16 Dec) made two changes to the nightly cycle:

1. It launches the repo's own agent types instead of general-purpose agents. #190 estimated this would save about 28%.
2. The developer checks its own work against the reviewer's and QA's checklists before handing over. #190 estimated about 9%.

PR #287 added the analyst agent, and the cycle now also runs a spec check and a security & privacy review. The night of 16 to 17 Dec was the first cycle under these rules.

Yotam asked: **how many tokens did this night use compared with nights under the old rules, which should have cost more?** Because the amount of work changes from night to night, the comparison is also normalised per PR and per stage of a PR.

## Data

| Night | Rules | Run (UTC) | What it did |
|---|---|---|---|
| 15 → 16 Dec | old | 23:42 → 00:48 | QA pass; built #287 (for #284), #289 (for #13) and #288 (for #118); reviewed those three and #290; round 2 on #287 and #289; QA re-test of #288 and #289 |
| 16 → 17 Dec | new | 23:42 → 00:20 | QA pass; spec check of #270, #291 and #155; built #298 (for #270) and #300 (for #155); QA re-test, security review, review, and round 2 on both |

**Source.** Each scheduled cycle runs in a cloud session, and the session's event log can be read through the Claude Code session tools, even from another session. Two kinds of record are used. Only counts are copied: no prompts, transcript text or file contents.

- **Running totals (exact).** At the end of each turn, Claude Code logs its running token totals for the session: input, output, cache read, cache write, thinking, and a list-price cost. They include every subagent. A night's total is the running total at the end of the night's turn minus the running total of the last turn before it. That is `night_totals.csv`.
- **Per message (input side only).** Each API message is logged with its input, cache-read and cache-write counts. A subagent's messages also carry the agent type and the task label the orchestrator gave it, for example "Review PR #300". That is `messages.csv` (663 messages). **Output and thinking tokens per message are not in this log**: only the night totals have them. So the split by role and by PR below uses input-side tokens (input + cache read + cache write). Those are 99% of all tokens on both nights.

**Check that the two sources agree.**
- New night: the per-message sums equal the running-total difference exactly (cache read 20,721,724; cache write 969,587; input 681).
- Old night: the messages account for 98.1% of cache reads and 99.97% of cache writes. That leaves 382,501 cache-read tokens and 3,590 input tokens that no message carries, probably small background calls. They are in the night total but in no role or PR.

**Not covered.**
- The other old-rules nights could not be read one by one; section 5 explains why and gives an upper bound from the sessions' running totals instead.
- The 5–8 Dec numbers quoted from #190 come from that issue's summary comment. They were not recomputed here.

## Method

1. Find the last turn that ended before each cycle started (23:42 UTC) and the turn that ended the cycle. On both nights the whole cycle ran as one turn.
2. Night total = running total at the end minus running total at the start (`night_totals.csv`).
3. For every assistant message inside the night's window, keep one row per message ID. Some messages are logged once per content block with the same counts, so repeats are dropped. Record the role (`orchestrator` for the main session) and the task label.
4. Map task labels to a PR and a stage. The map is in `compare.py`:
   - **build:** the developer's first build;
   - **review 1:** the first review;
   - **round 2:** the developer's fixes after review plus the re-review.

   QA runs, the spec check, the security review and the orchestrator work across PRs, so they are counted as shared work and not split between PRs.

## Results

### 1. Night totals (exact)

| | Old rules, 15 → 16 Dec | New rules, 16 → 17 Dec | Change |
|---|---:|---:|---:|
| All tokens | 21.31 M | 21.90 M | **+2.8%** |
| Cache read | 19.82 M | 20.72 M | +4.5% |
| Cache write | 1.25 M | 0.97 M | −22.5% |
| Output | 231,712 | 211,489 | −8.7% |
| of which thinking | 62,908 | 57,814 | −8.1% |
| Input (uncached) | 4,243 | 681 | |
| List-price cost, as the run log records it (not a bill) | $16.25 | $13.94 | −14% |
| Run length | 66 min | 38 min | |

**The new-rules night used about the same number of tokens as the old-rules night.** It cost about 14% less at list price, because it wrote less to the cache and produced less output, and those are priced well above cache reads.

### 2. Normalised by the work done

| | Old | New |
|---|---:|---:|
| PRs worked on (built, reviewed or fixed) | 4 (#287, #288, #289, #290) | 2 (#298, #300) |
| PRs built | 3 | 2 |
| Review rounds (first reviews + re-reviews) | 6 | 4 |
| **Tokens per PR worked on** | **5.3 M** | **11.0 M** |
| Tokens per PR built | 7.1 M | 11.0 M |
| Tokens per review round | 3.6 M | 5.5 M |

**Per PR, the new night used about twice as many tokens.** It did fewer, bigger PRs and added two fixed steps (section 4). With one night on each side and very different PRs, these ratios are mostly about the mix of work, not the rules.

### 3. Per role

![Tokens per agent role](2026-12-17-token-usage-new-vs-old-rules/tokens_by_role.png)

| Role | Old: input-side tokens (agent runs) | New: input-side tokens (agent runs) |
|---|---:|---:|
| orchestrator | 4.81 M (1) | 4.32 M (1) |
| spec | none | 1.58 M (1) |
| developer | 8.01 M (5) | 7.59 M (4) |
| qa | 4.90 M (2) | 5.39 M (2) |
| security-privacy | none | 0.44 M (1) |
| reviewer | 2.97 M (6) | 2.37 M (4) |

**The old night already used the repo's agent types.** Its run log lists `developer` 5, `qa` 2 and `reviewer` 6, with no general-purpose agents. So the first rule of #292 (agent types, about 28% in #190) was already in practice by 15 Dec, and these two nights cannot measure it. Its baseline is the 5–8 Dec period in #190: 1,695 M tokens over 50 PRs, **about 34 M per PR**, mostly general-purpose agents. Both nights here are far below that: 5.3 M and 11.0 M per PR. But the #190 total also counts daytime work in the same session, and was not recomputed, so treat that drop as a direction, not a measurement.

### 4. Per PR and stage

![Tokens per PR by stage](2026-12-17-token-usage-new-vs-old-rules/tokens_by_pr_stage.png)

| PR | Rules | Build | Review 1 | Round 2 | Total | Round 2 share |
|---|---|---:|---:|---:|---:|---:|
| #287 rules docs | old | 4.08 M | 0.95 M | 0.92 M | 5.95 M | 15% |
| #289 email clash | old | 1.22 M | 0.68 M | 2.31 M | 4.21 M | 55% |
| #288 flaky test | old | 0.34 M | 0.28 M | none | 0.61 M | 0% |
| #290 docs (review only) | old | not this night | 0.20 M | none | 0.20 M | |
| #298 setup docs | new | 2.36 M | 1.06 M | 0.48 M | 3.90 M | 12% |
| #300 double save | new | 4.59 M | 1.00 M | 0.47 M | 6.07 M | 8% |

Shared work, not split between PRs:

| | Old | New |
|---|---:|---:|
| Orchestrator | 4.81 M | 4.32 M |
| Nightly QA pass | 4.00 M | 3.70 M |
| QA re-test of the night's PRs | 0.90 M | 1.69 M |
| Spec check (new step) | none | 1.58 M |
| Security & privacy review (new step) | none | 0.44 M |

What this shows:
- **Round 2 was much cheaper under the new rules.** Among PRs that needed a second round, it cost 0.47 M per PR on the new night against 1.62 M on the old night (−71%). As a share of all PR work that night, it fell from 29% to 10%. That is what the developer self-check is meant to do. The reviewers' round-1 comments were smaller, so the fixes and re-reviews were short.
- **The self-check did not remove round 2.** Both new PRs still needed one. Round 1 of the review itself cost slightly more (about 1.0 M per PR, against 0.28–0.95 M).
- **The new fixed steps cost about 2.0 M a night.** That is the spec check (1.58 M) plus the security review (0.44 M), 9% of the night. This is about what the round-2 saving brought back, which is why the night total hardly moved.

### 5. A longer old-rules baseline: what can and can't be read

Yotam asked (17 Dec) to read the other old-rules nights the same way. **That isn't feasible with the session tools.** The event log can only be read 100 raw events at a time, backward from the newest, with no way to jump to a date. Most raw events are stream and progress records, so one page covers 2 to 10 minutes of a busy cycle. An attempt on 17 Dec covered 1.5 hours of 15 Dec in 8 pages. Reaching 10 Dec would take several hundred more calls for the nightly session, and over a thousand for the earlier session.

What can be read cheaply is each session's running total up to a point. That gives an upper bound:

| Period | What ran | All tokens | Per nightly cycle |
|---|---|---:|---:|
| Nightly session, 10 Dec 21:23 → 15 Dec 18:58 UTC | 5 nightly cycles (11–15 Dec; 12 and 13 Dec held back for Actions minutes), plus daytime work in the same session such as the v0.3.0 release on 15 Dec | 118.1 M (cache read 112.5 M, cache write 4.7 M, output 0.89 M) | **at most 23.6 M** (daytime work included) |
| Earlier "Agent cycle" session, 5 → 15 Dec | about 5 nightly cycles plus most daytime work with Yotam | 2,480 M (cache read 2,401 M, cache write 67.7 M, output 11.3 M) | can't be separated |
| 15 → 16 Dec night (section 1) | old rules | 21.3 M | 21.3 M |
| 16 → 17 Dec night (section 1) | new rules | 21.9 M | 21.9 M |

So the old-rules nights in the nightly session averaged at most 23.6 M tokens, and probably less, since that figure includes daytime work. Both nights measured here fall in the same range. Nothing suggests that 15–16 Dec was an unusually cheap night that hides a saving. Nightly costs only start to become comparable once each cycle records its own totals (#303).

## What it doesn't show

- **One night on each side** for the detailed comparison; the other old-rules nights only give an upper bound (section 5). The PRs differ in size and kind: #300 is a database-locking change with Postgres race tests, while #288 is a one-line test fix. Night-to-night variation is likely larger than the effect being measured. None of the percentages above is a measured saving with an error bar.
- **The agent-type rule isn't tested here**, because the old night already followed it (section 3).
- **Output and thinking per role and per PR are unknown.** Only the night totals have them. They are about 1% of tokens but a much larger share of list price.
- **Old night: 1.9% of cache reads can't be placed** in a role or PR (Data, "Check").
- **Task-to-PR mapping is by label.** QA re-tests covered two PRs at once and are counted as shared work.

## Answer

- **Per night, the new rules did not use fewer tokens.** 21.9 M against 21.3 M (+3%), though 14% less at list price.
- **Per PR, the new night used about twice as many tokens** (11.0 M against 5.3 M), because it did 2 PRs instead of 4 and added the spec and security steps.
- **The developer self-check shows up where expected.** Round-2 work fell by about 70% per PR that needed one. The new spec and security steps used about the same amount the self-check saved.
- **The large saving from agent types happened before 15 Dec.** It is visible only against #190's 5–8 Dec numbers: about 34 M per PR then, against 5–11 M now, a rough comparison.

**Still open:**
- (a) A per-night baseline for 5–15 Dec can't be read from the session log at a reasonable cost (section 5). Only the upper bound is available.
- (b) #303 has each cycle record its own night totals (Yotam's decision, 17 Dec). Once a week or two of nights are logged, repeat this comparison on several nights per side instead of one.

## How to rerun it

The tables and charts come from the two CSVs:

```
cd docs/analysis/2026-12-17-token-usage-new-vs-old-rules
uv run --with matplotlib python compare.py
```

Collecting the CSVs again needs a Claude Code session with the session tools: page the nightly session's events (`list_events`, kinds `assistant` and `result`, 100 per page) back past 23:42 UTC on each night. From each `result`, take its running `modelUsage` totals; from each `assistant` message, take `usage`, `subagent_type` and `task_description`. Copy counts and labels only.
