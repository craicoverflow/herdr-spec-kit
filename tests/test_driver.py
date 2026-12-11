"""Tests for the post-push commands in driver.py, against a fake gh (tests/fake_gh.py) and a fake hc
(tests/fake_hc.py).

Run from the repo root: python3 -m unittest tests.test_driver -v
"""

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fake_gh  # noqa: E402
from test_hsk import write  # noqa: E402
from test_watch import SHA, URL, WatchCase, waiting  # noqa: E402

NEW_SHA = "b" * 40


class PrRule(WatchCase):
    def setUp(self):
        super().setUp()
        self.e.env.update(HSK_POLL="0.01", HSK_START_SECONDS="0.3")
        self.rule = os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.md")
        write(self.rule, "The description of {pr} says what changed and why.\n")
        self.gate_file = os.path.join(self.handoffs, "T1-gate.md")

    def open_pr(self, **over):
        rec = dict(contexts=self.green(), headRefName="p/T1", headRefOid=SHA)
        rec.update(over)
        return {"prs": {URL % 1: fake_gh.pr(URL % 1, **rec)}}

    def agent(self, result, why, pr_state=None):
        """A fake hc rule: the pr.md agent reports `result` (and may rewrite the PR, as a push would)."""
        writes = [[self.gate_file, "gate: %s %s\n" % (result, why)],
                  [os.path.join(self.handoffs, ".T1-gate.md.ok"), {"gate": result}]]
        if pr_state is not None:
            writes.insert(0, [self.gh_state, json.dumps(pr_state)])
        with open(self.hc_state) as f:
            s = json.load(f)
        s["rules"] = [{"on": "run", "match": "Evaluate this rule once", "status": "done", "turn_add": 1,
                       "write": writes}]
        write(self.hc_state, json.dumps(s))

    def pr_rule(self):
        code, out, err = self.e.hsk("pr-rule", self.tasks, "T1")
        self.assertEqual(code, 0, err)
        return out

    def test_repo_busy_while_another_task_in_the_repo_runs(self):
        self.tasksfile([waiting(1), "repo . · tier haiku · effort low · gate cmd:true · status running"])
        write(self.gh_state, json.dumps(self.open_pr()))
        self.set_sidecar(1, stage="pr_rule")
        self.assertEqual(self.pr_rule(), {"event": "repo_busy", "task": "T1"})
        self.assertEqual(self.hc_runs(), [])
        self.assertEqual(self.task(1).get("status"), "waiting")
        self.assertEqual(self.sidecar(1)["stage"], "pr_rule")

    def test_gate_fail_without_a_push_is_pr_rule_failed(self):
        self.tasksfile([waiting(1)])
        write(self.gh_state, json.dumps(self.open_pr()))
        self.set_sidecar(1, stage="pr_rule", head_sha=SHA)
        self.agent("fail", "the description is empty")
        out = self.pr_rule()
        self.assertEqual(out, {"event": "pr_rule_failed", "task": "T1", "why": "the description is empty"})
        run = self.hc_runs()
        self.assertEqual(len(run), 1)
        msg = run[0]["argv"][-1]
        self.assertIn("The description of %s says" % (URL % 1), msg)
        self.assertIn("do not wait, poll, comment or merge", msg)
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("term"), t.get("attempts")), ("waiting", None, "haiku:low"))
        w = self.sidecar(1)
        self.assertEqual(w["stage"], "fix_needed")
        self.assertEqual(w["cost_recorded_attempt"], 1)
        self.assertEqual(w["stage_event"]["event"], "pr_rule_failed")
        self.assertEqual([(l["task"], l["result"]) for l in self.ledger() if l.get("role") == "worker"],
                         [("T1", "fail")])
        with open(os.path.join(self.handoffs, "T1-gate.tail.log")) as f:
            self.assertEqual(f.read(), "the description is empty\n")
        with open(self.hc_state) as f:
            self.assertEqual(json.load(f).get("removed"), ["f1"])
        self.assertIn(("T1", "fix_needed"), [(e["task"], e.get("stage")) for e in self.events()])

    def test_a_moved_head_is_fix_pushed(self):
        self.tasksfile([waiting(1)])
        write(self.gh_state, json.dumps(self.open_pr()))
        self.set_sidecar(1, stage="pr_rule", head_sha=SHA, fix_rounds=0)
        self.agent("fail", "fixed the description", pr_state=self.open_pr(headRefOid=NEW_SHA, contexts=[]))
        self.assertEqual(self.pr_rule(), {"event": "fix_pushed", "task": "T1"})
        t = self.task(1)
        self.assertEqual(t.get("status"), "waiting")
        w = self.sidecar(1)
        self.assertEqual((w["fix_rounds"], w["stage"], w["expect_new_head"]), (1, "checks", True))
        self.assertEqual([l for l in self.ledger() if l.get("role") == "worker"], [])
        # The watcher takes the kit's push instead of reporting head_moved.
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertEqual(self.sidecar(1)["head_sha"], NEW_SHA)

    def test_gate_pass_is_checks_passed(self):
        self.tasksfile([waiting(1)])
        write(self.gh_state, json.dumps(self.open_pr()))
        self.set_sidecar(1, stage="pr_rule", head_sha=SHA)
        self.agent("pass", "says what and why")
        self.assertEqual(self.pr_rule(), {"event": "checks_passed", "task": "T1"})
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertEqual(self.sidecar(1)["stage"], "done")
        self.assertEqual([(l["task"], l["result"]) for l in self.ledger() if l.get("role") == "worker"],
                         [("T1", "pass")])

    def test_a_pr_on_another_branch_starts_nothing(self):
        self.tasksfile([waiting(1)])
        write(self.gh_state, json.dumps(self.open_pr(headRefName="renovate/deps")))
        out = self.pr_rule()
        self.assertEqual((out["event"], out["task"]), ("blocked", "T1"))
        self.assertIn("renovate/deps", out["why"])
        self.assertEqual(self.hc_runs(), [])
        self.assertEqual(self.task(1).get("status"), "blocked")

    def test_merged_during_the_turn_records_nothing_more(self):
        self.tasksfile([waiting(1)])
        write(self.gh_state, json.dumps(self.open_pr()))
        self.set_sidecar(1, stage="pr_rule", head_sha=SHA)
        self.agent("fail", "late", pr_state=self.open_pr(state="MERGED"))
        self.assertEqual(self.pr_rule(), {"event": "merged", "task": "T1"})
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertEqual([l for l in self.ledger() if l.get("role") == "worker"], [])


if __name__ == "__main__":
    unittest.main()
