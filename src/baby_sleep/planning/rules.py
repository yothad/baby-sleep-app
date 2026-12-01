"""Deterministic rules around the planner: load reference data, screen, shortlist.

Nothing here calls an LLM. The LLM only writes the plan *after* these rules have decided
whether a plan is allowed and which methods it may choose from.
"""

import json
from functools import cache
from importlib.resources import files

from pydantic import BaseModel, TypeAdapter

from baby_sleep.planning.contracts import (
    AgeBand,
    CryingLevel,
    Intake,
    MethodCard,
    PresencePreference,
)

_DATA = files("baby_sleep.planning") / "data"


class Source(BaseModel):
    id: str
    title: str
    url: str
    licence: str
    ingest: bool
    use: str


@cache
def sources() -> dict[str, Source]:
    items = TypeAdapter(list[Source]).validate_json((_DATA / "sources.json").read_text("utf-8"))
    return {s.id: s for s in items}


@cache
def age_bands() -> tuple[AgeBand, ...]:
    raw = json.loads((_DATA / "age_bands.json").read_text("utf-8"))
    bands = TypeAdapter(list[AgeBand]).validate_python(raw)
    return tuple(sorted(bands, key=lambda b: b.min_months))


@cache
def methods() -> dict[str, MethodCard]:
    raw = json.loads((_DATA / "methods.json").read_text("utf-8"))
    cards = TypeAdapter(list[MethodCard]).validate_python(raw)
    return {m.id: m for m in cards}


def band_for(months: float) -> AgeBand:
    for band in age_bands():
        if band.covers(months):
            return band
    raise ValueError(f"No age band covers {months:.1f} months")


def screen(intake: Intake) -> list[str]:
    """Return reasons to refer instead of planning. Empty list = OK to plan."""
    h = intake.health
    reasons: list[str] = []
    if h.snoring_most_nights:
        reasons.append("Snoring most nights")
    if h.breathing_pauses_or_gasping:
        reasons.append("Pauses in breathing or gasping during sleep")
    if h.poor_weight_gain_or_feeding_concerns:
        reasons.append("Concerns about weight gain or feeding")
    if h.reflux_or_vomiting_concerns:
        reasons.append("Reflux or vomiting concerns")
    if h.currently_unwell:
        reasons.append("Baby is currently unwell - wait until recovered")
    if h.other_medical_conditions and not h.clinician_cleared_for_sleep_changes:
        reasons.append("Medical condition reported without clinician clearance")
    premature = intake.gestational_age_weeks is not None and intake.gestational_age_weeks < 37
    if premature and not h.clinician_cleared_for_sleep_changes:
        reasons.append("Born premature - check with your clinician before sleep changes")
    return reasons


def shortlist(intake: Intake) -> list[MethodCard]:
    """Methods the planner may choose from, base layer first."""
    months = intake.corrected_age_months()
    band = band_for(months)
    goals = set(intake.goals)
    out: list[MethodCard] = []
    for card in methods().values():
        if not (card.min_age_months <= months < card.max_age_months):
            continue
        if card.crying_level > intake.crying_tolerance:
            continue
        if not band.sleep_training_allowed and card.crying_level > CryingLevel.LOW:
            continue
        if (
            intake.presence_preference == PresencePreference.STAY_IN_ROOM
            and card.parent_presence in ("checks_in", "leaves")
        ):
            continue
        if card.id == "routine_and_environment" or goals & set(card.addresses_goals):
            out.append(card)
    return sorted(out, key=lambda c: (c.id != "routine_and_environment", c.crying_level))
