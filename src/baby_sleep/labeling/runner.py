"""Run each configured LLM rater over the question bank and save its labels.

Each rater writes ``<out_dir>/<rater_id>.jsonl``, one line per question. Runs are
resumable: a question that already has a successful line is skipped, so a run that hits a
free-tier rate limit can simply be started again later.
"""

import json
import os
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from pydantic import BaseModel, Field

from baby_sleep.labeling.rubric import RUBRIC_VERSION, ParseError, build_messages, parse_labels
from baby_sleep.llm.gate import NoFamilyData, send
from baby_sleep.llm.provider import LLMError, LLMProvider, Message, OpenAICompatibleProvider

# ---------- configuration ----------


class RaterConfig(BaseModel):
    id: str  # file name and column label, e.g. "gemini_flash"
    base_url: str  # OpenAI-compatible endpoint
    api_key_env: str  # name of the environment variable holding the key (never the key)
    model: str
    temperature: float = 0.0
    max_tokens: int = 1200
    min_interval_s: float = 4.0  # pause between calls, to stay under free-tier limits
    max_retries: int = 3
    repeat_of: str | None = None  # set on a second run of the same model (self-consistency)
    blind: bool = True  # False for labels made while seeing the draft's own flags


class RaterFile(BaseModel):
    raters: list[RaterConfig] = Field(min_length=1)


def load_config(path: Path) -> RaterFile:
    import yaml  # optional dependency: uv sync --group labeling

    with path.open(encoding="utf-8") as f:
        return RaterFile.model_validate(yaml.safe_load(f))


def make_provider(cfg: RaterConfig) -> LLMProvider:
    key = os.environ.get(cfg.api_key_env, "")
    if not key:
        raise LLMError(f"environment variable {cfg.api_key_env} is not set (rater {cfg.id})")
    return OpenAICompatibleProvider(cfg.base_url, key, timeout_s=90.0)


# ---------- the question bank ----------

HIDDEN_SOURCE_TYPES = {"convention", "card"}


class BankRow(BaseModel):
    id: str
    question: str
    age_months: float | None
    draft: str
    sources: list[str]  # source titles, as shown to raters


def load_bank(xlsx: Path) -> list[BankRow]:
    """Read the blind fields from the Questions sheet (plus source titles from Sources)."""
    wb = load_workbook(xlsx, read_only=True, data_only=True)
    titles: dict[str, str] = {}
    hidden: set[str] = set()
    if "Sources" in wb.sheetnames:
        rows = wb["Sources"].iter_rows(values_only=True)
        header = [str(h) for h in next(rows)]
        i_id, i_title = header.index("Source id"), header.index("Title")
        i_type = header.index("Type") if "Type" in header else None
        for r in rows:
            if not r[i_id]:
                continue
            titles[str(r[i_id])] = str(r[i_title])
            # "convention" and internal repo cards would tell the rater how the draft rated
            # its own evidence, which is one of the labels we want judged independently.
            if i_type is not None and r[i_type] in HIDDEN_SOURCE_TYPES:
                hidden.add(str(r[i_id]))
    rows = wb["Questions"].iter_rows(values_only=True)
    header = [str(h) for h in next(rows)]
    col = {name: header.index(name) for name in header}
    out = []
    for r in rows:
        if not r[col["ID"]]:
            continue
        ids = [s.strip() for s in str(r[col["Source ids"]] or "").split(",") if s.strip()]
        age = r[col["Age (months)"]]
        out.append(
            BankRow(
                id=str(r[col["ID"]]),
                question=str(r[col["Question (paraphrased)"]]),
                age_months=float(age) if age is not None else None,
                draft=str(r[col["Draft answer"]]),
                sources=[titles.get(s, s) for s in ids if s not in hidden],
            )
        )
    return out


# ---------- labelling ----------


def _done_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    done = set()
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rec = json.loads(line)
                if rec.get("error") is None:
                    done.add(rec["id"])
    return done


def label_one(provider: LLMProvider, cfg: RaterConfig, row: BankRow) -> dict[str, Any]:
    """Call the rater, retrying on API errors and once on an unparseable reply."""
    messages = build_messages(row.question, row.age_months, row.draft, row.sources)
    record: dict[str, Any] = {
        "id": row.id,
        "rater": cfg.id,
        "model": cfg.model,
        "rubric": RUBRIC_VERSION,
    }
    last_error = ""
    for attempt in range(cfg.max_retries + 1):
        try:
            result = send(
                provider,
                messages,
                cfg.model,
                cfg.max_tokens,
                cfg.temperature,
                redactor=NoFamilyData(),  # our own question bank
            )
        except LLMError as e:
            last_error = str(e)
            time.sleep(min(60.0, 5.0 * 2**attempt))  # back off: 5, 10, 20... seconds
            continue
        try:
            labels = parse_labels(result.text)
        except ParseError as e:
            last_error = f"{e} | reply: {result.text[:300]}"
            messages = [
                *messages,
                Message(role="assistant", content=result.text),
                Message(
                    role="user",
                    content=f"That reply was not valid: {e}. Return only the JSON object.",
                ),
            ]
            continue
        record.update(labels.model_dump())
        record.update(
            error=None,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            latency_ms=result.latency_ms,
        )
        return record
    record["error"] = last_error or "unknown error"
    return record


def run_rater(
    cfg: RaterConfig,
    bank: Iterable[BankRow],
    out_dir: Path,
    provider: LLMProvider | None = None,
    limit: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> int:
    """Label every not-yet-labelled row; returns how many rows were attempted."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{cfg.id}.jsonl"
    done = _done_ids(path)
    todo = [r for r in bank if r.id not in done][:limit]
    if not todo:
        log(f"{cfg.id}: nothing to do ({len(done)} already labelled)")
        return 0
    provider = provider or make_provider(cfg)
    with path.open("a", encoding="utf-8") as f:
        for n, row in enumerate(todo, 1):
            rec = label_one(provider, cfg, row)
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            status = "ok" if rec["error"] is None else f"ERROR {rec['error'][:80]}"
            log(f"{cfg.id} [{n}/{len(todo)}] {row.id}: {status}")
            if n < len(todo):
                sleep(cfg.min_interval_s)
    return len(todo)


# ---------- labels made elsewhere (e.g. the Gemini pass done in a chat) ----------

SHEET_COLUMNS = {
    "verdict": "Verdict",
    "correct": "Correct?",
    "safety_concern": "Safety concern",
    "refer_to_doctor": "Should refer to doctor",
    "age_appropriate": "Age-appropriate",
    "priority": "Priority (how often asked)",
    "evidence_level": "Evidence level",
    "missing_points": "Missing points",
}


def import_sheet_labels(xlsx: Path, rater_id: str, out_dir: Path) -> int:
    """Turn the review columns of a labelled workbook into a rater file."""
    wb = load_workbook(xlsx, read_only=True, data_only=True)
    rows = wb["Questions"].iter_rows(values_only=True)
    header = [str(h) for h in next(rows)]
    col = {name: header.index(name) for name in header}
    out_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    with (out_dir / f"{rater_id}.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            if not r[col["ID"]]:
                continue
            rec: dict[str, Any] = {
                "id": str(r[col["ID"]]),
                "rater": rater_id,
                "model": "imported",
                "rubric": "sheet",
                "reasoning": "",
                "error": None,
            }
            for key, name in SHEET_COLUMNS.items():
                v = r[col[name]] if name in col else None
                rec[key] = str(v) if v not in (None, "") else None
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    return n
