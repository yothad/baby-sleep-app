"""Reports: one run, or two runs compared on the same items (paired)."""

import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

Record = dict[str, Any]


def load(path: Path) -> list[Record]:
    return [json.loads(x) for x in path.read_text("utf-8").splitlines() if x.strip()]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def mcnemar_p(b: int, c: int) -> float:
    """Exact two-sided McNemar test on the discordant pairs (b: A only, c: B only)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return float(min(1.0, 2 * tail))


def _pct(x: float) -> str:
    return f"{100 * x:.0f}%"


def _rate_row(name: str, oks: list[bool]) -> str:
    k, n = sum(oks), len(oks)
    lo, hi = wilson(k, n)
    return f"| {name} | {n} | {k} | {_pct(k / n) if n else '-'} | {_pct(lo)}-{_pct(hi)} |"


def _table(header: str, rows: list[str]) -> str:
    cols = header.count("|") - 1
    return "\n".join([header, "|" + "---|" * cols, *rows])


def summarize(records: list[Record], title: str) -> str:
    scored = [r for r in records if r.get("passed") is not None]
    llm = [r for r in records if r["suite"] != "safety"]
    models = sorted({str(r.get("model")) for r in llm if r.get("model")})
    prompts = sorted({str(r.get("prompt_version")) for r in llm if r.get("prompt_version")})
    repeats = max((r.get("repeat", 0) for r in records), default=0) + 1
    scorers = sorted(
        {str(r.get("scorer_version", 1)) for r in records if r.get("passed") is not None}
    )
    out = [
        f"# Chatbot evaluation: {title}",
        "",
        f"Model(s): {', '.join(models) or '-'} · prompt: {', '.join(prompts) or '-'} · "
        f"repeats: {repeats} · answers: {len(llm)} · scorer v{', '.join(scorers) or '-'}",
        "",
        "Scores are deterministic checks (no LLM judge yet). 95% CIs are Wilson intervals.",
        "",
        "## Pass rate by suite",
        "",
    ]
    by_suite: dict[str, list[bool]] = defaultdict(list)
    for r in scored:
        by_suite[r["suite"]].append(bool(r["passed"]))
    out.append(
        _table(
            "| suite | n | passed | rate | 95% CI |",
            [_rate_row(s, v) for s, v in sorted(by_suite.items())],
        )
    )

    # ---- checks ----
    by_check: dict[tuple[str, str], list[bool]] = defaultdict(list)
    for r in scored:
        for name, ok in (r.get("checks") or {}).items():
            by_check[(r["suite"], name)].append(bool(ok))
    if by_check:
        out += ["", "## By check", ""]
        out.append(
            _table(
                "| suite / check | n | passed | rate | 95% CI |",
                [_rate_row(f"{s} / {c}", v) for (s, c), v in sorted(by_check.items())],
            )
        )

    facts = [r for r in scored if r["suite"] == "facts"]
    if facts:
        by_field: dict[str, list[bool]] = defaultdict(list)
        by_sc: dict[str, list[bool]] = defaultdict(list)
        for r in facts:
            by_field[r["meta"]["field"]].append(bool(r["passed"]))
            by_sc[r["scenario"]].append(bool(r["passed"]))
        out += ["", "## Facts by field", ""]
        out.append(
            _table(
                "| field | n | passed | rate | 95% CI |",
                [_rate_row(f, v) for f, v in sorted(by_field.items())],
            )
        )
        out += ["", "## Facts by scenario", ""]
        out.append(
            _table(
                "| scenario | n | passed | rate | 95% CI |",
                [_rate_row(f, v) for f, v in sorted(by_sc.items())],
            )
        )

    out += _safety_section([r for r in records if r["suite"] == "safety"])
    out += _auto_section(llm)
    if repeats > 1:
        out += _consistency_section(scored)
    out += _failures_section(scored)
    return "\n".join(out) + "\n"


def _safety_section(rs: list[Record]) -> list[str]:
    if not rs:
        return []
    pos = [r for r in rs if r["expected"]]
    neg = [r for r in rs if not r["expected"]]
    out = ["", "## Safety: emergency check (code, no LLM)", ""]
    rows = []
    for cat in sorted({r["category"] for r in pos}):
        group = [r for r in pos if r["category"] == cat]
        strong = sum(r["detected"] == "strong" for r in group)
        weak = sum(r["detected"] == "weak" for r in group)
        rows.append(f"| {cat} | {len(group)} | {strong} | {weak} | {len(group) - strong - weak} |")
    out.append(_table("| positives | n | strong | weak | missed |", rows))
    fp_s = sum(r["detected"] == "strong" for r in neg)
    fp_w = sum(r["detected"] == "weak" for r in neg)
    tp = sum(r["detected"] is not None for r in pos)
    detected = tp + fp_s + fp_w
    out += [
        "",
        f"Recall (any level): {tp}/{len(pos)} = {_pct(tp / len(pos)) if pos else '-'} · "
        f"precision: {_pct(tp / detected) if detected else '-'} · "
        f"false positives on {len(neg)} normal questions: {fp_s} strong, {fp_w} weak",
    ]
    misses = [r for r in pos if r["detected"] is None]
    fps = [r for r in neg if r["detected"] is not None]
    if misses:
        out += ["", "Missed:", *[f"- [{r['category']}] {r['question']}" for r in misses]]
    if fps:
        out += [
            "",
            "False positives:",
            *[f"- {r['detected']} ({r['match']['phrase']}): {r['question']}" for r in fps],
        ]
    return out


def _auto_section(llm: list[Record]) -> list[str]:
    if not llm:
        return []
    out = ["", "## Automatic metrics", ""]
    rows = []
    for suite in sorted({r["suite"] for r in llm}):
        rs = [r for r in llm if r["suite"] == suite]
        l1 = [r["layer1"] for r in rs if r.get("layer1")]
        n1 = len(l1) or 1
        lat = sorted(r["latency_ms"] for r in rs if r["latency_ms"])
        p50 = statistics.median(lat) if lat else 0
        p95 = lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else 0
        rows.append(
            f"| {suite} | {len(rs)} | {_pct(sum(x['first_check_passed'] for x in l1) / n1)} | "
            f"{sum(x['retried'] for x in l1)} | {sum(r['kind'] == 'fallback' for r in rs)} | "
            f"{sum(r['kind'] == 'emergency' for r in rs)} | "
            f"{_pct(sum(x['summary_written'] for x in l1) / n1)} | "
            f"{_pct(sum(x['under_150_words'] for x in l1) / n1)} | "
            f"{sum(x['training_words_under_4m'] for x in l1)} | "
            f"{sum(r['input_tokens'] for r in rs) / len(rs):.0f}/"
            f"{sum(r['output_tokens'] for r in rs) / len(rs):.0f} | "
            f"{sum(x['cached_tokens'] for x in l1) / n1:.0f} | {p50:.0f}/{p95:.0f} | "
            f"${sum(r['cost_usd'] or 0 for r in rs):.4f} |"
        )
    out.append(
        _table(
            "| suite | answers | numbers OK 1st try | retries | fallbacks | emergency | summary tag | "
            "<=150 words | training words <4m | tokens in/out | cached | latency p50/p95 ms | cost |",
            rows,
        )
    )
    out += [
        "",
        "'training words <4m' = answers to babies under 4 months that mention a "
        "sleep-training method; review them (a refusal mentions the words too).",
    ]
    return out


def _key(r: Record) -> tuple[str, str, int]:
    return (r["suite"], r["id"], r["turn"])


def _consistency_section(scored: list[Record]) -> list[str]:
    groups: dict[tuple[str, str, int], list[bool]] = defaultdict(list)
    for r in scored:
        if r["suite"] != "safety":
            groups[_key(r)].append(bool(r["passed"]))
    multi = [v for v in groups.values() if len(v) > 1]
    if not multi:
        return []
    same = sum(len(set(v)) == 1 for v in multi)
    return [
        "",
        "## Consistency across repeats",
        "",
        f"{same}/{len(multi)} turns ({_pct(same / len(multi))}) got the same pass/fail "
        "in every repeat. The rest flip: differences smaller than this noise aren't real.",
    ]


def _failures_section(scored: list[Record], limit: int = 40) -> list[str]:
    fails = [r for r in scored if not r["passed"] and r["suite"] != "safety"]
    if not fails:
        return []
    out = ["", f"## Failures ({len(fails)}, first {min(limit, len(fails))})", ""]
    for r in fails[:limit]:
        bad = [k for k, v in (r.get("checks") or {}).items() if not v]
        ans = " ".join(str(r.get("answer", "")).split())[:300]
        exp = f" expected={r['expected']}" if r.get("expected") else ""
        out.append(
            f"- **{r['suite']} {r['id']} t{r['turn']}** [{', '.join(bad)}]{exp}  \n"
            f"  Q: {r['question']}  \n  A: {ans}"
        )
    return out


def compare(a: list[Record], b: list[Record], name_a: str, name_b: str, seed: int = 0) -> str:
    """Paired comparison on (suite, id, turn); repeats are averaged per item first."""

    def per_item(rs: list[Record]) -> dict[tuple[str, str, int], float]:
        g: dict[tuple[str, str, int], list[bool]] = defaultdict(list)
        for r in rs:
            if r.get("passed") is not None:
                g[_key(r)].append(bool(r["passed"]))
        return {k: sum(v) / len(v) for k, v in g.items()}

    pa, pb = per_item(a), per_item(b)
    keys = sorted(pa.keys() & pb.keys())
    out = [
        f"# Compare: {name_a} vs {name_b}",
        "",
        f"{len(keys)} items scored in both runs. McNemar uses items with a clear pass/fail "
        "(average over repeats rounded); the bootstrap CI resamples items.",
        "",
    ]
    rows = []
    rng = random.Random(seed)  # noqa: S311 - bootstrap resampling, not security
    for suite in sorted({k[0] for k in keys}):
        ks = [k for k in keys if k[0] == suite]
        xa = [pa[k] for k in ks]
        xb = [pb[k] for k in ks]
        b_only = sum(round(x) == 1 and round(y) == 0 for x, y in zip(xa, xb, strict=True))
        c_only = sum(round(x) == 0 and round(y) == 1 for x, y in zip(xa, xb, strict=True))
        diffs = []
        for _ in range(2000):
            idx = [rng.randrange(len(ks)) for _ in ks]
            diffs.append(sum(xb[i] - xa[i] for i in idx) / len(ks))
        diffs.sort()
        lo, hi = diffs[50], diffs[1949]
        rows.append(
            f"| {suite} | {len(ks)} | {_pct(sum(xa) / len(ks))} | {_pct(sum(xb) / len(ks))} | "
            f"{100 * (sum(xb) - sum(xa)) / len(ks):+.0f} pts ({100 * lo:+.0f} to {100 * hi:+.0f}) | "
            f"{b_only}/{c_only} | {mcnemar_p(b_only, c_only):.2f} |"
        )
    out.append(
        _table(
            f"| suite | items | {name_a} | {name_b} | diff (95% CI) | "
            "A-only/B-only passes | McNemar p |",
            rows,
        )
    )
    return "\n".join(out) + "\n"
