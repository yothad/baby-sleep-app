# 0023: The chatbot works in English only; Hebrew goes through translation, the emergency check too

- **Date:** 2026-12-23 · **Decided by:** Yotam
- **Track:** chatbot
- **Status:** accepted
- **Came from:** the session that reviewed the chatbot plan (review questions D4, R2 and R8)

## Context
The learning plan translates Hebrew questions to English and the answers back (Module 10), but parts of the repo still asked for Hebrew content: Hebrew cards, Hebrew test questions, a Hebrew prompt. The plan also asked for a Hebrew list of emergency phrases, run before the translation, so that the emergency check never depends on an outside call. In Yotam's words: "do the check only in english and remove hebrew from all cards and info. hebrew will work through the translation."

## Options
1. **English only, with translation around it:** Good: one set of cards, phrases, prompts and tests to write and keep right. Bad: for Hebrew, the emergency check needs the translation to work.
2. **English, plus a Hebrew emergency list on the original text:** Good: the check works when the translation is down. Bad: a second list to write, test and keep equal to the English one.
3. **Everything in both languages:** Bad: twice the content and twice the tests.

## Decision
Option 1. Cards, sources, prompts, the emergency check and the test questions are in English. The Hebrew message is translated first and the English check runs on the translation.

## Consequences
- Until Module 10 exists, a Hebrew message isn't checked for emergencies. The Hebrew chat screen says to ask in English.
- In Module 10 a failed or slow translation must give a fixed Hebrew reply that says to call 101 in an emergency; the message never just fails.
- The fixed replies are written in Hebrew by hand, not machine-translated.
- Hebrew stays in the app's own screens (`he.json`) and in `evaluation/translation_he.jsonl`, which tests the translation.

## When to revisit
If the Hebrew emergency test set, run through the translation, is caught clearly less often than the English one, or if the translation fails often enough that parents see the fixed reply.
