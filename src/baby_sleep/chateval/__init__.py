"""Chatbot evaluation (layers 1, 2 and 4; the LLM judge comes later).

    scenarios.py  synthetic babies with known sleep logs (incl. trends, sparse logs)
    items.py      eval items: generated fact/trend/missing-data questions + jsonl sets
    scoring.py    deterministic scorers (no LLM)
    runner.py     runs items through the real chat pipeline, saves one record per turn
    report.py     per-suite rates with CIs, automatic metrics, paired run comparison

Design: docs/CHATBOT_EVAL.md
"""
