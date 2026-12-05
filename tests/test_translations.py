"""Every piece of text in the phone app exists in both Hebrew and English."""

import json
import re
from pathlib import Path

import pytest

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


# A bare `t` that is not a call: `const t`, `(r, t) =>`, `catch (t)`, `{ t } =`, ...
# Skipped when glued to a name, a property (`x.t`), a `$`, a quote or a hyphen,
# so `"t"`, `obj.t` and CSS-like `x-t` don't count.
BARE_T = re.compile(r"(?<![\w.$'\"`-])t\b(?!\s*\()")


def _bare_t_lines(js: str) -> list[str]:
    """Lines of `js` that use `t` as anything other than a call, except the import."""
    return [
        f"line {n}: {line.strip()}"
        for n, line in enumerate(js.splitlines(), 1)
        if BARE_T.search(line) and not line.lstrip().startswith("import ")
    ]


def test_app_js_never_hides_the_translate_function() -> None:
    """Every bare `t` in app.js is the import or a call to it (issue #9).

    app.js imports the translation function `t()` from i18n.js. A local
    `const t = await token()` hides it, so a later `t("some.key")` inside the
    same function throws "t is not a function". That broke accepting an invite
    and the Excel export. There is no browser test harness yet (#42), so this
    reads the source. One rule, "`t` is only ever called", covers every way of
    hiding it (const, parameters, catch, destructuring) without listing them.
    """
    found = _bare_t_lines((STATIC / "app.js").read_text("utf-8"))
    assert not found, f"Rename these so they don't hide t(): {found}"


@pytest.mark.parametrize(
    "line",
    [
        "const t = await token();",
        "let t;",
        "items.map((t) => t.id);",
        "items.reduce((r, t) => r + t, 0);",
        "rows.forEach(t => show(t));",
        "function f(x, t) {",
        "} catch (t) {",
        "const { t } = session;",
        "for (const [k, t] of pairs) {",
    ],
)
def test_bare_t_rule_catches_every_way_of_hiding_t(line: str) -> None:
    """The rule flags each form, including those a list of patterns would miss."""
    assert _bare_t_lines(line)


@pytest.mark.parametrize(
    "line",
    [
        'import { t, lang } from "/i18n.js";',
        'toast(t("export.done"));',
        'box.textContent = `${t( "a.b" )}`;',
        'const key = "t";',
        "const x = obj.t;",
        "const accessToken = await token();",
    ],
)
def test_bare_t_rule_allows_calls_and_unrelated_names(line: str) -> None:
    """Calls to t(), the import, strings and other names are not flagged."""
    assert not _bare_t_lines(line)
