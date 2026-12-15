# Sleep-plan knowledge corpus

What the app needs to know to replace a sleep consultant, where each piece comes from,
and how it is stored. Read together with `src/baby_sleep/planning/contracts.py`.

## Three jobs, three kinds of content

| Job | Content | Size | Who reads it |
|---|---|---|---|
| **Decide** the plan | Age-band table and method cards (`planning/data/*.json`), safety rules (red-flag screen in `planning/rules.py`; the chatbot's rules in `chat/safety_rules.yaml`) | ~6 bands, ~10-20 methods | Code (rules) + LLM prompt, always loaded. Today the chat prompt loads the age band and the chat safety rules; method cards not yet |
| **Explain and troubleshoot** | Knowledge cards: short, practical, in our own words, each citing sources | ~150-250 cards | RAG |
| **Back it up** | Open-licence research, government pages | ~500-2,000 docs | RAG (for "why?" and citations); us, when writing cards |

The bulk research corpus is the *least* important layer for plan quality. Parents need
practical answers ("she wakes at 5am - what do I change?"), and research papers answer
in study-speak. Papers are there to ground the cards and to cite.

## Topic checklist (what a consultant knows)

Each topic needs a few knowledge cards (C) and backing documents (D).

1. **Normal sleep by age** - sleep need, naps, wake windows, circadian rhythm, night
   feeds by age, nap transitions, "regressions" (4, 8-10, 18 months).
   D: WHO 2019, AASM 2016 (reference); NHS; open-access reviews.
2. **Safe sleep** - back to sleep, cot set-up, room sharing, bed-sharing risk factors,
   swaddling and rolling, sleep sacks, temperature, products to avoid.
   D: NICHD Safe to Sleep, CDC (public domain, ingest verbatim); AAP 2022 (cards only).
3. **Settling methods** - one method card each (see `methods.json`), plus how-to cards:
   writing a check-in schedule, handling vomiting/standing up, two caregivers taking turns.
   D: open-access RCTs (their *methods* sections describe the interventions in detail),
   reviews; Mindell 2006, Gradisar 2016, Hiscock 2007, Price 2012 as references.
4. **Common problems** - early waking, short naps, false starts, split nights, frequent
   night waking, feeding/rocking to sleep, pacifier reinsertion, bedtime battles (toddlers),
   climbing out of the cot, fear of the dark.
5. **Night feeding and weaning** - when night feeds are still needed, reducing feeds
   gradually, breastfeeding and sleep, solids.
6. **Disruptions** - illness, teething, vaccinations, travel and time zones, daylight
   saving, daycare start, new sibling, moving house, room change.
7. **Red flags and referral** - snoring/apnoea, reflux, poor growth, prematurity,
   developmental conditions, parental mental health. These feed `rules.screen()` and the
   "when to stop" section of every plan.
   D: MedlinePlus health-topic summaries (public domain - NOT the A.D.A.M. encyclopedia),
   NHS pages.
8. **Parent wellbeing** - parental sleep deprivation, postnatal depression signs, sharing
   the night load. D: NHS.
9. **Philosophies** - responsive and cry-free approaches alongside behavioural ones, so
   the bot can serve parents who reject sleep training. D: Basis (permission needed),
   open-access anthropology and responsive-parenting papers.

## Where documents come from

* **Europe PMC open-access research** - `scripts/harvest_europepmc.py`. Keeps only
  commercial-reuse licences (CC BY, CC0, CC BY-SA, CC BY-ND), tags each paper by topic,
  age band and study type. Run it from your own machine (this sandbox can't reach it).
* **Government pages** - NICHD Safe to Sleep, CDC, MedlinePlus summaries, NHS. Download
  as HTML/PDF, keep the fetch date. NHS text must stay verbatim, attributed and refreshed.
* **Permission-only** - Basis; any consultant protocols (get a written licence).
* **Never ingest** - books, consultant blogs and courses, AAP/WHO full text, the
  A.D.A.M. encyclopedia. Write cards from them in our own words with a citation instead.

`sources.json` is the registry: every card, band and method cites ids from it.

## Chunk metadata (store with every chunk)

```json
{
  "source_id": "pmc:PMC9454198",
  "doc_type": "card | guideline | review | rct | observational | gov_page",
  "topics": ["early_waking", "naps"],
  "age_min_months": 6, "age_max_months": 12,
  "licence": "CC BY 4.0",
  "verbatim_required": false,
  "url": "...", "fetched_at": "2026-11-12"
}
```

Retrieval filters on the baby's corrected age and boosts `card` over papers, so answers
are practical first and cited second. (Built so far: `rag/retrieval.py` filters on age and
language only; the card boost and corrected age are not built yet.)

## Quality gates before launch

* A qualified consultant reviews every band, method card and knowledge card
  (`needs_review` -> `false`).
* Evaluation set: 20-30 written case studies with consultant-written plans, plus
  red-flag cases that must produce a `Referral`.
* Re-run the harvester and refresh government pages every few months.
