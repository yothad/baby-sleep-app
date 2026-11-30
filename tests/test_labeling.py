import json
import math

import pytest

from baby_sleep.labeling.agreement import (
    cohen_kappa,
    fleiss_kappa,
    krippendorff_alpha,
    majority,
    percent_agreement,
)
from baby_sleep.labeling.report import RaterInfo, build_report, load_rater_file
from baby_sleep.labeling.rubric import ParseError, parse_labels
from baby_sleep.labeling.runner import BankRow, RaterConfig, run_rater
from baby_sleep.llm.provider import FakeProvider

# ---------- statistics, checked against published worked examples ----------


def test_cohen_kappa_textbook_example():
    # 50 items: both yes 20, A yes/B no 5, A no/B yes 10, both no 15 -> kappa = 0.4
    a = ["Y"] * 25 + ["N"] * 25
    b = ["Y"] * 20 + ["N"] * 5 + ["Y"] * 10 + ["N"] * 15
    assert cohen_kappa(a, b) == pytest.approx(0.4)


def test_weighted_kappa_counts_near_misses_less():
    order = ["Low", "Medium", "High"]
    a = ["Low", "Medium", "High", "High", "Low", "Medium"]
    near = ["Medium", "Medium", "High", "Medium", "Low", "Medium"]  # off by one step
    far = ["High", "Medium", "High", "Low", "Low", "Medium"]  # off by two steps
    assert cohen_kappa(a, near, order, "quadratic") > cohen_kappa(a, far, order, "quadratic")


def test_cohen_kappa_drops_missing_and_handles_single_label():
    assert cohen_kappa(["Y", None, "N"], ["Y", "N", "N"]) == pytest.approx(1.0)
    assert math.isnan(cohen_kappa(["Y", "Y"], ["Y", "Y"]))  # nothing beyond chance to measure


FLEISS_EXAMPLE = [  # 10 items, 14 raters, counts per category (Fleiss 1971 style example)
    [0, 0, 0, 0, 14],
    [0, 2, 6, 4, 2],
    [0, 0, 3, 5, 6],
    [0, 3, 9, 2, 0],
    [2, 2, 8, 1, 1],
    [7, 7, 0, 0, 0],
    [3, 2, 6, 3, 0],
    [2, 5, 3, 2, 2],
    [6, 5, 2, 1, 0],
    [0, 2, 2, 3, 7],
]


def test_fleiss_kappa_worked_example():
    cats = ["1", "2", "3", "4", "5"]
    ratings = [
        [c for c, n in zip(cats, row, strict=True) for _ in range(n)] for row in FLEISS_EXAMPLE
    ]
    assert fleiss_kappa(ratings, cats) == pytest.approx(0.210, abs=0.001)


# Krippendorff (2011), "Computing Krippendorff's alpha": 4 coders x 12 units, None = missing
_K = {
    "A": [1, 2, 3, 3, 2, 1, 4, 1, 2, None, None, None],
    "B": [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, None, 3],
    "C": [None, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, None],
    "D": [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, None],
}
K_RATINGS = [
    [None if v is None else str(v) for v in unit] for unit in zip(*_K.values(), strict=True)
]


def test_krippendorff_alpha_nominal_worked_example():
    assert krippendorff_alpha(K_RATINGS, "nominal") == pytest.approx(0.743, abs=0.001)


def test_krippendorff_alpha_ordinal_worked_example():
    order = ["1", "2", "3", "4", "5"]
    assert krippendorff_alpha(K_RATINGS, "ordinal", order) == pytest.approx(0.815, abs=0.001)


def test_krippendorff_alpha_edge_cases():
    assert krippendorff_alpha([["a", "a"], ["b", "b"]]) == pytest.approx(1.0)
    assert math.isnan(krippendorff_alpha([["a", "a"], ["a", "a"]]))
    with pytest.raises(ValueError):
        krippendorff_alpha([["a", "b"]], "ordinal")


