"""Data contracts for sleep-plan generation.

The plan is NOT decided by free-form chat. It flows through fixed, typed stages:

    Intake ──► safety screen ──► LogSummary (from the sleep log)
                                   │
          AgeBand (curated table) ─┼─► shortlist of MethodCards (rules)
                                   │
                                   ▼
                     LLM fills a SleepPlan  ──► validated in code ──► parents
                     (or a Referral when the screen fails)

* ``Intake``      - what the chat collects from the parents (the LLM extracts into this).
* ``LogSummary``  - numbers computed from ``sleep_sessions``; never typed by the LLM.
* ``AgeBand``     - curated reference values per age (``data/age_bands.json``).
* ``MethodCard``  - one settling method with eligibility rules (``data/methods.json``).
* ``SleepPlan`` / ``Referral`` - the only two things the planner may return.

Reference values in the JSON files are drafts marked ``needs_review``; a qualified
sleep consultant or paediatric professional should sign them off before launch.
"""

import enum
import uuid
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Minutes = Annotated[int, Field(ge=0, le=24 * 60)]
Months = Annotated[float, Field(ge=0, le=60)]


class Contract(BaseModel):
    """Strict base: unknown fields are an error, so LLM output can't smuggle extras in."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MinMax(Contract):
    min: float = Field(ge=0)
    max: float = Field(ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.min > self.max:
            raise ValueError("min must be <= max")
        return self

    def contains(self, value: float) -> bool:
        return self.min <= value <= self.max


# ======================================================================================
# 1. Intake  (collected by the chat)
# ======================================================================================


class FeedingMethod(enum.StrEnum):
    BREAST = "breast"
    FORMULA = "formula"
    MIXED = "mixed"


class SleepLocation(enum.StrEnum):
    CRIB_OWN_ROOM = "crib_own_room"
    CRIB_PARENTS_ROOM = "crib_parents_room"
    BASSINET_PARENTS_ROOM = "bassinet_parents_room"
    SIDECAR_CRIB = "sidecar_crib"
    BED_SHARING = "bed_sharing"
    OTHER = "other"


class SleepAssociation(enum.StrEnum):
    """How the baby usually falls asleep at bedtime (may be several)."""

    FEEDING = "feeding"
    ROCKING = "rocking"
    HOLDING = "holding"
    CONTACT_IN_BED = "contact_in_bed"
    PACIFIER = "pacifier"
    MOTION = "motion"  # stroller, car, carrier
    PARENT_PRESENT = "parent_present"
    INDEPENDENT = "independent"


class ParentGoal(enum.StrEnum):
    LONGER_NIGHT_STRETCHES = "longer_night_stretches"
    FALL_ASLEEP_INDEPENDENTLY = "fall_asleep_independently"
    FEWER_NIGHT_FEEDS = "fewer_night_feeds"
    PREDICTABLE_NAPS = "predictable_naps"
    LONGER_NAPS = "longer_naps"
    EARLIER_BEDTIME = "earlier_bedtime"
    LATER_MORNING_WAKE = "later_morning_wake"
    MOVE_TO_OWN_ROOM = "move_to_own_room"
    STOP_BED_SHARING = "stop_bed_sharing"
    DAYCARE_SCHEDULE = "daycare_schedule"


class CryingLevel(enum.IntEnum):
    """Used both for the parents' tolerance and for how much crying a method involves."""

    NONE = 0
    LOW = 1  # brief fussing with a parent right there
    MEDIUM = 2  # some crying with regular check-ins
    HIGH = 3  # crying without parent intervention


class PresencePreference(enum.StrEnum):
    STAY_IN_ROOM = "stay_in_room"
    CHECK_IN = "check_in"
    NO_PREFERENCE = "no_preference"


class HealthScreen(Contract):
    """Red flags. Any True (or a premature baby without clearance) blocks plan generation."""

    snoring_most_nights: bool
    breathing_pauses_or_gasping: bool
    poor_weight_gain_or_feeding_concerns: bool
    reflux_or_vomiting_concerns: bool
    currently_unwell: bool
    other_medical_conditions: str | None = Field(default=None, max_length=500)
    clinician_cleared_for_sleep_changes: bool | None = None


class Disruption(Contract):
    kind: Literal["travel", "daycare_start", "new_sibling", "move_house", "vaccination", "other"]
    on: date
    note: str | None = Field(default=None, max_length=200)


