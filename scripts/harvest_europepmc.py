"""
Harvest open-access infant/toddler sleep research from Europe PMC for a RAG corpus.

Only keeps articles whose licence allows commercial reuse (CC BY, CC0, CC BY-SA, CC BY-ND),
so the corpus stays usable once the app has paid tiers. Every record keeps its licence,
DOI and citation so the chatbot can attribute answers.

Usage:
    pip install requests
    python harvest_europepmc.py --dry-run              # just count matches
    python harvest_europepmc.py --out corpus.jsonl     # download full text
    python harvest_europepmc.py --from-year 2010 --max 500

    python harvest_europepmc.py --types guideline,systematic_review,rct,review
    python harvest_europepmc.py --out corpus.jsonl --resume   # continue a stopped run

Output: one JSON object per line:
    {source_id, doc_type, topics, age_min_months, age_max_months,
     pmcid, doi, title, authors, journal, year, licence, pub_types, abstract,
     sections: [{heading, text}], source_url, fetched_at}

Topic and age tags are keyword-based and approximate; use them to filter retrieval,
not as ground truth. See docs/CORPUS.md.
"""

import argparse
import json
import re
import time
import xml.etree.ElementTree as ET
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import requests

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"
ALLOWED_LICENCES = {"cc by", "cc0", "cc by-sa", "cc by-nd"}

# Europe PMC sometimes answers slowly or with a temporary error. Without retries, one slow
# paper would stop a run of hundreds.
MAX_TRIES = 4
RETRY_STATUS = {429, 500, 502, 503, 504}

SLEEP_TERMS = [
    '"infant sleep"',
    '"baby sleep"',
    '"toddler sleep"',
    '"newborn sleep"',
    '"sleep training"',
    '"behavioral sleep intervention"',
    '"behavioural sleep intervention"',
    '"graduated extinction"',
    '"bedtime fading"',
    '"night waking"',
    '"night wakings"',
    '"sleep problems"',
    '"sleep duration"',
    '"sleep consolidation"',
    '"daytime naps"',
    '"bedtime routine"',
    '"sudden infant death"',
    "SIDS",
    "SUDI",
    '"bed-sharing"',
    '"bed sharing"',
    '"co-sleeping"',
    '"room sharing"',
    '"safe sleep"',
    '"sleep environment"',
    '"settling"',
]
CHILD_TERMS = [
    "infant*",
    "baby",
    "babies",
    "toddler*",
    "newborn*",
    "neonat*",
    '"early childhood"',
]

# Topic tags (match docs/CORPUS.md). Keyword match on title + abstract, case-insensitive.
TOPICS = {
    "normal_sleep": [
        "sleep duration",
        "sleep pattern",
        "sleep development",
        "circadian",
        "sleep consolidation",
        "nap",
        "sleep-wake",
    ],
    "safe_sleep": [
        "sudden infant death",
        "sids",
        "sudi",
        "safe sleep",
        "suffocation",
        "sleep position",
        "supine",
        "sleep environment",
    ],
    "settling_methods": [
        "extinction",
        "controlled comforting",
        "camping out",
        "bedtime fading",
        "sleep training",
        "behavioral intervention",
        "behavioural intervention",
        "settling",
    ],
    "night_waking": ["night waking", "night-waking", "night wakings", "awakenings"],
    "night_feeding": ["night feed", "breastfeed", "breast-feed", "formula", "feeding"],
    "bed_sharing": ["bed-sharing", "bed sharing", "co-sleeping", "cosleeping", "room sharing"],
    "red_flags": ["apnea", "apnoea", "snoring", "reflux", "sleep-disordered breathing"],
    "parent_wellbeing": [
        "maternal depression",
        "postnatal depression",
        "postpartum depression",
        "parental sleep",
        "maternal sleep",
        "parental mental health",
    ],
    "routines": ["bedtime routine", "sleep hygiene", "screen", "light exposure"],
}
AGE_WORDS = {  # word stem -> (min_months, max_months)
    "newborn": (0, 3),
    "neonat": (0, 1),
    "infant": (0, 12),
    "baby": (0, 12),
    "babies": (0, 12),
    "toddler": (12, 36),
    "preschool": (36, 60),
}
STUDY_TYPES = {  # Europe PMC pubType -> our doc_type, best first
    "practice guideline": "guideline",
    "guideline": "guideline",
    "systematic review": "systematic_review",
    "meta-analysis": "systematic_review",
    "randomized controlled trial": "rct",
    "clinical trial": "rct",
    "review": "review",
}
MONTH_RANGE = re.compile(r"(\d{1,2})\s*(?:-|\u2013|to)\s*(\d{1,2})[\s-]*months?", re.I)
MONTH_SINGLE = re.compile(r"(\d{1,2})[\s-]*months?[\s-]*old", re.I)


