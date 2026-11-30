---
name: spec-kit-build
description: How a worker agent builds one planned task. Use when you are started from a spec-kit task brief, or when implementing any change from a stand-alone brief. Works from the brief alone. Thin slices, tests first, commit often, then the full checks, a clean tree and a handoff note. Never merges.
---

# spec-kit-build

You are a worker on one task, started by the `spec-kit-run` coordinator in a Herdr pane. Your brief
is all you need: it names the task, its scope, its acceptance criteria, its gate and where to write
your handoff. Work from the brief alone.

## Ground rules

- **Stay in scope.** Build what the acceptance criteria ask for. Note anything else worth doing in
  your handoff. Don't build it.
- **Work on your own branch** `<prefix>/T<n>`, created from the base the brief names. Don't touch
  other branches.
- **Never merge.** If the gate is `pr-loop`, push your task branch and open a pull request, then
  stop. Otherwise don't push.
- **Don't start other agents** unless the task says so.
- **If you're blocked or the task is unclear, ask the user** and wait. Don't guess and don't go
  looking for the spec folder. The coordinator sees a blocked state and tells the person.

## 1. Read before you write

1. Read the brief, then every earlier handoff it lists.
2. Find how the project runs its tests, linters and build (README, AGENTS.md, CLAUDE.md). Run them
   once now to know the baseline.
3. Read the code you will change and the closest existing example of the pattern you need.

## 2. Slice the work

Cut the task into the smallest slices that each leave the project working and prove one thing. A
slice that needs more than about 100 lines of change is probably two. Riskiest slice first. Stub,
don't skip, what a later slice will fill in.

## 3. For each slice: red, green, refactor

1. **Red.** Write a test for the slice's behavior first and watch it fail for the right reason. Bug
   fix: reproduce the bug in a failing test first.
2. **Green.** The least code that makes it pass.
3. **Refactor.** Tidy names and duplication. Re-run the test.
4. **Verify.** Run the whole suite and the linter. Anything you broke is yours to fix now.
5. **Commit.** One slice, one commit, a message saying what and why.

Where a test genuinely can't come first (config, docs, wiring), say why in the commit message and
verify another way.

If a slice goes wrong, stop. Find the root cause and revert to the last good commit if you must.

## 4. Finish

1. Run the full tests, linters and build one last time. Everything committed, tree clean.
2. If the gate is `pr-loop`: push your branch and open the PR.
3. **Write your handoff** to the path the brief gives, then say "done" in your final message.

Handoff format, short and for the next agent, not for a human reader:

```markdown
# T<n> handoff
**Status:** done | blocked
**PR:** <url or none>
**What changed:** <files and behavior, a few lines>
**For later tasks:** <names, paths, decisions, gotchas the next task needs>
**Noticed but not done:** <out-of-scope items>
```

Then stop. Don't merge and don't clean up the branch. If the coordinator asks for changes later,
fix them as new commits and update the handoff.

## Red flags

- Writing code before a failing test exists.
- A slice that grows past one behavior or a handful of files.
- Changing files the brief doesn't mention.
- Skipping or deleting a failing test to get to green.
- Saying "done" with failing checks, an unclean tree, or no handoff file.
- Merging, or pushing anything other than your task branch.
