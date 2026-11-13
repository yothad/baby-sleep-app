"""LLM access for the chatbot, built to keep paid tokens to a minimum.

    provider.py  one interface for any OpenAI-compatible API (free tier now, paid later)
    prompts.py   versioned system prompts (the version is logged with every call)
    ladder.py    the cost ladder: data -> FAQ -> cache -> RAG + small model

See "Low-cost LLM design" in the dev plan and docs/RAG_LEARNING.md.
"""
