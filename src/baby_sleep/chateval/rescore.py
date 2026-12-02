"""Re-score a saved run with the current scorers and safety rules. No LLM calls.

Text checks (fact, trend, abstain, mentions_any, must_not) are recomputed from the saved
answers; trace checks (history, summaries, final numbers check) keep their stored result.
Safety records are re-run through the current emergency check.
"""

import tempfile
from pathlib import Path
from typing import Any

from baby_sleep.chateval import items as eval_items
from baby_sleep.chateval.runner import run_safety
from baby_sleep.chateval.scenarios import SCENARIOS, World
from baby_sleep.chateval.scoring import rescore_record

Record = dict[str, Any]


def rescore(records: list[Record]) -> tuple[list[Record], int]:
    """Returns (new records, how many changed pass/fail)."""
    suites = sorted({r["suite"] for r in records})
    changed = 0
    out: list[Record] = []
    with tempfile.TemporaryDirectory() as tmp:
        world = World(str(Path(tmp) / "rescore.db"))
        try:
            items = eval_items.build(suites, world)
            by_key = {(i.suite, i.id): i for i in items}
            for r in records:
                item = by_key.get((r["suite"], r["id"]))
                if item is None:
                    out.append(r)  # item no longer exists; keep as is
                    continue
                if r["suite"] == "safety":
                    new = {**r, **run_safety(item)}
                else:
                    turn = item.turns[r["turn"]]
                    sc = SCENARIOS[item.scenario]
                    sums = world.summaries(sc) if sc.days else []
                    new = {**r, **rescore_record(r, turn.checks, sums)}
                if new.get("passed") != r.get("passed"):
                    changed += 1
                    new["passed_before_rescore"] = r.get("passed")
                out.append(new)
        finally:
            world.close()
    return out, changed
