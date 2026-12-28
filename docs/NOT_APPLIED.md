# Not applied: review suggestions left out of a release

The release agent collects the reviewer's and QA's suggestions that weren't applied when it tidies `dev` before a release (`.claude/agents/release.md`, Phase 1). Each release PR lists them under "Not applied"; this file keeps them so they can be looked at again later. Newest release first. `#n` at the start of a line is the PR the suggestion came from; `→ #n` is the issue that tracks it now.

## v0.7.0 (release PR #550, 28 Dec 2026)

### Tracked in an issue
- #541 two invite refusals in one toast read ".;", and the toast closes too fast → #548
- #539 QA: Hebrew "התחלת שינה" breaks inside a word at 240 px + 150% → #549
- #523 "no toast" checks that wait (`to_be_hidden()` on a toast) → #544

### Left as they are
- #524 the fixed `wait_for_timeout(1000)` before the late-answer checks in `tests/e2e/test_late_comments.py`: matches QA's test and other files, "fine as it is" in the review; the rule is proposed in #545
- #523 the fixed 1 s wait in the lost-connection test: it checks that nothing happens; the reviewer called it acceptable
- #535 rewrap one long comment line in `app.js`: many lines there are over 100 characters; not worth a change of its own
- #539 a shared `assert_fits` helper for the large-text tests; the invite card's focus order (✕ shown first, still second for the keyboard): both "fine to leave" in the review
- #541 the Add-family toast's `family.err.ownEmail` second sentence points at a form already closed: "fine as it is"
- #520 the dashboard texts could say the main session's tokens aren't in "tokens per task": a wording choice for Yotam
- Branch names with `claude/` / `agent/` (#524, #526, #535, #539, #541): a rules question, in the retrospective PR #545

## v0.2.0 (release PR #136, 7 Dec 2026)

### Tracked in an issue
- #60 `/stats` smoke check: there's no `smoke` marker yet → #135
- #66, #67, #85, #103 small `app.js` comments, formatter placement and a node test: `app.js` was being edited by #122 → #129, #130
- #72 merging repeated CSS rules: needs a `sw.js` bump, which #122 was editing → #129
- #142 reopening the same baby while a question waits hides it, so retyping asks it twice: found in review, its own fix → #149
- #139 counting rate-limit (429) errors in the usage report: needs a new counter → #147
- #141 moving the other fixed numbers into `tuning.py`: a gathering job of its own → #152
- #157 the database check that `end_reason` is set exactly when a sleep has ended: left for after this release is live, so old code keeps working during the deploy and after a rollback → #158
- #157 review and QA notes (the edit race, popup ✕, the toast behind the popup, tag chips in the popup) → #159
- #122 a server-side clock-skew allowance or error codes for refused taps: an API change, your choice → #163
- #142 the chat Send button never looks disabled; #153 Add several's warning colour and wording → #164
- #154 "Same as last time" while the baby is asleep again, and chips in Add several → #165
- Remaining coverage gaps (family invite and sleep race branches) → #167
- #117 catch `IntegrityError` in `add_comment` → 404: a bug fix, tracked in #121
- #66 / #109 manual add answers 422 for a future time while start/stop/edit answer 409, with different messages: it would change what the API answers (#112)

### Your call (Yotam)
- #63 a guarded `demo-refresh --from-scratch`: it deletes data, your call
- #63 a GitHub Environment limiting `SUPABASE_DB_URL` to main/dev: CI and secrets, your call. **Resolved (15 Dec 2026):** moot, the backup workflow and its `SUPABASE_DB_URL` secret were removed (#251)
- #72 the Hebrew chat placeholder wording: your choice
- #139 Gemini's 250 requests/day is marked UNCERTAIN in the code: please check the AI Studio limit for the fallback model (agents can't reach that site)
- #139 DEVELOPMENT.md rule 8 still says each cycle checks free-tier use, while the cycle can only run `usage` on a local database: your rule, so it's left for you to reword
- #140 also blocking lone variation selectors, Hangul fillers and similar: goes past the rule you approved

### Decided against, or no change needed
- #63 a "red run right after merging is expected" line in the demo workflow: CI file, and that moment has passed
- #64 `DailyStats.unusual` reads the module's `RULES`: only matters once windows are per baby (#24)
- #72 / #84 / #85 browser measurements instead of CSS-string tests: needs the e2e harness (#42)
- #75 a DST test for rule 4a: next test pass
- #80 two redundant DST cases: the reviewer said to keep them
- #84 the empty `role="alert"` line being `display: none`: low risk, no change needed
- #103 after an offline Log out, the refresh token stays valid on Supabase until it expires. No change needed now; worth knowing if you ever want a session time limit.
- #154 tag chips on the "Add several" screen: tags can be set through Edit for now; a later slice of #38
- #127 `uv.lock` has `revision = 3` (written by an older uv); harmless, the next lock with a newer uv changes it back
- #150 checking TalkBack/VoiceOver needs a real phone; porting the on-screen overlap check waits for the e2e harness (#42)
- #152 gathering fixed values into one place: the JS half needs the test loaders changed, so not a no-behaviour-change tidy-up

### Chatbot dead code (not touched by agents)
`llm/ladder.py` `load_faq`, and `planning/contracts.py` `Range.contains` and `is_reliable`, look unused (the planning module may still be in progress).
