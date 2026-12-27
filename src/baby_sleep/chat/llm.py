"""Main provider + optional fallback, both OpenAI-compatible (Groq, then Gemini)."""

from collections.abc import Sequence
from dataclasses import dataclass

from baby_sleep.config import Settings
from baby_sleep.llm.gate import send
from baby_sleep.llm.provider import (
    LLMError,
    LLMProvider,
    LLMResult,
    Message,
    OpenAICompatibleProvider,
)
from baby_sleep.llm.redact import Redactor


@dataclass(frozen=True)
class NamedProvider:
    name: str  # "groq", "gemini", "fake" ...
    provider: LLMProvider
    model: str


def chain_from_settings(s: Settings) -> list[NamedProvider]:
    chain: list[NamedProvider] = []
    if s.llm_base_url and s.llm_model_small:
        extra = {"reasoning_effort": s.llm_reasoning_effort} if s.llm_reasoning_effort else None
        chain.append(
            NamedProvider(
                s.llm_provider_name,
                OpenAICompatibleProvider(
                    s.llm_base_url, s.llm_api_key.get_secret_value(), extra_body=extra
                ),
                s.llm_model_small,
            )
        )
    if s.llm_fallback_base_url and s.llm_fallback_model:
        fb_extra = (
            {"reasoning_effort": s.llm_fallback_reasoning_effort}
            if s.llm_fallback_reasoning_effort
            else None
        )
        chain.append(
            NamedProvider(
                s.llm_fallback_name,
                OpenAICompatibleProvider(
                    s.llm_fallback_base_url,
                    s.llm_fallback_api_key.get_secret_value(),
                    extra_body=fb_extra,
                ),
                s.llm_fallback_model,
            )
        )
    return chain


def complete(
    chain: Sequence[NamedProvider],
    messages: Sequence[Message],
    max_tokens: int,
    temperature: float = 0.2,
    *,
    redactor: Redactor,
) -> tuple[LLMResult, NamedProvider, list[str]]:
    """Try each provider in order. An error or an empty answer moves to the next one.
    Returns (result, the provider that answered, errors from the ones before it)."""
    errors: list[str] = []
    for p in chain:
        try:
            result = send(p.provider, messages, p.model, max_tokens, temperature, redactor=redactor)
        except LLMError as e:
            errors.append(f"{p.name}: {e}")
            continue
        if not result.text.strip():
            errors.append(f"{p.name}: empty answer (output tokens used: {result.output_tokens})")
            continue
        return result, p, errors
    raise LLMError("; ".join(errors) or "No LLM provider configured")
