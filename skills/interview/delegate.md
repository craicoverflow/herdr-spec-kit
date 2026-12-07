# Delegating a conversation skill

For a coordinator on Haiku (or an unknown model) asked to run `interview` or `idea-refine`. These
are all judgment, so an agent runs them and the person talks to it directly.

1. Check you are in Herdr (`$HC_TERMINAL_ID` and `herdr-app`). If not, tell the person to switch to
   a stronger model (`/model sonnet`) and stop.
2. Write `specs/.drafts/<short-name>-ask.md` with your Write tool: the person's request in their own
   words, any Jira ID, and `Coordinator: $HC_TERMINAL_ID`. Add nothing of your own.
3. Open the agent in a tab of your space. Never create a space:

   ```sh
   herdr-app do tab.new --space <your space id> --name <skill>-<short-name> --folder <spec folder> \
     --focus false --argv '["env","CLAUDE_CODE_PROMPT_CACHE_TTL=1h","claude","--model","sonnet","--effort","high"]' \
     --task "You are the delegate: run this yourself, never delegate it again. Follow the herdr-spec-kit:<skill> skill with the person in this tab. Read <absolute ask path>. When they confirm the result, do not start spec: write it to specs/.drafts/<short-name>-intent.md, then hc send $HC_TERMINAL_ID 'done: <that path>'."
   ```

4. Right after the reply, write `specs/.drafts/<short-name>-dispatch.md` with `term:`, `tab:` and
   `started:` lines. After a `/clear`, a `done:` counts only if its sender is that `term`.
5. Tell the person which tab to answer in. Start one wait (`../run/hc-wait.md`, 3600 seconds) and
   end your turn. There is no cap, because the person sets the pace: on a timeout, say the
   interview is still open and start a new wait. The agent waiting on the person is normal: on a `done` status with no report, or a
   question dialog, do not nudge; start a new wait.
6. On `done:` from that terminal, read the intent file, close the tab in the order of
   `../run/hc-wait.md` step 5 (`herdr-app do tab.close --id <tab> --confirmed true` first), delete
   the ask and dispatch files, and invoke `spec` with it
   (`interview`) or show it to the person (`idea-refine`).