class Intake(Contract):
    baby_id: uuid.UUID
    collected_at: datetime
    birth_date: date
    gestational_age_weeks: int | None = Field(default=None, ge=22, le=44)

    health: HealthScreen

    feeding: FeedingMethod
    eats_solids: bool
    night_feeds_reported: int | None = Field(default=None, ge=0, le=15)

    sleep_location: SleepLocation
    shares_room_with_sibling: bool = False
    sleep_associations: list[SleepAssociation] = Field(min_length=1)

    # Self-reported; the LogSummary wins when there are enough logged days.
    usual_wake_time: time | None = None
    usual_bedtime: time | None = None

    goals: list[ParentGoal] = Field(min_length=1, max_length=4)
    crying_tolerance: CryingLevel
    presence_preference: PresencePreference
    caregivers_agree_on_approach: bool
    fixed_constraints: str | None = Field(
        default=None, max_length=500, description="e.g. daycare drop-off 07:30, work shifts"
    )
    preferred_start_date: date | None = None
    upcoming_disruptions: list[Disruption] = Field(default_factory=list)
    parent_notes: str | None = Field(default=None, max_length=1000)

    def age_months(self, on: date | None = None) -> float:
        on = on or self.collected_at.date()
        return (on - self.birth_date).days / 30.4375

    def corrected_age_months(self, on: date | None = None) -> float:
        """Age adjusted for prematurity (used for all age-band lookups up to 24 months)."""
        age = self.age_months(on)
        if self.gestational_age_weeks is None or self.gestational_age_weeks >= 37 or age >= 24:
            return age
        return max(0.0, age - (40 - self.gestational_age_weeks) * 7 / 30.4375)


# ======================================================================================
# 2. LogSummary  (computed from sleep_sessions — deterministic code, not the LLM)
# ======================================================================================


class LogSummary(Contract):
    baby_id: uuid.UUID
    window_start: date
    window_end: date
    days_with_complete_logs: int = Field(ge=0)

    median_wake_time: time | None
    median_bedtime: time | None
    bedtime_spread_min: Minutes | None = Field(description="IQR of bedtime, minutes")
    total_sleep_24h_hours: float | None = Field(default=None, ge=0, le=24)
    night_sleep_hours: float | None = Field(default=None, ge=0, le=24)
    naps_per_day: float | None = Field(default=None, ge=0, le=10)
    median_nap_min: Minutes | None
    median_wake_windows_min: list[Minutes] = Field(
        default_factory=list, description="by position in the day: first, second, ..., last"
    )
    night_wakings_per_night: float | None = Field(default=None, ge=0, le=30)
    longest_night_stretch_hours: float | None = Field(default=None, ge=0, le=24)

    @property
    def is_reliable(self) -> bool:
        return self.days_with_complete_logs >= 5


# ======================================================================================
# 3. AgeBand  (curated reference table)
# ======================================================================================


class EvidenceLevel(enum.StrEnum):
    GUIDELINE = "guideline"  # national/international guideline
    SYSTEMATIC_REVIEW = "systematic_review"
    RCT = "rct"
    OBSERVATIONAL = "observational"
    CONVENTION = "convention"  # common practice, little direct evidence
    LIMITED = "limited"


class AgeBand(Contract):
    id: str = Field(pattern=r"^[a-z0-9_]+$")
    label: str
    min_months: Months
    max_months: Months  # exclusive
    total_sleep_hours: MinMax
    total_sleep_evidence: EvidenceLevel
    naps_per_day: MinMax
    wake_window_min: MinMax
    longest_wake_window_min: MinMax | None = None
    nap_cap_total_hours: float | None = Field(default=None, ge=0, le=12)
    bedtime_range: tuple[time, time]
    schedule_evidence: EvidenceLevel = EvidenceLevel.CONVENTION
    sleep_training_allowed: bool
    notes: list[str] = Field(default_factory=list)
    sources: list[str] = Field(min_length=1)
    needs_review: bool = True

    @model_validator(mode="after")
    def _band_ok(self) -> Self:
        if self.min_months >= self.max_months:
            raise ValueError(f"{self.id}: min_months must be < max_months")
        return self

    def covers(self, months: float) -> bool:
        return self.min_months <= months < self.max_months


# ======================================================================================
# 4. MethodCard  (settling-method catalog with eligibility rules)
# ======================================================================================


