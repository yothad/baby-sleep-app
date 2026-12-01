"""Retrieval-augmented generation (RAG) for the sleep chatbot.

The pipeline, one module per step (each step is swappable, so experiments compare
one change at a time against the evaluation set):

    documents.py   load sources: harvested research (JSONL) and knowledge cards (Markdown)
    chunking.py    split documents into chunks that carry metadata
    embedding.py   turn text into vectors
    store.py       keep vectors and search them
    retrieval.py   question -> top-k chunks, with filters (language, age)
    evaluation.py  measure retrieval against a hand-written question set

Run ``uv run python -m baby_sleep.rag --help`` for the command line.
See docs/RAG_LEARNING.md for the experiment plan.
"""
