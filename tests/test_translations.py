"""Every piece of text in the phone app exists in both Hebrew and English."""

import json
import re

import pytest

from tests.helpers import STATIC, static_text


def _load(lang: str) -> dict[str, str]:
    data: dict[str, str] = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    return data


def _keys_used() -> set[str]:
    # trends.js gets t() from app.js as an argument, so its keys count too (#44); so does
    # shared.js, the helpers both screens share (#129).
    js = "\n".join(static_text(f) for f in ("app.js", "trends.js", "shared.js"))
    html = static_text("index.html")
    used = set(re.findall(r'data-i18n(?:-placeholder|-aria|-title)?="([^"]+)"', html))
    # t("key"), t(cond ? "a" : "b") and t(`role.badge.${...}`)
    for call in re.findall(r"\bt\(([^()]*?)(?:,|\))", js):
        used.update(re.findall(r'"([a-zA-Z]+\.[a-zA-Z.]+)"', call))
    used.update(f"role.badge.{r}" for r in ("parent", "consultant"))
    return used


def test_hebrew_and_english_have_the_same_keys() -> None:
    """Every string is in both files (rule: English and Hebrew together, Yotam 10 Dec).

    The message names the keys to add, in each direction, so a failure says what to do.
    """
    en, he = _load("en"), _load("he")
    en, he = _without_sex_forms(en), _without_sex_forms(he)
    assert not set(en) - set(he), f"Add to he.json: {sorted(set(en) - set(he))}"
    assert not set(he) - set(en), (
        f"Add to en.json (or remove from he.json): {sorted(set(he) - set(en))}"
    )


SEX_FORM = re.compile(r"^(?P<key>.+)@(?P<sex>girl|boy)$")


def _without_sex_forms(strings: dict[str, str]) -> dict[str, str]:
    """The strings without their "<key>@girl" / "<key>@boy" forms (#549, see i18n.js)."""
    return {k: v for k, v in strings.items() if not SEX_FORM.match(k)}


def test_sex_forms_belong_to_a_text_in_both_languages() -> None:
    """A girl or boy form of a text about the baby (#549) is an extra form of a key both
    files have: the key itself is the wording for a baby whose sex isn't answered, and what
    English shows. It keeps the key's {placeholders} and HTML tags, and it says the baby
    without a slash ("התעוררה", not "התעורר/ה")."""
    en, he = _load("en"), _load("he")
    forms = {k: SEX_FORM.match(k) for k in {**en, **he}}
    for form, m in forms.items():
        if not m:
            continue
        base = m["key"]
        assert base in en and base in he, f"{form}: add {base} to both files, or drop the form"
        text = he.get(form) or en[form]
        assert re.findall(r"\{(\w+)\}", text) == re.findall(r"\{(\w+)\}", he[base]), form
        assert re.findall(r"</?\w+", text) == re.findall(r"</?\w+", he[base]), form
        assert not re.search("[א-ת]/[א-ת]", text), f"{form} still has a slash form: {text}"
    # English words a girl and a boy alike, so its forms would only be copies.
    assert not [k for k in en if SEX_FORM.match(k)], "English needs no @girl / @boy forms"


def test_no_translation_is_empty() -> None:
    """An empty string would show nothing, not even the English fallback (#44)."""
    for lang in ("en", "he"):
        empty = [k for k, v in _load(lang).items() if not v.strip()]
        assert not empty, f"Empty strings in {lang}.json: {empty}"


def test_every_key_used_in_the_app_is_translated() -> None:
    en = _load("en")
    missing = _keys_used() - set(en)
    assert not missing, f"Add these keys to locales/*.json: {sorted(missing)}"


def test_placeholders_match_between_languages() -> None:
    """Same {placeholders} and the same HTML tags (e.g. <strong>) in both languages, so a
    value or a bold part is never lost in one of them (#44)."""
    en, he = _load("en"), _load("he")
    for key, text in en.items():
        assert set(re.findall(r"\{(\w+)\}", text)) == set(re.findall(r"\{(\w+)\}", he[key])), key
        tags = sorted(re.findall(r"</?\w+", text)), sorted(re.findall(r"</?\w+", he[key]))
        assert tags[0] == tags[1], f"{key}: HTML tags differ {tags}"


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
    found = _bare_t_lines(static_text("app.js"))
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


# A call to the browser's fetch: `fetch(`, `window.fetch(`, `globalThis.fetch(` or `self.fetch(`;
# not `cache.fetch(` on another object, nor a longer name such as `prefetch(`.
FETCH_CALL = re.compile(r"(?:(?<![\w$.])|(?<=\bwindow\.)|(?<=\bglobalThis\.)|(?<=\bself\.))fetch\(")


def _fetch_calls(js: str) -> list[int]:
    """Character offsets of every call to the browser's fetch in `js`."""
    return [m.start() for m in FETCH_CALL.finditer(js)]


