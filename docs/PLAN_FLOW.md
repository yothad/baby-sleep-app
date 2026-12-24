# How a sleep plan is made

Code decides, the corpus informs, the LLM writes.

Built today: the forms (`planning/contracts.py`), and `screen()` and `shortlist()`
(`planning/rules.py`). Everything else here is design, including the lookup of a method
that isn't on the shortlist (step 4). It is built in Module 11 of the
[learning plan](LLM_LEARNING_PLAN.md).

**1. Intake.** The chat asks about the baby's age, health, feeding, how they fall
asleep, the parents' goals and how much crying they accept. The LLM only turns the
answers into the `Intake` form. A missing answer means another question, not a guess.

**2. Safety screen.** `screen()` looks for reasons not to plan: snoring, breathing
pauses, feeding or reflux concerns, illness, or a medical condition or premature birth
without a clinician's OK. Any reason gives a `Referral`, and the flow stops here.

**3. Log analysis.** Code computes `LogSummary` from the sleep log: wake time, bedtime,
naps, night wakings. Simple thresholds turn it into named problems, such as a median
wake time of 05:15 into `early_waking`. The LLM never calculates these numbers.

**4. Rules.** The corrected age picks the age band. `shortlist()` keeps only methods
that fit the age, the accepted crying, the parents' wish to stay in the room, and
their goals. The parents choose from that list, and the LLM can't add to it. If they
ask for another method, code looks it up by name or alias. If age or health blocks it,
the bot explains why and offers the shortlist. If only their own answers block it, they
can change those answers and the shortlist is worked out again. If we don't have the
method, the bot says so, recommends the shortlist, and saves the name for review.

**5. Retrieve.** What the plan can't do without is looked up, not searched: the method
cards, one knowledge card per problem, and the safe-sleep rules. Search only adds
evidence, filtered to the baby's age, because a missed search result must not be able
to break the plan.

**6. Write.** A larger model gets the baby's numbers, the band, the chosen method and
the retrieved passages, and fills in the `SleepPlan` form: schedule, routine, settling,
night plan, what to expect and when to stop. It explains decisions already made.

**7. Check.** Code checks the form, that naps and times fit the band, that there are at
least 3 safe-sleep reminders, that the method is on the shortlist, and that every
source is real. Errors go back to the model, at most twice. After that, a safe fallback.

**8. Deliver and follow up.** The plan is stored with the ids of everything it used.
A week later the new log is compared with the plan's targets. Only what is still a
problem goes back through the flow, as a small update rather than a new plan.
