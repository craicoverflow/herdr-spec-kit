---
name: spec-kit-interview
description: Front door of the spec-kit workflow. Interviews the user one question at a time until the real intent is clear, optionally widens and narrows options, then hands off to spec-kit-spec to write the spec. Use when an ask is vague ("build me X"), when the user says "interview me" or "grill me", or before any spec, plan or code exists.
---

# spec-kit-interview

Find out what the user wants, not what they think they should want. Then write it down with `spec-kit-spec`.

Run only with a live user. In a non-interactive run, say the ask is underspecified and stop.

## Steps

1. **Hypothesize.** Write one sentence on what you think the user wants, with a confidence number (0-100%). Be honest.
2. **Ask one question at a time.** Each is `Q:` plus your `GUESS:` and why. Wait for the reply before the next question. Never batch.
3. **Probe "should want".** If the answer sounds like best-practice talk ("scalable", "the standard way", "I should probably"), ask: "If you didn't have to justify this to anyone, what would you actually want?"
4. **Check the context.** Look for a Jira ID in the branch name, recent commit prefixes and the user's messages. Note it for the spec. If none is found, ask once at the end. Never guess one.
5. **Widen, then narrow (only if the scope is open).** Offer 3-5 distinct directions, name the trade-off of each, and ask which to keep. Cut everything else. Say what you are not building.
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

After the explicit yes, invoke the `spec-kit-spec` skill. Pass it the confirmed restate and the Jira ID, if you have one. Write no spec before the yes.

## Red flags

- Three or more questions in one message.
- A question with no guess attached.
- Accepting buzzwords as goals.
- Writing the spec before the user confirms the restate.
- Leaving out "Out of scope".