def get_with_retry(url: str, params: dict | None = None) -> requests.Response:
    """GET, trying again after a timeout, a lost connection or a temporary server error.

    Waits 2, 4, then 8 seconds between tries. After the last try the exception is raised, or
    the error response returned, for the caller to handle.
    """
    for attempt in range(1, MAX_TRIES + 1):
        try:
            r = requests.get(url, params=params, timeout=60)
            if r.status_code not in RETRY_STATUS or attempt == MAX_TRIES:
                return r
            problem = f"HTTP {r.status_code}"
        except (requests.Timeout, requests.ConnectionError) as e:
            if attempt == MAX_TRIES:
                raise
            problem = type(e).__name__
        wait = 2**attempt
        print(f"  {problem}, trying again in {wait} s ({attempt}/{MAX_TRIES - 1})...")
        time.sleep(wait)
    raise AssertionError("unreachable")


def tag_topics(text: str) -> list[str]:
    low = text.lower()
    return [t for t, words in TOPICS.items() if any(w in low for w in words)] or ["other"]


def tag_age(text: str) -> tuple[int | None, int | None]:
    """Rough age range in months from explicit 'X-Y months' mentions, else from age words."""
    nums: list[int] = []
    for a, b in MONTH_RANGE.findall(text):
        nums += [int(a), int(b)]
    nums += [int(a) for a in MONTH_SINGLE.findall(text)]
    nums = [n for n in nums if n <= 60]
    if nums:
        return min(nums), max(nums)
    low = text.lower()
    hits = [rng for w, rng in AGE_WORDS.items() if w in low]
    if not hits:
        return None, None
    return min(h[0] for h in hits), max(h[1] for h in hits)


def doc_type(pub_types: list[str]) -> str:
    low = [p.lower() for p in pub_types]
    for key, value in STUDY_TYPES.items():
        if any(key == p for p in low):
            return value
    return "research_article"


def build_query(from_year: int) -> str:
    sleep = " OR ".join(SLEEP_TERMS)
    child = " OR ".join(CHILD_TERMS)
    return (
        f"(TITLE_ABS:({sleep})) AND (TITLE_ABS:({child})) "
        f"AND OPEN_ACCESS:Y AND HAS_FT:Y AND PUB_YEAR:[{from_year} TO 3000]"
    )


def search(query: str, max_records: int | None):
    """Yield core metadata records, paging with cursorMark."""
    cursor = "*"
    seen = 0
    while True:
        r = get_with_retry(
            f"{BASE}/search",
            params={
                "query": query,
                "format": "json",
                "resultType": "core",
                "pageSize": 1000,
                "cursorMark": cursor,
            },
        )
        r.raise_for_status()
        data = r.json()
        if cursor == "*":
            print(f"Europe PMC hits (all OA licences): {data.get('hitCount')}")
        results = data.get("resultList", {}).get("result", [])
        if not results:
            return
        for rec in results:
            yield rec
            seen += 1
            if max_records and seen >= max_records:
                return
        nxt = data.get("nextCursorMark")
        if not nxt or nxt == cursor:
            return
        cursor = nxt
        time.sleep(0.5)


def licence_ok(rec) -> bool:
    return (rec.get("license") or "").strip().lower() in ALLOWED_LICENCES


def text_of(el) -> str:
    return " ".join("".join(el.itertext()).split())


def parse_jats(xml_text: str):
    """Return [{heading, text}] from the JATS <body>, skipping tables and figures."""
    # Europe PMC is a trusted source; stdlib expat does not resolve external entities.
    root = ET.fromstring(xml_text)  # noqa: S314
    body = root.find(".//body")
    if body is None:
        return []
    for tag in ("table-wrap", "fig", "disp-formula", "xref"):
        for parent in body.iter():
            for child in list(parent):
                if child.tag == tag:
                    parent.remove(child)

    sections = []

    def walk(sec, path):
        title_el = sec.find("title")
        heading = " > ".join(path + ([text_of(title_el)] if title_el is not None else []))
        paras = [text_of(p) for p in sec.findall("p")]
        paras = [p for p in paras if p]
        if paras:
            sections.append({"heading": heading, "text": "\n\n".join(paras)})
        new_path = path + ([text_of(title_el)] if title_el is not None else [])
        for sub in sec.findall("sec"):
            walk(sub, new_path)

    loose = [text_of(p) for p in body.findall("p") if text_of(p)]
    if loose:
        sections.append({"heading": "", "text": "\n\n".join(loose)})
    for sec in body.findall("sec"):
        walk(sec, [])
    return sections


def fetch_full_text(pmcid: str):
    """The paper's sections, or None if it can't be downloaded or read (the run goes on)."""
    try:
        r = get_with_retry(f"{BASE}/{pmcid}/fullTextXML")
    except requests.RequestException as e:
        print(f"  skipped {pmcid}: {type(e).__name__}")
        return None
    if r.status_code != 200:
        return None
    try:
        return parse_jats(r.text)
    except ET.ParseError:
        return None


