---
name: interview
description: Front door of the spec-kit workflow. Interviews the user one question at a time until the real intent is clear, then hands off to spec to write the spec. Use when an ask is vague ("build me X"), when the user says "interview me" or "grill me", or before any spec, plan or code exists.
---

# interview

**First, check your model.** Your system prompt names it. If your first message says you are the delegate, carry on here. Otherwise, if it
is Haiku or you cannot tell, do not run this skill yourself: follow `delegate.md`. Otherwise carry on here.

Find out what the user wants, not what they think they should want. Then write it down with `spec`.

Run only with a live user. In a non-interactive run, say the ask is underspecified and stop.

## Steps

1. **Hypothesize.** Write one sentence on what you think the user wants, with a confidence number (0-100%). Be honest.
2. **Ask one question at a time.** Each is `Q:` plus your `GUESS:` and why. Wait for the reply before the next question. Never batch.
3. **Probe "should want".** If the answer sounds like best-practice talk ("scalable", "the standard way", "I should probably"), ask: "If you didn't have to justify this to anyone, what would you actually want?"
4. **Check the context.** Look for a Jira ID in the branch name, recent commit prefixes and the user's messages. Note it for the spec. If none is found, ask once at the end. Never guess one.
5. **If the scope is open** (the user has a problem but no chosen direction), run the `idea-refine` skill and bring its recommended direction and Not Doing list back here. Skip this for a scoped ask.
6. **Restate** in the user's words, in five to eight lines:

   ```
   - Outcome:
   - User:
   - Why now:
   - Success:
   - Constraint:
   - Out of scope:
   ```

   "Out of scope" is required. Ask "Yes, no or refine?"
7. **Get an explicit yes.** "Whatever you think", "sounds good" and silence are not yes. Re-ask with two concrete options, or ask what to refine. Loop until you get one.
8. **Stop test.** You are done asking when you can predict the user's answer to your next three questions. If many rounds pass and you still cannot, tell the user something foundational is missing and ask to step back.

## Hand-off

After the explicit yes, invoke the `spec` skill. Pass it the confirmed restate and the Jira ID, if you have one. Write no spec before the yes.

## Red flags

- Three or more questions in one message.
- A question with no guess attached.
- Accepting buzzwords as goals.
- Writing the spec before the user confirms the restate.
- Leaving out "Out of scope".
