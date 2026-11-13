"""Every piece of text in the phone app exists in both Hebrew and English."""

import json
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"


def _load(lang: str) -> dict[str, str]:
    data: dict[str, str] = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    return data


def _keys_used() -> set[str]:
    js = (STATIC / "app.js").read_text("utf-8")
    html = (STATIC / "index.html").read_text("utf-8")
    used = set(re.findall(r'data-i18n(?:-placeholder|-aria|-title)?="([^"]+)"', html))
    # t("key"), t(cond ? "a" : "b") and t(`role.badge.${...}`)
    for call in re.findall(r"\bt\(([^()]*?)(?:,|\))", js):
        used.update(re.findall(r'"([a-zA-Z]+\.[a-zA-Z.]+)"', call))
    used.update(f"role.badge.{r}" for r in ("parent", "consultant"))
    return used


def test_hebrew_and_english_have_the_same_keys() -> None:
    en, he = _load("en"), _load("he")
    assert set(en) == set(he)


def test_every_key_used_in_the_app_is_translated() -> None:
    en = _load("en")
    missing = _keys_used() - set(en)
    assert not missing, f"Add these keys to locales/*.json: {sorted(missing)}"


def test_placeholders_match_between_languages() -> None:
    en, he = _load("en"), _load("he")
    for key, text in en.items():
        assert set(re.findall(r"\{(\w+)\}", text)) == set(re.findall(r"\{(\w+)\}", he[key])), key


def test_hebrew_is_actually_hebrew() -> None:
    he = _load("he")
    untranslated = [k for k, v in he.items() if k != "lang.other" and not re.search("[א-ת]", v)]
    # Strings that are only symbols or placeholders are fine.
    for key in untranslated:
        bare = re.sub(r"\{\w+\}|<[^>]+>", "", he[key])
        assert not re.search("[A-Za-z]{3}", bare), key
