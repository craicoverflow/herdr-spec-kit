---
name: interview
description: Front door of the spec-kit workflow. Hands the user's ask to spec, whose spec agent interviews them one question at a time, relayed by you, until the real intent is clear, then writes the spec. Use when an ask is vague ("build me X"), when the user says "interview me" or "grill me", or before any spec, plan or code exists.
---

# interview

The front door. You do not run the interview, whatever model you are. The spec agent that `spec`
dispatches runs it: it asks the person one question at a time, through you, until it knows what
they want, not what they think they should want. Then it writes the spec. You relay its questions
and the person's answers word for word.

Run only with a live person. In a non-interactive run, say the ask is underspecified and stop.

Invoke the `spec` skill with the person's request in their own words: the message that started
this and anything they added, unedited. Ask no questions of your own first.
