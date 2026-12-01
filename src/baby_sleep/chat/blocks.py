"""Fit context blocks into a token budget and map them to template slots."""

from baby_sleep.chat.contracts import ContextBlock

# Which slot each block kind fills. Several blocks of one kind are joined in order.
SLOT_FOR_KIND = {
    "rules": "safety_rules",
    "profile": "baby_profile",
    "age_band": "age_band",
    "sleep": "sleep_data",
    "now": "now",
}
EMPTY = "(none)"


def fit_to_budget(
    blocks: list[ContextBlock], budget_tokens: int
) -> tuple[list[ContextBlock], list[ContextBlock]]:
    """Keep priority-0 blocks always, then the lowest priority numbers first, until the
    budget is used. Returns (kept in original order, dropped)."""
    keep_ids: set[int] = set()
    used = 0
    for i, b in sorted(enumerate(blocks), key=lambda x: x[1].priority):
        if b.priority == 0 or used + b.tokens_est <= budget_tokens:
            keep_ids.add(i)
            used += b.tokens_est
    kept = [b for i, b in enumerate(blocks) if i in keep_ids]
    dropped = [b for i, b in enumerate(blocks) if i not in keep_ids]
    return kept, dropped


def to_slots(blocks: list[ContextBlock]) -> dict[str, str]:
    slots = {slot: "" for slot in SLOT_FOR_KIND.values()}
    for b in blocks:
        slot = SLOT_FOR_KIND[b.kind]
        slots[slot] = f"{slots[slot]}\n{b.text}" if slots[slot] else b.text
    return {k: (v or EMPTY) for k, v in slots.items()}