class MethodCard(Contract):
    id: str = Field(pattern=r"^[a-z0-9_]+$")
    name: str
    summary: str = Field(max_length=400)
    min_age_months: Months
    max_age_months: Months = 60
    crying_level: CryingLevel
    parent_presence: Literal["stays", "checks_in", "leaves", "not_applicable"]
    typical_days_to_effect: MinMax
    evidence: EvidenceLevel
    addresses_goals: list[ParentGoal] = Field(min_length=1)
    steps: list[str] = Field(min_length=2)
    when_to_pause: list[str] = Field(min_length=1)
    not_suitable_when: list[str] = Field(default_factory=list)
    combine_with: list[str] = Field(default_factory=list, description="other method ids")
    sources: list[str] = Field(min_length=1)
    needs_review: bool = True


# ======================================================================================
# 5. Planner output: SleepPlan or Referral
# ======================================================================================


class ScheduleItem(Contract):
    kind: Literal["wake", "nap", "feed", "wind_down", "bedtime"]
    target: time
    earliest: time | None = None
    latest: time | None = None
    max_duration_min: Minutes | None = None
    note: str | None = Field(default=None, max_length=200)


class RoutineStep(Contract):
    action: str = Field(max_length=120)
    minutes: int = Field(ge=1, le=30)


class WeekExpectation(Contract):
    week: int = Field(ge=1, le=8)
    what_to_expect: str = Field(max_length=400)


class SuccessMetric(Contract):
    """Checked automatically against the log at each review."""

    metric: Literal[
        "night_wakings_per_night",
        "longest_night_stretch_hours",
        "minutes_to_fall_asleep",
        "naps_per_day",
        "median_nap_min",
        "bedtime_spread_min",
        "night_feeds",
    ]
    direction: Literal["at_most", "at_least"]
    target: float
    by_day: int = Field(ge=1, le=60)


class PlanBasis(Contract):
    """What the plan was built from — kept for audit and for re-planning."""

    intake_collected_at: datetime
    log_window: tuple[date, date] | None
    corrected_age_months: Months
    age_band_id: str
    method_id: str
    shortlisted_method_ids: list[str] = Field(min_length=1)


class SleepPlan(Contract):
    kind: Literal["plan"] = "plan"
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    baby_id: uuid.UUID
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    version: int = Field(default=1, ge=1)
    start_date: date
    basis: PlanBasis

    summary: str = Field(max_length=800, description="Parent-facing overview in plain words")
    goals_addressed: list[ParentGoal] = Field(min_length=1)

    daily_schedule: list[ScheduleItem] = Field(min_length=2)
    bedtime_routine: list[RoutineStep] = Field(min_length=3, max_length=8)
    settling_instructions: list[str] = Field(min_length=2)
    night_waking_plan: list[str] = Field(min_length=1)
    night_feeding_plan: str = Field(max_length=600)
    nap_plan: list[str] = Field(min_length=1)
    environment_changes: list[str] = Field(default_factory=list)
    safe_sleep_reminders: list[str] = Field(min_length=3)
    expectations: list[WeekExpectation] = Field(min_length=1)
    when_to_stop_and_seek_help: list[str] = Field(min_length=1)

    review_after_days: int = Field(ge=3, le=21)
    success_metrics: list[SuccessMetric] = Field(min_length=1)
    citations: list[str] = Field(min_length=1, description="corpus source ids")

    @model_validator(mode="after")
    def _schedule_shape(self) -> Self:
        kinds = [item.kind for item in self.daily_schedule]
        if kinds.count("wake") != 1 or kinds.count("bedtime") != 1:
            raise ValueError("daily_schedule needs exactly one 'wake' and one 'bedtime'")
        times = [item.target for item in self.daily_schedule]
        if times != sorted(times):
            raise ValueError("daily_schedule must be in time order")
        if self.basis.method_id not in self.basis.shortlisted_method_ids:
            raise ValueError("chosen method must come from the rules shortlist")
        return self


class Referral(Contract):
    """Returned instead of a plan when the safety screen fails."""

    kind: Literal["referral"] = "referral"
    baby_id: uuid.UUID
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    reasons: list[str] = Field(min_length=1)
    message_to_parents: str = Field(max_length=800)
    general_tips_allowed: bool = Field(
        default=True, description="Safe-sleep and routine tips are still OK; no training method"
    )


PlannerResult = Annotated[SleepPlan | Referral, Field(discriminator="kind")]
