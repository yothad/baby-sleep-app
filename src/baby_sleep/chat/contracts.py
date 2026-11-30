"""Data shapes of the chatbot (Pydantic, strict: unknown fields are errors)."""

from typing import Literal, Self

from pydantic import Field, model_validator

from baby_sleep.planning.contracts import Contract


class ContextBlock(Contract):
    """One piece of the prompt. Each block fills (part of) one template slot."""

    kind: Literal["rules", "profile", "age_band", "sleep", "now"]
    source_id: str = Field(min_length=1)  # e.g. "rule:safe_sleep_basics"
    priority: int = Field(ge=0)  # 0 = never dropped; higher = dropped first
    text: str

    @property
    def tokens_est(self) -> int:
        # ~4 characters per token for English. The provider's real count is logged too.
        return len(self.text) // 4 + 1


class Rule(Contract):
    id: str = Field(pattern=r"^[a-z0-9_]+$")
    text: str = Field(min_length=1)
    min_age_months: float | None = Field(default=None, ge=0)
    max_age_months: float | None = Field(default=None, gt=0)  # exclusive
    source: str | None = None  # URL or reference; to be filled by the safety research

    def applies(self, age_months: float | None) -> bool:
        if age_months is None:  # unknown age: apply every age-limited rule (safer)
            return True
        if self.min_age_months is not None and age_months < self.min_age_months:
            return False
        return not (self.max_age_months is not None and age_months >= self.max_age_months)


class SafetyConfig(Contract):
    version: str
    emergency_phrases: list[str] = Field(min_length=1)
    strong_score: float = Field(default=90, ge=0, le=100)
    weak_score: float = Field(default=85, ge=0, le=100)
    emergency_reply: str = Field(min_length=1)
    emergency_notice: str = Field(min_length=1)
    rules: list[Rule] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        ids = [r.id for r in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("Rule ids must be unique")
        if self.weak_score > self.strong_score:
            raise ValueError("weak_score must be <= strong_score")
        return self


class EmergencyMatch(Contract):
    level: Literal["strong", "weak"]
    phrase: str
    score: float


class CheckResult(Contract):
    passed: bool
    checked: list[str] = Field(default_factory=list)  # normalised quantities found
    unknown: list[str] = Field(default_factory=list)  # not in the data
