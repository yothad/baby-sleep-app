"""Label the question bank with several LLMs and measure how much they agree.

    rubric.py     the label definitions and prompt every rater gets (versioned)
    runner.py     calls each rater through the OpenAI-compatible provider, resumable
    agreement.py  percent agreement, Cohen / Fleiss kappa, Krippendorff alpha, bootstrap
    report.py     agreement report, disagreement list, majority-vote "silver" labels

Run it with scripts/llm_label_agreement.py; see docs/LABEL_AGREEMENT.md.
"""
