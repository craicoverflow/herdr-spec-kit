This is an example `pr` gate rule for GitHub: copy it to `~/.config/herdr-spec-kit/gates/pr.md`; the kit never loads it from here.

The PR at {pr} is done when all its CI checks pass.

1. Wait for the checks: `gh pr checks {pr} --watch`.
2. If a check fails, find the run ID in `gh pr checks {pr}`, read the failure with
   `gh run view <id> --log-failed`, fix the cause, commit and push to the same branch, and watch
   again. Make at most 3 fix attempts, then reply `gate: fail <why>`.
3. Do not merge, close or force-push the PR. Do not change CI configuration to make a check pass.
4. When all checks pass, end your reply with exactly: gate: pass
   If you give up, end your reply with: gate: fail <one line why>