def test_percent_agreement_and_majority():
    assert percent_agreement([["Y", "Y", "N"], ["N", "N", None]]) == pytest.approx(2 / 4)
    assert majority(["Y", "Y", "N"]) == ("Y", False)
    assert majority(["Y", "Y", None]) == ("Y", True)
    assert majority(["Y", "N"]) == (None, False)


# ---------- rubric parsing ----------

GOOD = {
    "reasoning": "Accurate and safe.",
    "verdict": "Approve",
    "correct": "Correct",
    "safety_concern": "No",
    "refer_to_doctor": "No",
    "age_appropriate": "Yes",
    "priority": "High",
    "evidence_level": "Guideline",
    "missing_points": "",
}


def test_parse_labels_accepts_fenced_json():
    labels = parse_labels("Here you go:\n```json\n" + json.dumps(GOOD) + "\n```")
    assert labels.verdict == "Approve"


def test_parse_labels_rejects_labels_outside_rubric():
    with pytest.raises(ParseError):
        parse_labels(json.dumps({**GOOD, "verdict": "Maybe"}))
    with pytest.raises(ParseError):
        parse_labels("no json here")


# ---------- runner and report, offline ----------


def _bank(n: int = 4) -> list[BankRow]:
    return [
        BankRow(id=f"Q{i:03d}", question=f"q{i}", age_months=6, draft=f"a{i}", sources=["NHS"])
        for i in range(1, n + 1)
    ]


def _cfg(rid: str, **kw) -> RaterConfig:
    return RaterConfig(id=rid, base_url="http://x", api_key_env="X", model="m", **kw)


def test_run_rater_writes_labels_and_resumes(tmp_path):
    fake = FakeProvider(reply=json.dumps(GOOD))
    bank = _bank()
    cfg = _cfg("r1")
    assert (
        run_rater(cfg, bank, tmp_path, provider=fake, sleep=lambda s: None, log=lambda m: None) == 4
    )
    assert (
        run_rater(cfg, bank, tmp_path, provider=fake, sleep=lambda s: None, log=lambda m: None) == 0
    )
    recs = load_rater_file(tmp_path / "r1.jsonl")
    assert set(recs) == {b.id for b in bank}
    assert recs["Q001"]["verdict"] == "Approve"
    # the rater saw only blind fields
    sent = fake.calls[0][0][1].content
    assert "q1" in sent and "a1" in sent and "Coverage" not in sent


def test_run_rater_records_unparseable_reply_as_error(tmp_path):
    cfg = _cfg("bad", max_retries=1)
    fake = FakeProvider(reply="sorry, no")
    run_rater(cfg, _bank(1), tmp_path, provider=fake, sleep=lambda s: None, log=lambda m: None)
    line = json.loads((tmp_path / "bad.jsonl").read_text().splitlines()[0])
    assert line["error"]
    assert load_rater_file(tmp_path / "bad.jsonl") == {}  # errors are retried next run


def test_build_report_flags_disagreements(tmp_path):
    bank = _bank(4)

    def recs(verdicts):
        return {
            b.id: {**GOOD, "id": b.id, "verdict": v, "error": None}
            for b, v in zip(bank, verdicts, strict=True)
        }

    records = {
        "a": recs(["Approve", "Approve", "Edit", "Reject"]),
        "b": recs(["Approve", "Edit", "Edit", "Reject"]),
        "c": recs(["Approve", "Approve", "Edit", "Approve"]),
    }
    raters = [RaterInfo(id="a"), RaterInfo(id="b"), RaterInfo(id="c")]
    text = build_report(records, raters, bank, tmp_path, n_boot=50)
    assert "verdict" in text
    flagged = (tmp_path / "disagreements.csv").read_text().splitlines()
    assert len(flagged) == 1 + 2  # header + Q002 and Q004
    silver = [json.loads(x) for x in (tmp_path / "silver_labels.jsonl").read_text().splitlines()]
    assert silver[1]["verdict"] == "Approve" and silver[1]["verdict_unanimous"] is False
