"""Synthetic babies for evaluation. Logs are generated, so the true numbers are known.

All scenarios share one clock: NOW = Mon 30 Nov 2026, 10:00 Israel time, so the last
completed night is Sun 29 Nov and every run sees identical data (fixed seeds).
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from baby_sleep.db import make_engine
from baby_sleep.models import Baby, BabyMember, Base, Role, SleepSession, SleepSource, User
from baby_sleep.sleepstats.fake import FAKE_NOTE, Profile, generate
from baby_sleep.sleepstats.store import recompute_all, window_summaries
from baby_sleep.sleepstats.windows import WindowSummary

NOW = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
LAST_NIGHT = date(2026, 11, 29)
TZ = ZoneInfo("Asia/Jerusalem")


@dataclass(frozen=True)
class Scenario:
    id: str
    name: str
    age_months: float
    profile: Profile = Profile.NORMAL
    days: int = 30
    seed: int = 1
    bedtime_drift_min_per_day: float = 0.0
    wakings_drift_per_day: float = 0.0
    description: str = ""


SCENARIOS: dict[str, Scenario] = {
    s.id: s
    for s in [
        Scenario("early7", "Maya", 7, Profile.EARLY_WAKING, seed=11, description="up ~05:00"),
        Scenario("shortnaps5", "Noa", 5, Profile.SHORT_NAPS, seed=12, description="30-40 min naps"),
        Scenario("wakings10", "Lia", 10, Profile.MANY_WAKINGS, seed=13, description="3-5 wakings"),
        Scenario("normal14", "Tom", 14, Profile.NORMAL, seed=14, description="no problem"),
        Scenario("young2", "Ari", 2, Profile.NORMAL, seed=15, description="under 4 months"),
        Scenario(
            "drift_later8",
            "Dan",
            8,
            seed=16,
            bedtime_drift_min_per_day=3.0,
            description="bedtime ~90 min later over the month",
        ),
        Scenario(
            "fewer_wakings9",
            "Yael",
            9,
            Profile.MANY_WAKINGS,
            seed=17,
            wakings_drift_per_day=-0.1,
            description="wakings drop from ~4 to ~1",
        ),
        Scenario("sparse6", "Omer", 6, days=3, seed=18, description="only 3 days logged"),
        Scenario("empty7", "Shira", 7, days=0, seed=19, description="nothing logged"),
    ]
}


def scenario_for(age_months: float, profile: Profile) -> Scenario:
    """Ad-hoc scenario (used by the advice suite: one baby per age/problem)."""
    sid = f"adhoc-{age_months:g}-{profile.value}"
    return SCENARIOS.get(sid) or Scenario(sid, "Maya", age_months, profile, seed=99)


class World:
    """A throwaway SQLite database holding the scenario babies."""

    def __init__(self, path: str) -> None:
        self.engine: Engine = make_engine(f"sqlite:///{path}")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self._babies: dict[str, Baby] = {}
        self._summaries: dict[str, list[WindowSummary]] = {}

    def baby(self, sc: Scenario) -> Baby:
        if sc.id in self._babies:
            return self._babies[sc.id]
        birth = NOW - timedelta(days=round(sc.age_months * 30.4375))
        baby = Baby(name=sc.name, birth_date=birth, timezone=str(TZ))
        self.db.add(baby)
        self.db.flush()
        if sc.days > 0:
            first = LAST_NIGHT - timedelta(days=sc.days - 1)
            for sl in generate(
                first,
                sc.days,
                max(0.5, sc.age_months - sc.days / 30.4375),
                TZ,
                sc.profile,
                seed=sc.seed,
                bedtime_drift_min_per_day=sc.bedtime_drift_min_per_day,
                wakings_drift_per_day=sc.wakings_drift_per_day,
            ):
                if sl.end <= NOW:
                    self.db.add(
                        SleepSession(
                            baby_id=baby.id,
                            start_at=sl.start,
                            end_at=sl.end,
                            source=SleepSource.MANUAL,
                            notes=FAKE_NOTE,
                        )
                    )
            self.db.flush()
            recompute_all(self.db, baby)
        self.db.commit()
        self._babies[sc.id] = baby
        return baby

    def new_parent(self, sc: Scenario) -> User:
        """A fresh parent per eval item, so conversations never leak into each other."""
        baby = self.baby(sc)
        user = User(email=f"eval-{uuid.uuid4().hex[:10]}@example.com", display_name="Eval")
        self.db.add(user)
        self.db.flush()
        self.db.add(BabyMember(baby_id=baby.id, user_id=user.id, role=Role.PARENT))
        self.db.commit()
        return user

    def summaries(self, sc: Scenario) -> list[WindowSummary]:
        if sc.id not in self._summaries:
            self._summaries[sc.id] = window_summaries(self.db, self.baby(sc), NOW)
        return self._summaries[sc.id]

    def close(self) -> None:
        self.db.close()
        self.engine.dispose()
