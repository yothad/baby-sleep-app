"""One interface for LLM providers.

Most providers (OpenAI, Google Gemini, Groq, OpenRouter, Together, local Ollama) offer an
OpenAI-compatible ``/chat/completions`` endpoint, so a single client covers them all.
Switching from a free tier to a paid one is a change of LLM_BASE_URL / LLM_API_KEY /
model names in the environment, not of code.

Before real families use the chatbot, check whether the provider's free tier may use
your inputs for training; if so, move to a tier that doesn't.
"""

import time
from collections.abc import Mapping, Sequence
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class LLMResult(BaseModel):
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cached_tokens: int = 0  # input tokens served from the provider's prompt cache


class LLMProvider(Protocol):
    def complete(
        self,
        messages: Sequence[Message],
        model: str,
        max_tokens: int = 400,
        temperature: float = 0.2,
    ) -> LLMResult: ...


class LLMError(RuntimeError):
    pass


class OpenAICompatibleProvider:
    """POST {base_url}/chat/completions with a bearer key.

    ``extra_body`` is merged into every request, for provider-specific options such as
    ``{"reasoning_effort": "low"}`` on reasoning models.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout_s: float = 30.0,
        extra_body: Mapping[str, object] | None = None,
    ) -> None:
        if not base_url or not api_key:
            raise LLMError("LLM_BASE_URL and LLM_API_KEY must be set")
        self._extra = dict(extra_body or {})
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
        )

    def complete(
        self,
        messages: Sequence[Message],
        model: str,
        max_tokens: int = 400,
        temperature: float = 0.2,
    ) -> LLMResult:
        started = time.perf_counter()
        try:
            r = self._client.post(
                "/chat/completions",
                json={
                    "model": model,
                    "messages": [m.model_dump() for m in messages],
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    **self._extra,
                },
            )
            r.raise_for_status()
        except httpx.HTTPStatusError as e:
            body = e.response.text[:300]
            raise LLMError(f"LLM request failed ({e.response.status_code}): {body}") from e
        except httpx.HTTPError as e:
            raise LLMError(f"LLM request failed: {e}") from e
        data = r.json()
        usage = data.get("usage") or {}
        details = usage.get("prompt_tokens_details") or {}
        return LLMResult(
            text=data["choices"][0]["message"]["content"] or "",
            model=data.get("model", model),
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            latency_ms=int((time.perf_counter() - started) * 1000),
            cached_tokens=int(details.get("cached_tokens") or 0),
        )


class FakeProvider:
    """Returns a fixed reply and records what it was sent. For tests and offline work."""

    def __init__(self, reply: str | list[str] = "Fake answer [1].") -> None:
        # A list = one reply per call, in order (the last one repeats).
        self.replies = [reply] if isinstance(reply, str) else list(reply)
        self.calls: list[tuple[list[Message], str, int]] = []

    @property
    def reply(self) -> str:
        return self.replies[min(len(self.calls), len(self.replies) - 1)]

    def complete(
        self,
        messages: Sequence[Message],
        model: str,
        max_tokens: int = 400,
        temperature: float = 0.2,
    ) -> LLMResult:
        text = self.reply
        self.calls.append((list(messages), model, max_tokens))
        words = sum(len(m.content.split()) for m in messages)
        return LLMResult(
            text=text,
            model=model,
            input_tokens=words,
            output_tokens=len(text.split()),
            latency_ms=0,
        )


def cost_usd(result: LLMResult, prices: dict[str, tuple[float, float]]) -> float:
    """Cost of one call from per-million-token prices: {model: (input, output)}. 0 if unpriced."""
    p_in, p_out = prices.get(result.model, (0.0, 0.0))
    return (result.input_tokens * p_in + result.output_tokens * p_out) / 1_000_000
