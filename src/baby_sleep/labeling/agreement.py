"""Inter-rater agreement statistics, written out by hand so each step is visible.

All functions take labels as plain strings and ignore missing values (``None``) where the
statistic allows it. When a statistic is undefined (for example every rater used the same
single label, so there is nothing to agree "beyond chance" about) it returns ``nan``.

* ``percent_agreement`` - share of rater pairs that gave the same label. Easy to read, but
  inflated when one label dominates.
* ``cohen_kappa``       - two raters. Optional linear/quadratic weights for ordered labels,
  so a near miss (Correct vs Partly correct) costs less than a full miss.
* ``fleiss_kappa``      - any number of raters, every item rated by all of them.
* ``krippendorff_alpha`` - any number of raters, tolerates missing ratings, supports
  nominal and ordinal labels. The headline number in the report.

Rough reading guide (Landis & Koch): < 0.4 weak, 0.4-0.6 moderate, 0.6-0.8 substantial,
> 0.8 almost perfect. Always read kappa next to raw agreement and label counts: when one
label covers ~90% of items, kappa can be low even though raters almost always agree.
"""

import math
from collections import Counter
from collections.abc import Callable, Sequence
from itertools import combinations
from typing import Literal

import numpy as np

Ratings = Sequence[Sequence[str | None]]  # ratings[item][rater]
Weights = Literal["none", "linear", "quadratic"]
Level = Literal["nominal", "ordinal"]


def _categories(ratings: Ratings, order: Sequence[str] | None) -> list[str]:
    seen = {v for row in ratings for v in row if v is not None}
    if order is None:
        return sorted(seen)
    unknown = seen - set(order)
    if unknown:
        raise ValueError(f"labels not in the given order: {sorted(unknown)}")
    return list(order)


def percent_agreement(ratings: Ratings) -> float:
    """Mean, over items, of the share of rater pairs that agree (missing ratings skipped)."""
    agree = total = 0
    for row in ratings:
        vals = [v for v in row if v is not None]
        for a, b in combinations(vals, 2):
            total += 1
            agree += a == b
    return agree / total if total else math.nan


def cohen_kappa(
    a: Sequence[str | None],
    b: Sequence[str | None],
    order: Sequence[str] | None = None,
    weights: Weights = "none",
) -> float:
    """Cohen's kappa for two raters; items where either rating is missing are dropped.

    kappa = 1 - sum(w * observed) / sum(w * expected), where w is the disagreement weight
    (0 on the diagonal). With w = 1 off the diagonal this is the textbook
    (p_o - p_e) / (1 - p_e).
    """
    if len(a) != len(b):
        raise ValueError("raters must label the same items")
    pairs = [(x, y) for x, y in zip(a, b, strict=True) if x is not None and y is not None]
    if not pairs:
        return math.nan
    if weights != "none" and order is None:
        raise ValueError("weighted kappa needs the label order")
    cats = _categories([[x, y] for x, y in pairs], order)
    k = len(cats)
    idx = {c: i for i, c in enumerate(cats)}
    observed = np.zeros((k, k))
    for x, y in pairs:
        observed[idx[x], idx[y]] += 1
    observed /= observed.sum()
    expected = np.outer(observed.sum(axis=1), observed.sum(axis=0))
    i, j = np.indices((k, k))
    if weights == "none":
        w = (i != j).astype(float)
    else:
        dist = np.abs(i - j) / max(k - 1, 1)
        w = dist if weights == "linear" else dist**2
    denom = float((w * expected).sum())
    if denom == 0:
        return math.nan
    return 1 - float((w * observed).sum()) / denom


def fleiss_kappa(ratings: Ratings, order: Sequence[str] | None = None) -> float:
    """Fleiss' kappa. Uses only items where every rater gave a label."""
    complete = [row for row in ratings if row and all(v is not None for v in row)]
    if not complete:
        return math.nan
    n = len(complete[0])
    if n < 2 or any(len(r) != n for r in complete):
        raise ValueError("Fleiss' kappa needs the same number (>= 2) of raters per item")
    cats = _categories(complete, order)
    counts = np.array([[Counter(row)[c] for c in cats] for row in complete], dtype=float)
    p_i = ((counts**2).sum(axis=1) - n) / (n * (n - 1))
    p_bar = p_i.mean()
    p_j = counts.sum(axis=0) / counts.sum()
    p_e = float((p_j**2).sum())
    if p_e == 1:
        return math.nan
    return float((p_bar - p_e) / (1 - p_e))


def krippendorff_alpha(
    ratings: Ratings, level: Level = "nominal", order: Sequence[str] | None = None
) -> float:
    """Krippendorff's alpha via the coincidence matrix.

    Items with fewer than two ratings carry no information about agreement and are skipped.
    alpha = 1 - D_observed / D_expected, with the squared distance between labels given by
    the level: nominal = 0 if equal else 1; ordinal = based on how many ratings fall
    between the two labels (so it needs ``order``).
    """
    if level == "ordinal" and order is None:
        raise ValueError("ordinal alpha needs the label order")
    cats = _categories(ratings, order)
    k = len(cats)
    idx = {c: i for i, c in enumerate(cats)}
    coinc = np.zeros((k, k))
    for row in ratings:
        vals = [idx[v] for v in row if v is not None]
        m = len(vals)
        if m < 2:
            continue
        n_u = np.bincount(vals, minlength=k).astype(float)
        pairs = np.outer(n_u, n_u) - np.diag(n_u)  # ordered pairs within the item
        coinc += pairs / (m - 1)
    n_c = coinc.sum(axis=1)
    n = n_c.sum()
    if n < 2:
        return math.nan
    if level == "nominal":
        delta = 1.0 - np.eye(k)
    else:
        delta = np.zeros((k, k))
        for c in range(k):
            for d in range(k):
                lo, hi = min(c, d), max(c, d)
                delta[c, d] = (n_c[lo : hi + 1].sum() - (n_c[c] + n_c[d]) / 2) ** 2
    d_obs = float((coinc * delta).sum())
    d_exp = float((np.outer(n_c, n_c) * delta).sum()) / (n - 1)
    if d_exp == 0:
        return math.nan
    return 1 - d_obs / d_exp


def bootstrap_ci(
    ratings: Ratings,
    stat: Callable[[Ratings], float],
    n_boot: int = 1000,
    seed: int = 0,
    level: float = 0.95,
) -> tuple[float, float]:
    """Percentile confidence interval by resampling items with replacement."""
    rng = np.random.default_rng(seed)
    rows = list(ratings)
    if not rows:
        return (math.nan, math.nan)
    values = []
    for _ in range(n_boot):
        sample = [rows[i] for i in rng.integers(0, len(rows), len(rows))]
        v = stat(sample)
        if not math.isnan(v):
            values.append(v)
    if not values:
        return (math.nan, math.nan)
    tail = (1 - level) / 2 * 100
    lo, hi = np.percentile(values, [tail, 100 - tail])
    return (float(lo), float(hi))


def majority(labels: Sequence[str | None]) -> tuple[str | None, bool]:
    """Most common label and whether it was unanimous. Ties return (None, False)."""
    vals = [v for v in labels if v is not None]
    if not vals:
        return (None, False)
    top = Counter(vals).most_common()
    if len(top) > 1 and top[0][1] == top[1][1]:
        return (None, False)
    return (top[0][0], len(top) == 1)
