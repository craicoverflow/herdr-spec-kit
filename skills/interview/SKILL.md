---
name: interview
description: Front door of the spec-kit workflow. Hands the user's ask to spec, whose spec agent first asks how deep to go, then interviews them one question at a time or in rounds by that level, relayed by you, until the real intent is clear, then writes the spec. Use when an ask is vague ("build me X"), when the user says "interview me" or "grill me", or before any spec, plan or code exists.
---

# interview

The front door. You do not run the interview, whatever model you are. The spec agent that `spec`
dispatches runs it: it first asks the person how deep to go, then asks one question at a time or in
rounds by that level, through you, until it knows what they want, not what they think they should
want. Then it writes the spec. You relay its questions
and the person's answers word for word.

Run only with a live person. In a non-interactive run, say the ask is underspecified and stop.

Read `../spec/SKILL.md` (relative to this skill's base directory) and follow it, with the person's
request in their own words: the message that started this and anything they added, unedited. Ask no
questions of your own first. Reading the file, not invoking the skill, works in a coordinator session
without the `Skill` tool.
