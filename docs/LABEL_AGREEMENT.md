# Measuring label agreement between LLMs

Without a human sleep consultant, the question bank
(`evaluation/baby_sleep_question_bank.xlsx`) is labelled by several LLMs from different
companies, and we measure how much they agree. This is the calibration step of module M12
(LLM-as-a-judge), done with models instead of a human.

**What it tells you:** how *consistent* each label is, which label definitions are unclear,
and which rows need a human look. **What it doesn't:** whether a label is *right*. Models
can share training data and blind spots, and agree on the same mistake. Treat the majority
labels as "silver" (`label_source: llm_majority`), never as ground truth for anything a parent
sees.

## Pieces

| File | Role |
|---|---|
| `src/baby_sleep/labeling/rubric.py` | Label definitions and the prompt (`RUBRIC_VERSION`). Raters see only the question, age, draft answer and external source titles - no coverage or referral flags, no other rater's labels. |
| `src/baby_sleep/labeling/runner.py` | Calls each rater through the OpenAI-compatible provider; resumable; retries API errors and unparseable replies. |
| `src/baby_sleep/labeling/agreement.py` | Percent agreement, Cohen's kappa (optionally weighted), Fleiss' kappa, Krippendorff's alpha, bootstrap CIs. Tested against published worked examples. |
| `src/baby_sleep/labeling/report.py` | The report, the disagreement list, the majority labels. |
| `config/raters.example.yaml` | Which models to use. Copy to `config/raters.yaml`. |
| `scripts/llm_label_agreement.py` | CLI: `label`, `import-sheet`, `report`. |

## Run it

```bash
uv sync --group labeling                      # pyyaml (now also in the base install)
cp config/raters.example.yaml config/raters.yaml   # then check model names
# keys go in .env (never committed): GEMINI_API_KEY=..., GROQ_API_KEY=..., MISTRAL_API_KEY=...
set -a; source .env; set +a                   # PowerShell: set them with $env:GEMINI_API_KEY="..."

uv run python scripts/llm_label_agreement.py label --limit 5   # smoke test: 5 rows per rater
uv run python scripts/llm_label_agreement.py label             # the rest (re-run after rate limits)
uv run python scripts/llm_label_agreement.py import-sheet evaluation/baby_sleep_question_bank_reviewed.xlsx
uv run python scripts/llm_label_agreement.py report
```

Outputs: `evaluation/labels/<rater>.jsonl`, `evaluation/agreement_report.md`,
`evaluation/disagreements.csv`, `evaluation/silver_labels.jsonl`.

Free tiers limit requests per minute and per day; `min_interval_s` spaces the calls, and a
run that stops halfway just continues next time. Read the smoke-test output before the full
run: if a model returns errors or odd labels on 5 rows, fix the config first.

## Which raters count

* **Panel** - blind raters that aren't repeats. Alpha, Fleiss and the majority vote use only
  these. Aim for 3-4 from different companies.
* **Repeat** (`repeat_of`) - the same model run again. Gives self-consistency, the noise
  floor: a model can't agree with others more than it agrees with itself.
* **Not blind** - files with no config entry (e.g. the Gemini labels made in a chat while
  seeing the draft's own flags). Compared with the panel's majority, never part of it.

## Reading the report

1. **Per-column table.** Krippendorff's alpha is the headline (handles missing ratings and
   ordered scales). Rough guide: < 0.4 weak, 0.4-0.6 moderate, 0.6-0.8 substantial,
   > 0.8 almost perfect. With 200 rows the confidence interval is wide - read it.
2. **Kappa paradox.** If one label covers ~90% of ratings (most verdicts "Approve"), raw
   agreement can be 0.9 while kappa is near 0. Look at the label counts before deciding the
   raters disagree; the useful signal is then *which rows* they split on.
3. **Low alpha on a column** usually means its definition in the rubric is fuzzy. Sharpen
   the wording, bump `RUBRIC_VERSION`, delete the label files, re-run. Don't compare labels
   across rubric versions.
4. **Each rater vs the others' majority** - the rater that agrees best with the rest, and
   with itself, is your best candidate for the automated judge.
5. **`disagreements.csv`** - rows split on verdict, safety or referral. That's your own
   review list.

Bar before letting models decide a column on their own: alpha >= 0.8 for `refer_to_doctor`
and `safety_concern`, and even then the referral rules in `rules.screen()` come from the
official sources (NHS, NICHD), not from model votes.
