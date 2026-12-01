import uuid
from datetime import UTC, date, datetime, time
from itertools import pairwise

import pytest
from pydantic import TypeAdapter, ValidationError

from baby_sleep.planning import rules
from baby_sleep.planning.contracts import (
    CryingLevel,
    HealthScreen,
    Intake,
    PlannerResult,
    PresencePreference,
    SleepPlan,
)

BABY = uuid.uuid4()
TODAY = date(2026, 11, 12)


def make_intake(months: int = 9, **overrides: object) -> Intake:
    data: dict[str, object] = {
        "baby_id": BABY,
        "collected_at": datetime(2026, 11, 12, 10, tzinfo=UTC),
        # a few days past the month boundary so the baby is safely inside the band
        "birth_date": date.fromordinal(TODAY.toordinal() - int(months * 30.4375) - 3),
        "health": HealthScreen(
            snoring_most_nights=False,
            breathing_pauses_or_gasping=False,
            poor_weight_gain_or_feeding_concerns=False,
            reflux_or_vomiting_concerns=False,
            currently_unwell=False,
        ),
        "feeding": "breast",
        "eats_solids": True,
        "sleep_location": "crib_own_room",
        "sleep_associations": ["feeding"],
        "goals": ["fall_asleep_independently", "longer_night_stretches"],
        "crying_tolerance": CryingLevel.MEDIUM,
        "presence_preference": PresencePreference.NO_PREFERENCE,
        "caregivers_agree_on_approach": True,
    }
    data.update(overrides)
    return Intake.model_validate(data)


# ---------- reference data ----------


def test_reference_data_loads_and_cites_known_sources() -> None:
    known = set(rules.sources())
    for band in rules.age_bands():
        assert set(band.sources) <= known, band.id
    for card in rules.methods().values():
        assert set(card.sources) <= known, card.id
        assert set(card.combine_with) <= set(rules.methods()), card.id


def test_age_bands_are_contiguous_0_to_36_months() -> None:
    bands = rules.age_bands()
    assert bands[0].min_months == 0
    for prev, nxt in pairwise(bands):
        assert prev.max_months == nxt.min_months
    assert bands[-1].max_months > 36


def test_no_crying_methods_before_training_age() -> None:
    for band in rules.age_bands():
        if band.sleep_training_allowed:
            continue
        for card in rules.methods().values():
            if card.min_age_months < band.max_months:
                assert card.crying_level <= CryingLevel.LOW, (band.id, card.id)


# ---------- intake / screen / shortlist ----------


def test_corrected_age_for_premature_baby() -> None:
    intake = make_intake(months=6, gestational_age_weeks=32)
    assert intake.corrected_age_months() == pytest.approx(intake.age_months() - 1.84, abs=0.05)


def test_red_flag_blocks_plan() -> None:
    intake = make_intake(
        health=HealthScreen(
            snoring_most_nights=True,
            breathing_pauses_or_gasping=False,
            poor_weight_gain_or_feeding_concerns=False,
            reflux_or_vomiting_concerns=False,
            currently_unwell=False,
        )
    )
    assert rules.screen(intake) == ["Snoring most nights"]


def test_premature_needs_clearance() -> None:
    assert rules.screen(make_intake(gestational_age_weeks=33))


def test_shortlist_respects_crying_tolerance_and_presence() -> None:
    ids = [m.id for m in rules.shortlist(make_intake(crying_tolerance=CryingLevel.LOW))]
    assert ids[0] == "routine_and_environment"
    assert "graduated_extinction" not in ids and "extinction" not in ids
    assert "parental_presence_fading" in ids

    stay = make_intake(presence_preference=PresencePreference.STAY_IN_ROOM)
    assert "graduated_extinction" not in [m.id for m in rules.shortlist(stay)]

    medium = [m.id for m in rules.shortlist(make_intake())]
    assert "graduated_extinction" in medium and "extinction" not in medium


def test_young_baby_gets_only_gentle_methods() -> None:
    cards = rules.shortlist(make_intake(months=3, crying_tolerance=CryingLevel.HIGH))
    assert "routine_and_environment" in {m.id for m in cards}
    # Under the sleep-training age, even a parent who accepts crying gets only gentle methods.
    assert all(m.crying_level <= CryingLevel.LOW for m in cards)


def test_intake_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        make_intake(favourite_colour="blue")


# ---------- plan output ----------


def plan_dict(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "kind": "plan",
        "baby_id": str(BABY),
        "start_date": "2026-11-15",
        "basis": {
            "intake_collected_at": "2026-11-12T10:00:00Z",
            "log_window": ["2026-11-05", "2026-11-11"],
            "corrected_age_months": 9.0,
            "age_band_id": "m9_12",
            "method_id": "graduated_extinction",
            "shortlisted_method_ids": ["routine_and_environment", "graduated_extinction"],
        },
        "summary": "Fixed wake time, two naps, and check-and-console at bedtime.",
        "goals_addressed": ["fall_asleep_independently"],
        "daily_schedule": [
            {"kind": "wake", "target": "06:30"},
            {"kind": "nap", "target": "09:30", "max_duration_min": 90},
            {"kind": "nap", "target": "14:00", "max_duration_min": 75},
            {"kind": "wind_down", "target": "18:00"},
            {"kind": "bedtime", "target": "18:45"},
        ],
        "bedtime_routine": [
            {"action": "Bath", "minutes": 10},
            {"action": "Feed in lit room", "minutes": 15},
            {"action": "Book and song", "minutes": 10},
        ],
        "settling_instructions": ["Put down awake", "Check in at 3, 5, 10 minutes"],
        "night_waking_plan": ["Same check-ins as bedtime"],
        "night_feeding_plan": "Keep one feed after 02:00 for now.",
        "nap_plan": ["Same approach for naps; end attempt after 30 minutes"],
        "safe_sleep_reminders": ["On the back", "Empty cot", "Smoke-free room"],
        "expectations": [{"week": 1, "what_to_expect": "Crying peaks on nights 2-3."}],
        "when_to_stop_and_seek_help": ["Fever, vomiting or breathing concerns"],
        "review_after_days": 7,
        "success_metrics": [
            {"metric": "night_wakings_per_night", "direction": "at_most", "target": 1, "by_day": 14}
        ],
        "citations": ["gradisar_2016_rct"],
    }
    data.update(overrides)
    return data


def test_valid_plan_parses_via_discriminated_union() -> None:
    result = TypeAdapter(PlannerResult).validate_python(plan_dict())
    assert isinstance(result, SleepPlan)
    assert result.daily_schedule[0].target == time(6, 30)


def test_plan_rejects_method_outside_shortlist() -> None:
    bad = plan_dict()
    bad["basis"] = {**bad["basis"], "method_id": "extinction"}  # type: ignore[dict-item]
    with pytest.raises(ValidationError, match="shortlist"):
        SleepPlan.model_validate(bad)


def test_plan_rejects_unordered_schedule() -> None:
    bad = plan_dict(
        daily_schedule=[{"kind": "bedtime", "target": "19:00"}, {"kind": "wake", "target": "06:30"}]
    )
    with pytest.raises(ValidationError, match="time order"):
        SleepPlan.model_validate(bad)


def test_referral_parses() -> None:
    result = TypeAdapter(PlannerResult).validate_python(
        {
            "kind": "referral",
            "baby_id": str(BABY),
            "reasons": ["Snoring most nights"],
            "message_to_parents": "Please check with your paediatrician first.",
        }
    )
    assert result.kind == "referral"