def _function_span(js: str, name: str) -> range:
    """Offsets of the top-level function `name` in `js`, from its first line to its closing `}`.

    app.js starts top-level functions at the beginning of a line and closes them with a `}`
    at the beginning of a line, so the first such `}` after the start ends the function.
    """
    start = re.search(rf"^(?:async\s+)?function\s+{name}\(", js, re.MULTILINE)
    assert start, f"{name}() not found"
    end = re.compile(r"^\}", re.MULTILINE).search(js, start.end())
    assert end, f"end of {name}() not found"
    return range(start.start(), end.end())


def test_only_the_shared_api_helper_calls_fetch() -> None:
    """app.js calls fetch exactly once, inside apiFetch() (issue #48).

    When there is no connection, the browser's own error says "Failed to fetch",
    which means nothing to a parent. apiFetch() turns that, and server errors,
    into "Please try again later" messages. A screen that calls fetch() itself
    skips that and shows the raw text again: the Excel export did (QA on PR #68).
    There is no browser test harness yet (#42), so this reads the source.

    The one other fetch is supabaseFetch(), the fetch supabase-js uses for sign-in (#28): it
    never reaches a screen, supabase-js turns its failures into its own errors.
    """
    js = static_text("app.js")
    supabase_fetch = _function_span(js, "supabaseFetch")
    calls = [at for at in _fetch_calls(js) if at not in supabase_fetch]
    lines = [js.count("\n", 0, at) + 1 for at in calls]
    assert len(calls) == 1, f"Use apiFetch() or api() instead of fetch (lines {lines})"
    assert calls[0] in _function_span(js, "apiFetch"), f"fetch outside apiFetch (line {lines[0]})"
    assert len(_fetch_calls(js[supabase_fetch.start : supabase_fetch.stop])) == 1


def test_fetch_rule_finds_every_way_of_calling_fetch() -> None:
    """The rule counts window./globalThis./self. calls, and ignores `.fetch(` and `prefetch(`."""
    js = (
        "fetch(a); window.fetch(b); globalThis.fetch(c); self.fetch(d);"
        " cache.fetch(e); prefetch(f);"
    )
    assert len(_fetch_calls(js)) == 4


def test_function_span_ends_at_the_function_closing_brace() -> None:
    """A call placed after apiFetch(), e.g. in an arrow function, is outside its span."""
    js = (
        "async function apiFetch(path) {\n"
        "  return fetch(path);\n"
        "}\n"
        "const load = async () => fetch(url);\n"
    )
    first, second = _fetch_calls(js)
    span = _function_span(js, "apiFetch")
    assert first in span and second not in span


def test_offline_still_cant_connect_is_translated() -> None:
    """#99: the "Still can't connect" line has its own English and Hebrew text."""
    en, he = _load("en"), _load("he")
    assert en["offline.still"] == "Still can't connect"
    assert he["offline.still"] == "עדיין אין חיבור"


def test_hebrew_waking_counts_have_singular_and_plural() -> None:
    """#99: tn() needs "<key>.one" (singular, exactly 1) and the key itself (plural, incl. 0.5)."""
    he = _load("he")
    for d in ("up", "down"):
        assert "יקיצות" in he[f"week.night_wakings.{d}"]
        assert "יקיצה " in he[f"week.night_wakings.{d}.one"]


def _chat_empty_forms(strings: dict[str, str]) -> dict[str, str]:
    """The empty chat's text and its girl / boy forms (#568)."""
    return {k: v for k, v in strings.items() if k == "chat.empty" or k.startswith("chat.empty@")}


def _quoted_example(text: str) -> str:
    """The English example question between the quotes of an empty-chat text."""
    m = re.search(r'"(?P<ex>[^"]+)"', text)
    assert m, f"no quoted example in {text!r}"
    return m["ex"].strip("\u2066\u2069")


def test_chat_example_doesnt_guess_the_baby_sex() -> None:
    """#571: the example is shown for a boy, a girl and an unanswered sex alike, so it says
    "my baby" and never "she" or "he" (English has no sex forms, and the Hebrew screen keeps
    the English example: the chatbot answers in English)."""
    en, he = _load("en"), _load("he")
    texts = {**_chat_empty_forms(en), **{f"he:{k}": v for k, v in _chat_empty_forms(he).items()}}
    assert len(texts) >= 3, texts  # en, he and he@girl
    for key, text in texts.items():
        words = set(re.findall(r"[a-z]+", _quoted_example(text).lower()))
        assert not words & {"she", "he", "her", "him", "his", "hers"}, f"{key}: {text}"
    assert _quoted_example(en["chat.empty"]) == "Why is my baby waking so early?"


def test_hebrew_chat_example_reads_left_to_right() -> None:
    """#571: in a right-to-left line the English example's "?" was drawn at its start. Each
    Hebrew form wraps the example in a left-to-right isolate (U+2066 ... U+2069), like
    import.err.badTime, so it reads in order with the "?" at its end."""
    he = _load("he")
    forms = _chat_empty_forms(he)
    assert {"chat.empty", "chat.empty@girl"} <= set(forms)
    for key, text in forms.items():
        example = _quoted_example(text)
        assert f"\u2066{example}\u2069" in text, f"{key}: isolate the example: {text!r}"
