"""The outbound gate: the only code that may call an LLM provider.

``send`` needs a ``Redactor``, so a caller can't forget to take names and dates out.
tests/test_outbound_gate.py fails when any other module calls a provider, or when a new
module uses a network library. Future outside calls (embeddings, translation, LangSmith
traces) get a function here too.
"""

from collections.abc import Sequence

from baby_sleep.llm.provider import LLMProvider, LLMResult, Message
from baby_sleep.llm.redact import Redactor


class NoFamilyData(Redactor):
    """For text that holds no family's data, such as our own question bank: sent as it is.
    Never for anything a parent typed."""

    def hide(self, text: str) -> str:
        return text


def clean(messages: Sequence[Message], redactor: Redactor) -> list[Message]:
    """The messages as they leave the app. Cleaning twice changes nothing."""
    return [
        # System messages are our own words and data tables: names out in case one slips in,
        # but dates stay, because the sleep table needs them.
        Message(
            role=m.role,
            content=redactor.hide_names(m.content)
            if m.role == "system"
            else redactor.hide(m.content),
        )
        for m in messages
    ]


def send(
    provider: LLMProvider,
    messages: Sequence[Message],
    model: str,
    max_tokens: int,
    temperature: float = 0.2,
    *,
    redactor: Redactor,
) -> LLMResult:
    """One LLM call. The answer comes back with placeholders: ``redactor.restore`` it before
    a parent sees it."""
    return provider.complete(clean(messages, redactor), model, max_tokens, temperature)
