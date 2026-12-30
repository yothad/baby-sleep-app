// Translations for the phone app: Hebrew and English, with right-to-left layout for Hebrew.
// Strings live in /locales/<lang>.json. English is the fallback for any missing key.
//
// In HTML:  data-i18n="key" (text), data-i18n-placeholder, data-i18n-aria, data-i18n-title.
// In JS:    t("key", { name: "value" }) fills {name} placeholders. Escape HTML in values first.
//           tn("key", count, vars) for a sentence about a count: "key.one" etc. (see tn).
//           A text about the baby: "key@girl" / "key@boy" in he.json (see setBabySex, #549).
// Typed text: isolate(name) inside a sentence; dir="auto" on a block or a box of typed text
//           (chat messages, comments, text boxes), so it keeps its own direction (#44).

const SUPPORTED = ["he", "en"];
const STORAGE_KEY = "lang";

function detect() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (SUPPORTED.includes(saved)) return saved;
  } catch { /* private mode */ }
  // English by default for everyone (decided 3 Dec: English only for now). Hebrew only when
  // the user picks it with the language button; that choice is remembered above.
  return "en";
}

async function load(lang) {
  const res = await fetch(`/locales/${lang}.json`);
  if (!res.ok) throw new Error(`Missing translations for ${lang}`);
  return res.json();
}

let current = detect();
const fallback = await load("en");
const strings = current === "en" ? fallback : await load(current).catch(() => fallback);

/** The active language code: "he" or "en". */
export const lang = () => current;

/** Locale for dates and times; undefined lets the browser pick for English. */
export const locale = () => (current === "he" ? "he-IL" : undefined);

// The current baby's sex, "girl" or "boy", or null when not answered (#549). Hebrew words
// the baby as a girl or a boy ("התעוררה" / "התעורר"); a text about the baby has those forms as
// "<key>@girl" and "<key>@boy" in he.json, and the key itself keeps the slash form
// ("התעורר/ה") for a baby whose sex isn't answered. English needs no such forms.
let babySex = null;

/** The key to read for the current baby: "<key>@girl" or "<key>@boy" when this language has
 *  that form, the key itself otherwise. Only this language's strings: never mix languages. */
function sexKey(key, sex = babySex) {
  const form = sex ? `${key}@${sex}` : null;
  return form && form in strings ? form : key;
}

/** Translate a key and fill {placeholders}. Unknown keys return the key itself.
 *  A text about the baby takes the current baby's girl or boy form (see setBabySex). */
export function t(key, vars = {}) {
  const s = strings[sexKey(key)] ?? fallback[key] ?? key;
  return s.replace(/\{(\w+)\}/g, (_, k) => (k in vars ? String(vars[k]) : `{${k}}`));
}

/** Typed text (a baby's or a person's name, a note, an email, a file name) to put into a
 *  translated sentence: wrapped in the invisible Unicode marks FSI (U+2068) and PDI (U+2069),
 *  so the browser lays it out in its own direction, apart from the sentence (#44). Without
 *  them, "Noa (2nd)" in a Hebrew title showed as "(Noa (2nd" and an English note lost its
 *  full stop to the other end. Works in textContent, innerHTML (escape first) and toasts.
 *  A block of typed text on its own (a comment, a chat message) gets dir="auto" instead: it
 *  then also aligns by its own direction, which suits a bubble but not a list row, so a name
 *  in a list (the consultant's "My families") uses isolate() to keep the page's side. */
export function isolate(text) {
  return text == null || text === "" ? "" : `\u2068${text}\u2069`;
}

/** The plural form ("one", "two", "other", ...) of a count as the app shows it: rounded to
 *  one decimal, like fmtNum() in app.js, so the words agree with the number on screen.
 *  A count that isn't whole is always "other" (plural): in Hebrew, as in English, only exactly
 *  1 takes the singular, so "0.5 יקיצות" (#99, Yotam 6 Dec). Intl.PluralRules alone can't be
 *  trusted here: CLDR's Hebrew rule files 0.1-0.9 under "one", which gave "0.5 יקיצה".
 *  Callers pass the value that is displayed, already rounded to one decimal (the server
 *  rounds wakings diffs, sleepstats/compare.py). The rounding below is only a safety net:
 *  it uses Math.round and fmtNum uses Intl.NumberFormat, which can disagree on rare floats
 *  such as 3.9499999999999997, so an unrounded count could get a word that doesn't match. */
function pluralForm(count) {
  const shown = Math.round(count * 10) / 10;
  if (!Number.isInteger(shown)) return "other";
  return new Intl.PluralRules(current).select(shown);
}

/** Like t(), for a sentence about a count: "1 more waking" but "2 more wakings".
 *  Uses "<key>.<form>" when the language has that string, where <form> is the count's
 *  plural form (see pluralForm: "one", "two", "other", ...), and the key itself otherwise.
 *  So only the forms that differ need a string: English and Hebrew add "<key>.one".
 *  `count`: the number as displayed, rounded to one decimal like fmtNum() (see pluralForm). */
export function tn(key, count, vars = {}) {
  const formKey = `${key}.${pluralForm(count)}`;
  // Never mix languages: the English form only when this language lacks the whole key.
  const has = formKey in strings || (!(key in strings) && formKey in fallback);
  return t(has ? formKey : key, vars);
}

/** Word texts about the baby for this baby (#549): ``sex`` is "girl", "boy", or null/anything
 *  else for not answered. Called whenever the current baby changes, or its sex is saved.
 *  Static marked texts (data-i18n) that still show the previous wording are re-translated;
 *  one the app has since set to another text (Today's "Fell asleep earlier" button, set from
 *  the status) is left to the app's next render. Returns true when the wording changed. */
export function setBabySex(sex, root = globalThis.document) {
  const next = sex === "girl" || sex === "boy" ? sex : null;
  if (next === babySex) return false;
  const before = babySex;
  babySex = next;
  root?.querySelectorAll?.("[data-i18n]").forEach((el) => {
    const key = el.dataset.i18n;
    const old = strings[sexKey(key, before)] ?? fallback[key] ?? key;
    if (el.textContent === old) el.textContent = t(key);
  });
  return true;
}

/** Translate every marked element under root and set the page direction. */
export function applyStatic(root = document) {
  const html = document.documentElement;
  html.lang = current;
  html.dir = current === "he" ? "rtl" : "ltr";
  document.title = t("app.title");
  root.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
  root.querySelectorAll("[data-i18n-placeholder]").forEach((el) => { el.placeholder = t(el.dataset.i18nPlaceholder); });
  root.querySelectorAll("[data-i18n-aria]").forEach((el) => { el.setAttribute("aria-label", t(el.dataset.i18nAria)); });
  root.querySelectorAll("[data-i18n-title]").forEach((el) => { el.title = t(el.dataset.i18nTitle); });
}

/** Save the choice and reload so every screen re-renders in the new language. */
export function setLang(next) {
  if (!SUPPORTED.includes(next) || next === current) return;
  try { localStorage.setItem(STORAGE_KEY, next); } catch { /* private mode */ }
  current = next;
  location.reload();
}
