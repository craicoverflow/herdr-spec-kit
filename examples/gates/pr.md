The CI checks on {pr} have already passed. Check this once, by reading the PR:

1. The description says what changed and why, in plain words.
2. Every changed file belongs to that change: no unrelated edits, no stray debug or generated files.
3. No secret, token or personal path appears in the diff.

Read it with `gh pr view {pr}` and `gh pr diff {pr} --name-only`. Do not wait for checks, poll, comment
on or merge the PR.

If all three hold, report: gate: pass
If not, report: gate: fail <one line why>