def pub_types_of(rec) -> list[str]:
    pts = rec.get("pubTypeList", {}).get("pubType", [])
    return [pts] if isinstance(pts, str) else list(pts)


def to_record(rec, sections):
    pub_types = pub_types_of(rec)
    head = f"{rec.get('title') or ''} {rec.get('abstractText') or ''}"
    age_min, age_max = tag_age(head)
    return {
        "source_id": f"pmc:{rec.get('pmcid')}",
        "doc_type": doc_type(pub_types),
        "topics": tag_topics(head),
        "age_min_months": age_min,
        "age_max_months": age_max,
        "pmcid": rec.get("pmcid"),
        "doi": rec.get("doi"),
        "title": rec.get("title"),
        "authors": rec.get("authorString"),
        "journal": rec.get("journalInfo", {}).get("journal", {}).get("title"),
        "year": rec.get("pubYear"),
        "licence": rec.get("license"),
        "pub_types": pub_types,
        "abstract": rec.get("abstractText"),
        "sections": sections,
        "source_url": f"https://europepmc.org/article/PMC/{rec.get('pmcid')}",
        "fetched_at": datetime.now(UTC).isoformat(),
    }


def keep_complete_records(path: Path) -> set[str]:
    """Source ids already saved in ``path``, for --resume.

    A run that was stopped mid-write can leave half a line at the end; it is removed, so the
    paper is downloaded again.
    """
    if not path.exists():
        return set()
    good: list[str] = []
    ids: set[str] = set()
    lines = path.read_text(encoding="utf-8").split("\n")
    for line in lines:
        try:
            ids.add(json.loads(line)["source_id"])
        except (ValueError, KeyError, TypeError):
            continue
        good.append(line)
    path.write_text("".join(f"{line}\n" for line in good), encoding="utf-8")
    return ids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="europepmc_sleep_corpus.jsonl")
    ap.add_argument("--from-year", type=int, default=2005)
    ap.add_argument("--max", type=int, default=None, help="cap on records scanned")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--types",
        default="all",
        help="comma list of doc types to keep: guideline,systematic_review,rct,review,"
        "research_article (default: all)",
    )
    ap.add_argument(
        "--resume",
        action="store_true",
        help="keep the papers already in --out and download only the missing ones",
    )
    args = ap.parse_args()

    query = build_query(args.from_year)
    wanted = None if args.types == "all" else set(args.types.split(","))
    kept = skipped_licence = skipped_type = failed = 0
    licence_counts: dict[str, int] = {}
    type_counts: dict[str, int] = {}

    out_path = Path(args.out)
    done: set[str] = set()
    if not args.dry_run:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if args.resume:
            done = keep_complete_records(out_path)
            print(f"Already saved: {len(done)}")

    mode = "a" if args.resume else "w"
    sink = nullcontext(None) if args.dry_run else out_path.open(mode, encoding="utf-8")
    with sink as out:
        for rec in search(query, args.max):
            lic = (rec.get("license") or "none").lower()
            licence_counts[lic] = licence_counts.get(lic, 0) + 1
            if not licence_ok(rec) or not rec.get("pmcid"):
                skipped_licence += 1
                continue
            dtype = doc_type(pub_types_of(rec))
            if wanted and dtype not in wanted:
                skipped_type += 1
                continue
            type_counts[dtype] = type_counts.get(dtype, 0) + 1
            if args.dry_run:
                kept += 1
                continue
            if f"pmc:{rec['pmcid']}" in done:
                kept += 1
                continue
            sections = fetch_full_text(rec["pmcid"])
            time.sleep(0.2)
            if not sections:
                failed += 1
                continue
            out.write(json.dumps(to_record(rec, sections), ensure_ascii=False) + "\n")
            out.flush()  # so a stopped run keeps every paper downloaded so far
            kept += 1
            if kept % 50 == 0:
                print(f"  saved {kept} articles...")

    print("\nLicence breakdown of matches:")
    for lic, n in sorted(licence_counts.items(), key=lambda x: -x[1]):
        print(f"  {lic:12s} {n}")
    print("\nStudy types kept:")
    for t, n in sorted(type_counts.items(), key=lambda x: -x[1]):
        print(f"  {t:18s} {n}")
    print(f"\nKept (commercial-reuse licence): {kept}")
    print(f"Skipped (study type filter): {skipped_type}")
    print(f"Skipped (NC/no licence/no PMCID): {skipped_licence}")
    if not args.dry_run:
        print(f"Full text unavailable/unparseable: {failed}")
        print(f"Written to {args.out}")


if __name__ == "__main__":
    main()
