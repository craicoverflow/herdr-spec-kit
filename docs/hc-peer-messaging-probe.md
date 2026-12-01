# hc peer messaging: Herdr probe results

Run live on 2026-12-01 by task T1, from terminal `t7f`. `t7f` is a worker in the coordinator's space,
not the coordinator's own terminal (`t6h`). The `herdr.space` label of both is
`spefa2e7444af0bf6b75f776a845bb2b5c`, so the probes ran in the coordinator's space.

## Verdict

- **Pane split (spec point 7): ships.** `pane.split --direction right --pane <pane> --argv [...]`
  put the reviewer in the drafter's tab, added no tab or space, and did not move focus.
- **Tab start path (`tab.new --task`): works.** Claude got the prompt as its first message and the
  new terminal's `herdr.space` label equals the coordinator's.

## Step 1: app state before

`herdr-app status`: space `spefa2e7444af0bf6b75f776a845bb2b5c`, tab `tb2f27ef9fa53aa8d460727cf073feaf00`,
focused pane `p0ccb00e573c9f4e22259ae736a549784` (the coordinator `t6h`), no floats, no overlays, no errors.

`herdr-app ls`, space `herdr-spec-kit`:

| Tab | Name | Terminals |
|-----|------|-----------|
| `tb2f27ef9fa53aa8d460727cf073feaf00` | `1` | `t6h` |
| `tbd25fbc1d727c9bc0e96539c7694dfd6d` | `t1-probe-herdr-2` | `t7f` |

## Probe (a): reviewer pane split

1. `tab.new --name hc-probe-drafter --focus false --argv '["bash"]'` returned tab
   `tbc7fd78d8d58e0dc9652ceca03c61e6b6`, terminal `t7g` (pane `pcd636f97273a18c06584025094c47d1d`).
2. `pane.split --direction right --pane pcd636f97273a18c06584025094c47d1d --argv '["claude","--model","sonnet","--effort","low","<prompt>"]'`
   returned pane `pf1831938b4787d7db8e8f56ecc347a46`, terminal `t7h`.

`herdr-app ls` after, space `herdr-spec-kit`:

| Tab | Name | Terminals |
|-----|------|-----------|
| `tb2f27ef9fa53aa8d460727cf073feaf00` | `1` | `t6h` |
| `tbd25fbc1d727c9bc0e96539c7694dfd6d` | `t1-probe-herdr-2` | `t7f` |
| `tbc7fd78d8d58e0dc9652ceca03c61e6b6` | `hc-probe-drafter` | `t7g`, `t7h` |

- (i) **Same tab: yes.** `t7h` (reviewer) is in tab `tbc7fd...`, with the drafter stand-in `t7g`. The
  only new tab was the drafter stand-in I created myself. The split added no tab, and the space list
  is unchanged (`herdr-jira`, `herdr-spec-kit`, `spec-hc-explore`, `services`).
- (ii) **Focus unchanged: yes.** `herdr-app status` after the split still reports focused pane
  `p0ccb00e573c9f4e22259ae736a549784` and tab `tb2f27ef9fa53aa8d460727cf073feaf00`. The split also
  left the new tab inactive (`--focus false` on `tab.new`; `pane.split` took no focus flag).
- (iii) **`probe: ok` sent: yes. Receipt at the coordinator: not observed by me.** `hc read t7h` shows
  Claude replied `ok` and ran `hc send t6h "probe: ok"`, which returned
  `{"started":true,"status":"working","turn":14}`. The `<hc from=...>` message lands in the coordinator's
  session, which I cannot see from `t7f`. The coordinator should confirm it saw `<hc from=t7h>`
  with `probe: ok`.
- The reviewer's argv had the prompt as its last item, and Claude took it as its first message
  (the transcript opens with the prompt).

## Probe (b): tab start path

`tab.new --name hc-probe-tab --focus false --argv '["claude","--model","sonnet","--effort","low"]' --task "Reply with the word ok, then stop. Coordinator: t6h."`
returned tab `tb0b542c04fde0c219f680c81f2b2f26c1`, terminal `t7j`.

- **Prompt as first message: yes.** `hc read t7j` shows `❯ Reply with the word ok, then stop. Coordinator: t6h.`
  followed by Claude's reply `ok`. The terminal's title became `Coordinator t6h`.
- **`herdr.space` label equals the coordinator's: yes.** `t7j` has `herdr.space` =
  `spefa2e7444af0bf6b75f776a845bb2b5c`, the same as `t6h` and `t7f`.
- Focus stayed on the coordinator's pane after this probe too.

## Can the pane split ship as the reviewer start path (spec point 7)?

**Yes.** All three checks for the split passed or were consistent with passing: same tab, focus
unchanged, Claude started with the prompt as its first message and sent its `hc send`. The one gap is
that I did not see the message arrive in the coordinator's inbox. The send succeeded on the sender's side.

Note for the skill text: `pane.split` printed only `pane` and `terminal` (no `tab`), so the drafter
should find the reviewer's address from that reply, not from a tab lookup. The reviewer's terminal
address (`t7h` here) is what the drafter matches against `from`.

## Cleanup

Closed tabs `tbc7fd...` and `tb0b54...` with `tab.close --confirmed true`. Ran `hc kill` then `hc rm`
on `t7h`, `t7g` and `t7j`. `herdr-app ls` afterwards shows only `1` (`t6h`) and `t1-probe-herdr-2`
(`t7f`) in `herdr-spec-kit`; no `hc-probe-*` tab or space is left. Focus is still on `t6h`.
`hc kill` on a closed-tab terminal returned `exit_code` 129/1 with `reason: killed`, which is expected.
