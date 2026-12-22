"""Tests for the post-push commands in driver.py, against a fake gh (tests/fake_gh.py) and a fake hc
(tests/fake_hc.py).

Run from the repo root: python3 -m unittest tests.test_driver -v
"""

import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fake_gh  # noqa: E402
from test_hsk import HSK, entry, write  # noqa: E402
from test_watch import FAIL_URL, SHA, URL, WatchCase, check_card, read_lines, waiting  # noqa: E402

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


class Fix(WatchCase):
    def setUp(self):
        super().setUp()
        self.e.env.update(HSK_POLL="0.01", HSK_START_SECONDS="0.3")
        self.report = os.path.join(self.handoffs, ".T1.report")
        self.handoff = os.path.join(self.handoffs, "T1.md")

    def state(self, head=SHA, **over):
        rec = dict(contexts=[fake_gh.check_run("build", conclusion="FAILURE", url=FAIL_URL)], headRefName="p/T1",
                   headRefOid=head)
        rec.update(over)
        return {"prs": {URL % 1: fake_gh.pr(URL % 1, **rec)}, "run_logs": {"77": "Error: test_x failed\n"}}

    def failed(self, *lines, **over):
        """A waiting T1 whose checks failed, seen by hsk watch."""
        self.tasksfile(list(lines) or [waiting(1)])
        write(self.gh_state, json.dumps(self.state(**over)))
        self.assertEqual(self.watch("--once")["event"], "checks_failed")

    def agent(self, push=True, exits=False):
        """A fake hc rule for the fix agent: it pushes (rewrites the PR's head) and reports done, or exits."""
        if exits:
            rule = {"on": "run", "match": "Fix round", "status": "working",
                    "then": [{"delay": 0.3, "state": "finished"}]}
        else:
            writes = [[self.handoff, "# T1 handoff\n**Status:** done\n"], [self.report, {"status": "done"}]]
            if push:
                writes.insert(0, [self.gh_state, json.dumps(self.state(head=NEW_SHA, contexts=[]))])
            rule = {"on": "run", "match": "Fix round", "status": "working",
                    "then": [{"delay": 0.2, "status": "done", "turn_add": 1, "write": writes}]}
        with open(self.hc_state) as f:
            s = json.load(f)
        s["rules"] = [rule]
        write(self.hc_state, json.dumps(s))

    def hsk(self, *args):
        code, out, err = self.e.hsk(*args)
        self.assertEqual(code, 0, err)
        return out

    def fix(self, *extra):
        return self.hsk("fix", self.tasks, "T1", *extra)

    def test_a_round_pushes_and_watch_takes_the_new_sha(self):
        self.failed()
        self.agent()
        out = self.fix()
        self.assertEqual((out["event"], out["task"], out["fix_round"], out["attempt"]),
                         ("started", "T1", 1, "haiku:low"))
        run = self.hc_runs()
        self.assertEqual(len(run), 1)
        msg = run[0]["argv"][-1]
        for words in ("Fix round 1 of 2", "push to p/T1 only", "Never comment on, review or merge the PR",
                      "never force-push", "--status done", "T1-gate.tail.log"):
            self.assertIn(words, msg)
        with open(os.path.join(self.handoffs, "T1-gate.tail.log")) as f:
            tail = f.read()
        self.assertIn("build: " + FAIL_URL, tail)
        self.assertIn("Error: test_x failed", tail)
        self.assertEqual([(l["task"], l["result"]) for l in self.ledger() if l.get("role") == "worker"],
                         [("T1", "fail")])
        w = self.sidecar(1)
        self.assertEqual((w["fix_rounds"], w["stage"], w["cost_recorded_attempt"], w["fail_cost_sha"]),
                         (1, "fixing", 0, SHA))
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("attempts")), ("running", "haiku:low"))
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["sha"]), ("waiting", NEW_SHA))
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("term")), ("waiting", None))
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["fix_rounds"], w["expect_new_head"]), ("checks", 1, True))
        out = self.watch("--once")
        self.assertEqual(out["event"], "pending")  # not head_moved
        self.assertEqual(self.sidecar(1)["head_sha"], NEW_SHA)
        self.assertEqual(self.task(1).get("status"), "waiting")

    def test_a_round_that_pushed_nothing_blocks(self):
        self.failed()
        self.agent(push=False)
        self.fix()
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual(out["event"], "blocked")
        self.assertIn("pushed nothing", out["why"])
        self.assertEqual(self.task(1).get("status"), "blocked")
        w = self.sidecar(1)
        self.assertNotIn("expect_new_head", w)
        self.assertEqual((w["stage"], w["cost_recorded_attempt"]), ("fix_needed", 1))

    def test_a_fix_agent_that_exits_blocks_without_the_ladder(self):
        self.failed()
        self.agent(exits=True)
        self.fix()
        out = self.hsk("wait", self.tasks, "T1")
        self.assertEqual(out["event"], "blocked")
        self.assertIn("exited", out["why"])
        self.assertEqual(len(self.hc_runs()), 1)  # no triage agent, no escalation
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("term"), t.get("attempts")), ("blocked", None, "haiku:low"))
        self.assertEqual([l["result"] for l in self.ledger() if l.get("role") == "worker"], ["fail", "exit"])
        self.assertEqual(self.sidecar(1)["stage"], "fix_needed")
        self.assertNotIn("reset", json.dumps(self.events()))
        # hsk triage, if called, takes the same path.
        self.set_sidecar(1, stage="fixing")
        out = self.hsk("triage", self.tasks, "T1", "--result", "timeout")
        self.assertEqual(out["event"], "blocked")
        self.assertEqual(len(self.hc_runs()), 1)

    def test_repo_busy_while_another_task_in_the_repo_runs(self):
        self.failed(waiting(1), "repo . · tier haiku · effort low · gate cmd:true · status running")
        self.assertEqual(self.fix(), {"event": "repo_busy", "task": "T1"})
        self.assertEqual(self.hc_runs(), [])
        self.assertEqual(self.task(1).get("status"), "waiting")
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["fix_rounds"]), ("fix_needed", 0))

    def test_the_cap_blocks_and_yes_grants_exactly_one_more(self):
        self.failed()
        self.set_sidecar(1, fix_rounds=2)
        out = self.fix()
        self.assertEqual((out["event"], out["why"]), ("blocked", "fix_round_cap"))
        self.assertEqual(self.hc_runs(), [])
        self.assertEqual(self.task(1).get("status"), "blocked")
        self.agent()
        out = self.fix("--yes")
        self.assertEqual((out["event"], out["fix_round"]), ("started", 3))
        w = self.sidecar(1)
        self.assertEqual((w["fix_rounds"], w["extra_fix_rounds"]), (3, 1))
        self.assertEqual(self.task(1).get("status"), "running")
        self.hsk("wait", self.tasks, "T1")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        self.set_sidecar(1, stage="fix_needed")
        out = self.fix()
        self.assertEqual((out["event"], out["why"]), ("blocked", "fix_round_cap"))
        self.assertEqual(len(self.hc_runs()), 1)

    def test_a_pr_on_another_branch_starts_nothing(self):
        self.failed(headRefName="renovate/deps")
        out = self.fix("--yes")
        self.assertEqual((out["event"], out["task"]), ("blocked", "T1"))
        self.assertIn("renovate/deps", out["why"])
        self.assertEqual(self.hc_runs(), [])
        self.assertEqual(self.task(1).get("status"), "blocked")

    def test_pr_rule_fix_and_watch_merged_reuse_and_remove_herdr_worktree(self):
        import subprocess
        app = os.path.join(os.path.dirname(self.plans), "app")
        os.makedirs(app)
        git = ["git", "-C", app, "-c", "user.name=t", "-c", "user.email=t@e"]
        subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "base"], check=True)
        line = "repo app · tier haiku · effort low · gate pr · status waiting · pr %s" % (URL % 1)
        self.failed(line)
        self.agent()
        expected_wt = os.path.join(self.e.worktrees, "app", "p-T1")
        out = self.fix()
        self.assertEqual(out["event"], "started")
        with open(self.hc_state) as f:
            terms = json.load(f)["terminals"]
        self.assertEqual(terms[out["term"]]["cwd"], expected_wt)
        self.assertTrue(os.path.isdir(expected_wt))
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        self.assertTrue(os.path.isdir(expected_wt))
        # Now pr.md check runs on the green new head in the exact same worktree and keeps it on disk.
        rule = os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.md")
        write(rule, "Check {pr}.\n")
        gate_file = os.path.join(self.handoffs, "T1-gate.md")
        green_pr = {"prs": {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1",
                                                headRefOid=NEW_SHA)}}
        write(self.gh_state, json.dumps(green_pr))
        self.assertEqual(self.watch("--once")["event"], "pr_rule_ready")
        with open(self.hc_state) as f:
            s = json.load(f)
        s["rules"] = [{"on": "run", "match": "Evaluate this rule once", "status": "done", "turn_add": 1,
                       "write": [[gate_file, "gate: pass ok\n"],
                                 [os.path.join(self.handoffs, ".T1-gate.md.ok"), {"gate": "pass"}]]}]
        write(self.hc_state, json.dumps(s))
        self.assertEqual(self.hsk("pr-rule", self.tasks, "T1")["event"], "checks_passed")
        with open(self.hc_state) as f:
            s2 = json.load(f)
        pr_rule_runs = [r for r in self.hc_runs() if "Evaluate this rule once" in " ".join(r["argv"])]
        self.assertEqual(len(pr_rule_runs), 1)
        self.assertIn(expected_wt, pr_rule_runs[0]["argv"])
        self.assertTrue(os.path.isdir(expected_wt))
        # Once the PR merges, `hsk watch` records `merged` and removes the Herdr worktree automatically.
        merged_pr = {"prs": {URL % 1: fake_gh.pr(URL % 1, state="MERGED", contexts=self.green(),
                                                 headRefName="p/T1", headRefOid=NEW_SHA)}}
        write(self.gh_state, json.dumps(merged_pr))
        self.assertEqual(self.watch("--once")["event"], "merged")
        self.assertTrue(self.task(1).get("merged"))
        self.assertFalse(os.path.exists(expected_wt))

    def toml(self, text):
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"), text)

    def test_bot_feedback_routes_to_fix_resolves_bot_thread_and_reaches_ready(self):
        rereq_log = os.path.join(self.e.root, "rereq.txt")
        ready_log = os.path.join(self.e.root, "on_ready.txt")
        self.toml('[approval]\nrequire = "none"\nfeedback = "all"\nbots = ["review-bot"]\n'
                  '[approval.rerequest."review-bot"]\ncmd = "echo {head_sha} >> %s"\n'
                  '[hooks]\non_ready = "echo {head_sha} >> %s"\n' % (rereq_log, ready_log))
        self.tasksfile([waiting(1)])
        bot_th = fake_gh.thread("review-bot", "guard against empty input", path="app.py", line=42, bot=True,
                                url=URL % 1 + "#discussion_r42", id="PRRT_42")
        s1 = {"prs": {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1", headRefOid=SHA,
                                          reviews=[fake_gh.review("review-bot", "CHANGES_REQUESTED", bot=True,
                                                                  commit=SHA, body="one blocker")])},
              "threads": {URL % 1: [bot_th]}}
        write(self.gh_state, json.dumps(s1))
        ev = self.watch("--once")
        self.assertEqual(ev["event"], "feedback_found")
        # Fix worker pushes NEW_SHA and resolves the listed bot's thread (threads empty on NEW_SHA).
        s2_pending_bot = {"prs": {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1",
                                                      headRefOid=NEW_SHA, reviews=s1["prs"][URL % 1]["reviews"])},
                          "threads": {URL % 1: [dict(bot_th, isResolved=True)]}}
        writes = [[self.gh_state, json.dumps(s2_pending_bot)],
                  [self.handoff, "# T1 handoff\n**Status:** done\n"], [self.report, {"status": "done"}]]
        with open(self.hc_state) as f:
            hs = json.load(f)
        hs["rules"] = [{"on": "run", "match": "Fix round", "status": "working",
                        "then": [{"delay": 0.2, "status": "done", "turn_add": 1, "write": writes}]}]
        write(self.hc_state, json.dumps(hs))
        out = self.fix()
        self.assertEqual((out["event"], out["fix_round"]), ("started", 1))
        msg = self.hc_runs()[0]["argv"][-1]
        for expected in ("app.py:42", URL % 1 + "#discussion_r42", "guard against empty input", "one blocker",
                         "only when its author is a listed bot (review-bot)", "only after pushing the fix",
                         "Never resolve a human's thread"):
            self.assertIn(expected, msg)
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        # On NEW_SHA: rerequest runs once, bot has not reviewed NEW_SHA yet -> pending.
        self.assertEqual(self.watch("--once")["event"], "pending")
        with open(rereq_log) as f:
            self.assertEqual(f.read().splitlines(), [NEW_SHA])
        # Bot reviews NEW_SHA cleanly -> checks_passed, then on_ready + ready!
        s2_clean = dict(s2_pending_bot)
        s2_clean["prs"] = {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1", headRefOid=NEW_SHA,
                                               reviews=s1["prs"][URL % 1]["reviews"] + [
                                                   fake_gh.review("review-bot", "COMMENTED", bot=True, commit=NEW_SHA,
                                                                  body="all clean")])}
        write(self.gh_state, json.dumps(s2_clean))
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        self.assertEqual(self.watch("--once"),
                         {"event": "ready", "task": "T1", "pr": URL % 1, "sha": NEW_SHA, "effective_merge": "never"})
        with open(ready_log) as f:
            self.assertEqual(f.read().splitlines(), [NEW_SHA])

    def test_human_thread_is_not_resolved_by_worker_and_does_not_loop(self):
        self.toml('[approval]\nrequire = "forge"\nfeedback = "all"\nbots = ["review-bot"]\n')
        self.tasksfile([waiting(1, "done")])
        hum_th = fake_gh.thread("alice", "extract helper here", path="lib.py", line=19, bot=False,
                                url=URL % 1 + "#discussion_r19", id="PRRT_19")
        bot_ok = fake_gh.review("review-bot", "COMMENTED", bot=True, commit=SHA)
        write(self.gh_state, json.dumps({
            "prs": {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1", headRefOid=SHA,
                                        reviews=[bot_ok])},
            "threads": {URL % 1: [hum_th]},
        }))
        ev = self.watch("--once")
        self.assertEqual(ev["event"], "feedback_found")
        self.assertEqual(self.task(1).get("status"), "waiting")
        # Worker pushes NEW_SHA and leaves Alice's human thread unresolved (isResolved=False).
        s_after = {
            "prs": {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1", headRefOid=NEW_SHA,
                                        reviews=[bot_ok, fake_gh.review("review-bot", "COMMENTED", bot=True,
                                                                        commit=NEW_SHA)])},
            "threads": {URL % 1: [hum_th]},
        }
        writes = [[self.gh_state, json.dumps(s_after)],
                  [self.handoff, "# T1 handoff\n**Status:** done\n"], [self.report, {"status": "done"}]]
        with open(self.hc_state) as f:
            hs = json.load(f)
        hs["rules"] = [{"on": "run", "match": "Fix round", "status": "working",
                        "then": [{"delay": 0.2, "status": "done", "turn_add": 1, "write": writes}]}]
        write(self.hc_state, json.dumps(hs))
        self.assertEqual(self.fix()["event"], "started")
        msg = self.hc_runs()[0]["argv"][-1]
        self.assertIn("lib.py:19", msg)
        self.assertIn("Never resolve a human's thread", msg)
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        self.assertIn(URL % 1 + "#discussion_r19", self.sidecar(1)["handled_comments"])
        # Checks + bot pass on NEW_SHA -> checks_passed (no second feedback_found loop!), but ready waits
        # until Alice resolves her thread and approves.
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        self.assertEqual(self.watch("--once")["event"], "pending")
        s_resolved = {
            "prs": {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1", headRefOid=NEW_SHA,
                                        reviewDecision="APPROVED",
                                        reviews=s_after["prs"][URL % 1]["reviews"] + [
                                            fake_gh.review("alice", "APPROVED", commit=NEW_SHA)])},
            "threads": {URL % 1: [dict(hum_th, isResolved=True)]},
        }
        write(self.gh_state, json.dumps(s_resolved))
        self.assertEqual(self.watch("--once")["event"], "ready")

    def test_ci_host_hint_and_log_and_custom_fix_instructions(self):
        skill_file = os.path.join(self.xdg, "herdr-spec-kit", "gates", "bot-fix.md")
        write(skill_file, "Custom fix skill for {pr} on {branch} ({task}).\n")
        self.toml(
            '[ci."ci.example.com"]\n'
            'hint = "Inspect {name} at {url} ({head_sha})"\n'
            'log = "printf \'line1\\nERROR: broken widget in %s\\n\'"\n'
            '[fix]\n'
            'instructions_file = "bot-fix.md"\n'
            'checks_instructions = "Checks note for {head_sha}"\n'
            'feedback_instructions = "Feedback-only note"\n' % SHA[:7]
        )
        ext_url = "https://ci.example.com/job/99"
        self.failed(contexts=[fake_gh.status_context("ext/build", "FAILURE", url=ext_url)])
        self.agent()
        self.assertEqual(self.fix()["event"], "started")
        msg = self.hc_runs()[0]["argv"][-1]
        self.assertIn("CI hint (ext/build): Inspect ext/build at %s (%s)" % (ext_url, SHA), msg)
        self.assertIn("ERROR: broken widget in " + SHA[:7], msg)
        self.assertIn("Custom fix skill for %s on p/T1 (T1)." % (URL % 1), msg)
        self.assertIn("Checks note for " + SHA, msg)
        self.assertNotIn("Feedback-only note", msg)
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        # A missing [fix] instructions_file fails closed without starting a worker or spending a fix round.
        self.toml('[fix]\ninstructions_file = "missing-skill.md"\n')
        self.set_sidecar(1, stage="fix_needed", fix_rounds=0)
        code, _, err = self.e.hsk("fix", self.tasks, "T1")
        self.assertEqual(code, 1)
        self.assertIn("instructions_file", err)
        self.assertEqual(self.sidecar(1)["fix_rounds"], 0)

    def test_feedback_respects_round_cap_and_approval_guard(self):
        self.toml('[checks]\nmax_fix_rounds = 1\n[approval]\nfeedback = "all"\nbots = ["review-bot"]\n')
        self.tasksfile([waiting(1)])
        bot_th = fake_gh.thread("review-bot", "still buggy", path="a.py", line=3, bot=True)
        write(self.gh_state, json.dumps({
            "prs": {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1", headRefOid=SHA,
                                        reviewDecision="APPROVED",
                                        reviews=[fake_gh.review("review-bot", "COMMENTED", bot=True, commit=SHA)])},
            "threads": {URL % 1: [bot_th]},
            "branch_rules": {URL % 1: "FORBIDDEN"},
        }))
        # Approved PR where push clears approval: watch asks once, and fix without --yes refuses.
        ev = self.watch("--once")
        self.assertEqual((ev["event"], ev["kind"]), ("ask", "push_clears_approval"))
        code, _, err = self.e.hsk("fix", self.tasks, "T1")
        self.assertEqual(code, 1)
        self.assertIn("--yes", err)
        # At the round cap without --yes (with cleared_by_push=false): blocks with fix_round_cap.
        self.toml('[checks]\nmax_fix_rounds = 1\n[approval]\nfeedback = "all"\nbots = ["review-bot"]\n'
                  'cleared_by_push = false\n')
        self.set_sidecar(1, fix_rounds=1)
        out = self.fix()
        self.assertEqual((out["event"], out["why"]), ("blocked", "fix_round_cap"))
        self.assertEqual(self.task(1).get("status"), "blocked")


class FixWithoutPush(WatchCase):
    """A fix round that pushes nothing: after pr_rule_failed the rule decides; after checks or feedback it blocks."""

    state, failed, agent, hsk, fix = Fix.state, Fix.failed, Fix.agent, Fix.hsk, Fix.fix

    def setUp(self):
        super().setUp()
        self.e.env.update(HSK_POLL="0.01", HSK_START_SECONDS="0.3")
        self.report = os.path.join(self.handoffs, ".T1.report")
        self.handoff = os.path.join(self.handoffs, "T1.md")
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.md"), "The description of {pr} says why.\n")
        self.gate_file = os.path.join(self.handoffs, "T1-gate.md")

    def green_pr(self):
        rec = dict(contexts=self.green(), headRefName="p/T1", headRefOid=SHA)
        write(self.gh_state, json.dumps({"prs": {URL % 1: fake_gh.pr(URL % 1, **rec)}}))

    def rule_agent(self, result, why):
        writes = [[self.gate_file, "gate: %s %s\n" % (result, why)],
                  [os.path.join(self.handoffs, ".T1-gate.md.ok"), {"gate": result}]]
        with open(self.hc_state) as f:
            s = json.load(f)
        s["rules"] = [{"on": "run", "match": "Evaluate this rule once", "status": "done", "turn_add": 1,
                       "write": writes}]
        write(self.hc_state, json.dumps(s))

    def description_fix(self):
        """pr.md fails on the description, and a fix round edits it (as gh pr edit would): no commit."""
        self.tasksfile([waiting(1)])
        self.green_pr()
        self.set_sidecar(1, stage="pr_rule", head_sha=SHA)
        self.rule_agent("fail", "the description is empty")
        self.assertEqual(self.hsk("pr-rule", self.tasks, "T1")["event"], "pr_rule_failed")
        self.agent(push=False)
        self.assertEqual(self.fix()["event"], "started")
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["sha"]), ("waiting", SHA))
        self.assertIn("re-runs the pr.md rule", out["why"])
        self.assertEqual(self.task(1).get("status"), "waiting")
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["rule_recheck"], w["stage_event"]["event"]), ("pr_rule", True, "pr_rule_ready"))
        # The watcher hands the rule back to the coordinator, the same event as any pr.md turn.
        self.assertEqual(self.watch("--once")["event"], "pr_rule_ready")

    def test_a_description_fix_passes_when_the_rule_passes_again(self):
        self.description_fix()
        self.rule_agent("pass", "says what and why")
        self.assertEqual(self.hsk("pr-rule", self.tasks, "T1"), {"event": "checks_passed", "task": "T1"})
        self.assertEqual(self.task(1).get("status"), "done")
        w = self.sidecar(1)
        self.assertEqual(w["stage"], "done")
        self.assertNotIn("rule_recheck", w)
        # The watch goes on from the same head: the PR waits for approval, with no person needed before.
        self.assertEqual(self.watch("--once")["event"], "awaiting_approval")
        self.assertIn(("T1", "pr_rule_recheck"), [(e["task"], e.get("why")) for e in self.events()])

    def test_a_description_fix_blocks_with_the_rules_reason_when_it_still_fails(self):
        self.description_fix()
        self.rule_agent("fail", "the description still has no why")
        out = self.hsk("pr-rule", self.tasks, "T1")
        self.assertEqual((out["event"], out["task"], out["why"]), ("blocked", "T1", "the description still has no why"))
        self.assertIn("still fails: the description still has no why", out["say"])
        self.assertEqual(self.task(1).get("status"), "blocked")
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["stage_event"]["event"]), ("fix_needed", "pr_rule_failed"))
        self.assertNotIn("rule_recheck", w)
        self.assertIn(("T1", "blocked", "pr_rule_still_failed"),
                      [(e["task"], e.get("status"), e.get("why")) for e in self.events()])

    def test_a_feedback_round_that_only_replied_goes_on_watching(self):
        self.tasksfile([waiting(1)])
        self.green_pr()
        th = {"author": "alice", "bot": False, "path": "a.py", "line": 1, "body": "rename", "url": URL % 1 + "#c1"}
        self.set_sidecar(1, stage="fix_needed", head_sha=SHA, stage_event={
            "event": "feedback_found", "task": "T1", "pr": URL % 1, "sha": SHA, "threads": [th], "reviews": []})
        self.agent(push=False)
        self.assertEqual(self.fix()["event"], "started")
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["sha"]), ("waiting", SHA))
        self.assertIn("without a push", out["why"])
        self.assertEqual(self.task(1).get("status"), "waiting")
        w = self.sidecar(1)
        self.assertEqual(w["stage"], "checks")
        self.assertNotIn("stage_event", w)
        self.assertIn(URL % 1 + "#c1", w["handled_comments"])
        self.assertIn(("T1", "fix_replied"), [(e["task"], e.get("why")) for e in self.events()])

    def test_a_checks_round_that_pushed_nothing_blocks(self):
        self.failed()
        self.agent(push=False)
        self.fix()
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual(out["event"], "blocked")
        self.assertIn("pushed nothing", out["why"])
        self.assertNotIn("rule_recheck", self.sidecar(1))


class ReviewBodyFinding(WatchCase):
    """A bot's review-body finding with no thread: the round is told to reply on the PR, and a round that only
    replies is not blocked as having pushed nothing; the watch then leaves that finding alone."""

    state, agent, hsk, fix = Fix.state, Fix.agent, Fix.hsk, Fix.fix
    BODY = "Risk: medium\nWhy retry twice before failing?"

    def setUp(self):
        super().setUp()
        self.e.env.update(HSK_POLL="0.01", HSK_START_SECONDS="0.3")
        self.report = os.path.join(self.handoffs, ".T1.report")
        self.handoff = os.path.join(self.handoffs, "T1.md")
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"),
              '[approval]\nbots = ["review-bot"]\nfeedback = "bots"\n'
              'assessment_pattern = "Risk:\\\\s*(?P<level>low|medium|high)"\n')
        rec = dict(contexts=self.green(), headRefName="p/T1", headRefOid=SHA,
                   reviews=[fake_gh.review("review-bot[bot]", "COMMENTED", bot=True, commit=SHA, body=self.BODY,
                                           url=URL % 1 + "#r1")])
        write(self.gh_state, json.dumps({"prs": {URL % 1: fake_gh.pr(URL % 1, **rec)}}))

    def found(self):
        for _ in range(3):
            ev = self.watch("--once")
            if ev["event"] == "feedback_found":
                return ev
        self.fail("no feedback_found: %s" % ev)

    def test_a_body_only_finding_gets_a_reply_and_is_not_raised_again(self):
        self.tasksfile([waiting(1)])
        ev = self.found()
        self.assertEqual((ev["threads"], [r["url"] for r in ev["reviews"]]), ([], [URL % 1 + "#r1"]))
        self.agent(push=False)
        self.assertEqual(self.fix()["event"], "started")
        msg = self.hc_runs()[-1]["argv"][-1]
        self.assertIn("needs a reply on the PR", msg)
        self.assertIn("Post it even when the round changes nothing", msg)
        with open(os.path.join(self.handoffs, "T1-gate.tail.log")) as f:
            self.assertIn("review body, no thread, medium", f.read())
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["sha"]), ("waiting", SHA))
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["handled_reviews"]), ("checks", [URL % 1 + "#r1"]))
        for _ in range(3):
            self.assertNotEqual(self.watch("--once").get("event"), "feedback_found")

    def test_a_thread_finding_alone_gets_no_body_reply_rule(self):
        self.tasksfile([waiting(1)])
        th = {"author": "review-bot", "bot": True, "path": "a.py", "line": 1, "body": "rename", "url": URL % 1 + "#c1"}
        self.set_sidecar(1, stage="fix_needed", head_sha=SHA, stage_event={
            "event": "feedback_found", "task": "T1", "pr": URL % 1, "sha": SHA, "threads": [th], "reviews": []})
        self.agent(push=False)
        self.fix()
        self.assertNotIn("needs a reply on the PR", self.hc_runs()[-1]["argv"][-1])


class AnswerAndNote(WatchCase):
    """hsk answer with no live agent resumes the task's saved session; hsk fix --note reaches the round."""

    state, failed, agent, hsk, fix = Fix.state, Fix.failed, Fix.agent, Fix.hsk, Fix.fix
    WORDS = "Keep two retries: the upstream API drops one call in fifty."

    def setUp(self):
        super().setUp()
        self.e.env.update(HSK_POLL="0.01", HSK_START_SECONDS="0.3")
        self.report = os.path.join(self.handoffs, ".T1.report")
        self.handoff = os.path.join(self.handoffs, "T1.md")

    def settled_fix(self):
        """A fix round that pushed and settled: the agent is ended, its session saved."""
        self.failed()
        self.agent()
        session = self.fix()["session"]
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        self.assertIsNone(self.task(1).get("term"))
        return session

    def answer_rule(self, push=False):
        writes = [[self.handoff, "# T1 handoff\n**Status:** done\n"], [self.report, {"status": "done"}]]
        if push:
            writes.insert(0, [self.gh_state, json.dumps(self.state(head="c" * 40, contexts=[]))])
        with open(self.hc_state) as f:
            s = json.load(f)
        s["rules"] = [{"on": "run", "match": "Keep two retries", "status": "working",
                       "then": [{"delay": 0.2, "status": "done", "turn_add": 1, "write": writes}]}]
        write(self.hc_state, json.dumps(s))

    def test_answer_resumes_the_saved_session_and_puts_the_pr_back(self):
        session = self.settled_fix()
        self.e.transcript(session, ['{"type": "user"}'])
        before = self.sidecar(1)["stage"]
        self.answer_rule()
        code, out, err = self.e.hsk("answer", self.tasks, "T1", stdin=self.WORDS + "\n")
        self.assertEqual(code, 0, err)
        self.assertEqual((out["ok"], out["resumed"]), (True, session))
        argv = self.hc_runs()[-1]["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], session)
        self.assertEqual(argv[-1], self.WORDS)
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("attempts")), ("running", "haiku:low"))  # no new attempt
        self.assertEqual(self.sidecar(1)["stage"], "fixing")
        self.assertEqual(self.sidecar(1)["fix_rounds"], 1)  # an answer is not a fix round
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual(out["event"], "waiting")
        self.assertEqual(self.task(1).get("status"), "waiting")
        w = self.sidecar(1)
        self.assertEqual(w["stage"], before)
        self.assertNotIn("answer_round", w)
        self.assertIn(session, [e.get("resumed") for e in self.events() if e.get("event") == "answered"])
        self.assertIn("answer_replied", [e.get("why") for e in self.events()])
        self.assertNotIn(self.WORDS, json.dumps(self.events()))

    def test_an_answer_that_pushes_is_followed_like_a_fix_push(self):
        session = self.settled_fix()
        self.e.transcript(session, ['{"type": "user"}'])
        self.answer_rule(push=True)
        code, out, err = self.e.hsk("answer", self.tasks, "T1", stdin=self.WORDS)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["sha"]), ("waiting", "c" * 40))
        self.assertEqual(self.sidecar(1)["stage"], "checks")

    def test_answer_without_a_live_agent_or_saved_session_fails_and_changes_nothing(self):
        self.tasksfile([waiting(1, "blocked")])
        code, out, err = self.e.hsk("answer", self.tasks, "T1", stdin=self.WORDS)
        self.assertEqual(code, 1)
        self.assertIn("no saved session", err)
        self.assertEqual(self.task(1).get("status"), "blocked")
        self.assertEqual(self.hc_runs(), [])

    def test_fix_note_reaches_the_rounds_prompt(self):
        self.failed()
        self.agent()
        self.assertEqual(self.fix("--note", self.WORDS)["event"], "started")
        msg = self.hc_runs()[-1]["argv"][-1]
        self.assertIn("The person's note for this round, word for word:\n" + self.WORDS, msg)
        self.assertIn(("T1", True), [(e["task"], e.get("note")) for e in self.events() if e.get("by") == "fix"])
        self.assertNotIn(self.WORDS, json.dumps(self.events()))


class FixRequest(WatchCase):
    """hsk fix --request: a person-requested change to an open PR."""

    state, failed, agent, hsk, fix = Fix.state, Fix.failed, Fix.agent, Fix.hsk, Fix.fix
    WORDS = "Drop foo.py and bar.py from this PR; we will split them into a follow-up task."

    def setUp(self):
        super().setUp()
        self.e.env.update(HSK_POLL="0.01", HSK_START_SECONDS="0.3")
        self.report = os.path.join(self.handoffs, ".T1.report")
        self.handoff = os.path.join(self.handoffs, "T1.md")

    def request_agent(self, push=True, exits=False, head=NEW_SHA):
        if exits:
            rule = {"on": "run", "match": "the person's request", "status": "working",
                    "then": [{"delay": 0.3, "state": "finished"}]}
        else:
            writes = [[self.handoff, "# T1 handoff\n**Status:** done\n"], [self.report, {"status": "done"}]]
            if push:
                writes.insert(0, [self.gh_state, json.dumps(self.state(head=head, contexts=[]))])
            rule = {"on": "run", "match": "the person's request", "status": "working",
                    "then": [{"delay": 0.2, "status": "done", "turn_add": 1, "write": writes}]}
        with open(self.hc_state) as f:
            s = json.load(f)
        s["rules"] = [rule]
        write(self.hc_state, json.dumps(s))

    def test_request_pushes_records_attempt_and_watch_takes_new_sha_and_rerequests_bot(self):
        rereq_log = os.path.join(self.e.root, "rereq.log")
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"),
              '[approval]\nbots = ["review-bot"]\n'
              '[approval.rerequest."review-bot"]\ncmd = "echo {head_sha} >> %s"\n'
              '[fix]\ninstructions = "Always run unit tests on {branch}."\n'
              'checks_instructions = "ONLY_FOR_CHECKS"\n'
              'feedback_instructions = "ONLY_FOR_FEEDBACK"\n' % rereq_log)
        self.tasksfile([waiting(1, "done") + " · merge ask · attempts haiku:low"])
        write(self.gh_state, json.dumps(self.state(head=SHA, contexts=self.green())))
        self.set_sidecar(1, stage="done", head_sha=SHA, fix_rounds=0, cost_recorded_attempt=1)
        self.request_agent(push=True)
        out = self.fix("--request", self.WORDS)
        self.assertEqual((out["event"], out["task"], out["fix_round"], out["attempt"], out["request"]),
                         ("started", "T1", 1, "haiku:low", True))
        msg = self.hc_runs()[-1]["argv"][-1]
        self.assertIn("The person's request, word for word:\n" + self.WORDS, msg)
        self.assertIn("Always run unit tests on p/T1.", msg)
        self.assertNotIn("ONLY_FOR_CHECKS", msg)
        self.assertNotIn("ONLY_FOR_FEEDBACK", msg)
        self.assertNotIn("Failure:", msg)
        self.assertEqual(self.task(1).get("attempts"), "haiku:low>haiku:low")
        self.assertEqual(self.task(1).get("merge"), "ask")
        self.assertIn(("T1", True), [(e["task"], e.get("request")) for e in self.events() if e.get("by") == "fix"])
        self.assertNotIn(self.WORDS, json.dumps(self.events()))
        # Wait and settle: pushes NEW_SHA, marks expect_new_head, back to waiting.
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["sha"]), ("waiting", NEW_SHA))
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["fix_rounds"], w["extra_fix_rounds"], w["request_rounds"],
                          w["expect_new_head"]), ("checks", 1, 1, 1, True))
        # hsk watch takes NEW_SHA without head_moved and fires [approval.rerequest].
        out = self.watch("--once")
        self.assertEqual(out["event"], "pending")
        w = self.sidecar(1)
        self.assertEqual((w["head_sha"], w["kit_pushed_sha"]), (NEW_SHA, NEW_SHA))
        self.assertEqual(self.task(1).get("status"), "waiting")
        with open(rereq_log) as f:
            self.assertEqual(f.read().strip(), NEW_SHA)
        # Once checks and bot review pass on NEW_SHA, task becomes done and records attempt 2 in the ledger.
        rec = fake_gh.pr(URL % 1, headRefName="p/T1", headRefOid=NEW_SHA, contexts=self.green(),
                         reviews=[{"author": {"login": "review-bot", "__typename": "Bot"}, "state": "COMMENTED",
                                   "commit": {"oid": NEW_SHA}, "body": "looks good"}])
        write(self.gh_state, json.dumps({"prs": {URL % 1: rec}}))
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertEqual([(l["task"], l["attempt"], l["result"]) for l in self.ledger() if l.get("role") == "worker"],
                         [("T1", 2, "pass")])

    def test_request_does_not_consume_max_fix_rounds_and_bypasses_on_fail_ask(self):
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"),
              '[checks]\non_fail = "ask"\nmax_fix_rounds = 1\n')
        self.tasksfile([waiting(1, "done") + " · merge ask"])
        write(self.gh_state, json.dumps(self.state(head=SHA, contexts=self.green())))
        self.set_sidecar(1, stage="done", head_sha=SHA, fix_rounds=0)
        self.request_agent(push=True)
        # Works without --yes even when on_fail = "ask".
        out = self.fix("--request", self.WORDS)
        self.assertEqual((out["event"], out["fix_round"]), ("started", 1))
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        # Full max_fix_rounds (1) is still available for an automated CI failure afterward.
        third_sha = "c" * 40
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"),
              '[checks]\non_fail = "fix"\nmax_fix_rounds = 1\n')
        write(self.gh_state, json.dumps(self.state(head=NEW_SHA)))
        self.assertEqual(self.watch("--once")["event"], "checks_failed")
        writes = [[self.gh_state, json.dumps(self.state(head=third_sha, contexts=[]))],
                  [self.handoff, "# T1 handoff\n**Status:** done\n"], [self.report, {"status": "done"}]]
        with open(self.hc_state) as f:
            s = json.load(f)
        s["rules"] = [{"on": "run", "match": "Fix round", "status": "working",
                       "then": [{"delay": 0.2, "status": "done", "turn_add": 1, "write": writes}]}]
        write(self.hc_state, json.dumps(s))
        out = self.fix()
        self.assertEqual((out["event"], out["fix_round"]), ("started", 2))
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        # Now at cap (2 of 2): another automated failure blocks, but a person's --request still runs.
        self.set_sidecar(1, stage="fix_needed", stage_event={"event": "checks_failed", "sha": third_sha, "failed": []})
        out = self.fix()
        self.assertEqual((out["event"], out["why"]), ("blocked", "fix_round_cap"))
        self.request_agent(push=True, head="d" * 40)
        out = self.fix("--request", self.WORDS)
        self.assertEqual((out["event"], out["fix_round"], out["request"]), ("started", 3, True))

    def test_request_still_guards_approved_pr_until_yes(self):
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"),
              '[approval]\ncleared_by_push = true\n')
        self.tasksfile([waiting(1, "done") + " · merge ask"])
        write(self.gh_state, json.dumps(self.state(head=SHA, contexts=self.green(), reviewDecision="APPROVED")))
        self.set_sidecar(1, stage="done", head_sha=SHA)
        code, _, err = self.e.hsk("fix", self.tasks, "T1", "--request", self.WORDS)
        self.assertEqual(code, 1)
        self.assertIn("approved", err)
        self.assertIn("--yes", err)
        self.assertEqual(self.hc_runs(), [])
        self.request_agent(push=True)
        out = self.fix("--request", self.WORDS, "--yes")
        self.assertEqual((out["event"], out["request"]), ("started", True))

    def test_request_refuses_merged_closed_empty_and_both_note(self):
        # Already merged on task line.
        self.tasksfile([waiting(1, "done") + " · merged 2026-12-10T00:00:00Z"])
        write(self.gh_state, json.dumps(self.state(head=SHA, state="MERGED")))
        code, _, err = self.e.hsk("fix", self.tasks, "T1", "--request", self.WORDS)
        self.assertEqual(code, 1)
        self.assertIn("merged", err)
        self.assertIn("tasks.py add", err)
        self.assertEqual(self.hc_runs(), [])
        # Merged on forge even before watcher recorded it.
        self.tasksfile([waiting(1, "done")])
        write(self.gh_state, json.dumps(self.state(head=SHA, state="MERGED")))
        code, _, err = self.e.hsk("fix", self.tasks, "T1", "--request", self.WORDS)
        self.assertEqual(code, 1)
        self.assertIn("merged", err)
        # Closed PR.
        write(self.gh_state, json.dumps(self.state(head=SHA, state="CLOSED")))
        code, _, err = self.e.hsk("fix", self.tasks, "T1", "--request", self.WORDS)
        self.assertEqual(code, 1)
        self.assertIn("CLOSED", err)
        # Empty request and combining --request with --note.
        write(self.gh_state, json.dumps(self.state(head=SHA, contexts=self.green())))
        code, _, err = self.e.hsk("fix", self.tasks, "T1", "--request", "   ")
        self.assertEqual(code, 1)
        self.assertIn("empty", err)
        code, _, err = self.e.hsk("fix", self.tasks, "T1", "--request", self.WORDS, "--note", "extra")
        self.assertEqual(code, 1)
        self.assertIn("not both", err)

    def test_request_reruns_pr_rule_after_push(self):
        rule = os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.md")
        write(rule, "Check {pr}.\n")
        self.tasksfile([waiting(1, "done") + " · merge ask"])
        write(self.gh_state, json.dumps(self.state(head=SHA, contexts=self.green())))
        self.set_sidecar(1, stage="done", head_sha=SHA)
        self.request_agent(push=True)
        self.assertEqual(self.fix("--request", self.WORDS)["event"], "started")
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        write(self.gh_state, json.dumps(self.state(head=NEW_SHA, contexts=self.green())))
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"]), ("pr_rule_ready", "T1"))

    def test_request_pushed_nothing_blocks_and_clears_stage_event(self):
        self.tasksfile([waiting(1, "done") + " · merge ask"])
        write(self.gh_state, json.dumps(self.state(head=SHA, contexts=self.green())))
        self.set_sidecar(1, stage="done", head_sha=SHA)
        self.request_agent(push=False)
        self.assertEqual(self.fix("--request", self.WORDS)["event"], "started")
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual(out["event"], "blocked")
        self.assertIn("pushed nothing", out["why"])
        self.assertNotIn("stage_event", self.sidecar(1))

    def test_request_records_unrecorded_previous_attempt_cost_as_pass(self):
        self.tasksfile([waiting(1) + " · attempts haiku:low"])
        write(self.gh_state, json.dumps(self.state(head=SHA, contexts=[])))
        self.set_sidecar(1, stage="checks", head_sha=SHA)
        self.request_agent(push=True)
        self.assertEqual(self.fix("--request", self.WORDS)["event"], "started")
        self.assertEqual([(l["task"], l["attempt"], l["result"]) for l in self.ledger() if l.get("role") == "worker"],
                         [("T1", 1, "pass")])


class Merge(WatchCase):
    """hsk merge: refuses never and ask without --yes, re-checks the PR on the forge, then enqueues on a merge
    queue or merges on the exact head SHA. No logged gh call ever carries --admin or --auto."""

    def setUp(self):
        super().setUp()
        self.gates = os.path.join(self.xdg, "herdr-spec-kit", "gates")

    def tearDown(self):
        for call in self.gh_log():
            argv = " ".join(call["argv"])
            self.assertNotIn("--admin", argv)
            self.assertNotIn("--auto", argv)
        super().tearDown()

    def toml(self, text):
        write(os.path.join(self.gates, "pr.toml"), text)

    def gh(self):
        with open(self.gh_state) as f:
            return json.load(f)

    def gh_log(self):
        return self.gh().get("log", [])

    def merge_calls(self):
        return [c["argv"] for c in self.gh_log() if c["argv"][:2] == ["pr", "merge"]]

    def ready_pr(self, merge="auto", sidecar=True, **over):
        """A done T1 whose PR is green and approved on SHA, as hsk watch left it after `ready`."""
        line = waiting(1, "done") + (" · merge %s" % merge if merge else "")
        self.tasksfile([line])
        rec = dict(contexts=self.green(), reviewDecision="APPROVED", headRefName="p/T1", headRefOid=SHA)
        rec.update(over)
        self.pr_records({1: rec})
        if sidecar:
            self.set_sidecar(1, stage="done", head_sha=SHA, ready_notified_sha=SHA)

    def merge(self, *extra):
        return self.e.hsk("merge", self.tasks, "T1", *extra)

    def refused(self, *extra, words=""):
        code, out, err = self.merge(*extra)
        self.assertEqual(code, 1, (out, err))
        self.assertIn(words, err)
        self.assertEqual(self.merge_calls(), [])
        self.assertEqual(self.gh().get("enqueued", []), [])
        self.assertEqual(self.gh().get("merges", []), [])
        self.assertIn(("T1", "merge_refused"), [(e.get("task"), e.get("event")) for e in self.events()])
        return err

    def merged_ok(self, *extra):
        code, out, err = self.merge(*extra)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, {"event": "merge_requested", "task": "T1", "pr": URL % 1})
        return out

    def test_never_refuses(self):
        self.ready_pr(merge=None)
        self.refused(words="never")
        self.ready_pr(merge="never")
        self.refused("--yes", words="never")

    def test_pr_toml_policy_never_tightens_auto(self):
        self.ready_pr(merge="auto")
        self.toml('[merge]\npolicy = "never"\n')
        self.refused("--yes", words="never")

    def test_ask_refuses_without_yes_and_merges_with_it(self):
        self.ready_pr(merge="ask")
        self.refused(words="--yes")
        self.merged_ok("--yes")
        self.assertEqual(self.gh()["merges"], [{"url": URL % 1, "method": "squash", "sha": SHA,
                                                "delete_branch": False}])

    def test_squash_on_the_exact_head_sha_and_watch_records_merged(self):
        self.ready_pr()
        self.merged_ok()
        self.assertEqual(self.merge_calls(), [["pr", "merge", URL % 1, "--squash", "--match-head-commit", SHA]])
        self.assertIn(("T1", "merge_requested", SHA), [(e.get("task"), e.get("event"), e.get("sha"))
                                                        for e in self.events()])
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"]), ("merged", "T1"))
        self.assertTrue(self.task(1).get("merged"))

    def test_method_and_delete_branch_from_pr_toml(self):
        self.ready_pr()
        self.toml('[merge]\nmethod = "rebase"\ndelete_branch = true\n')
        self.merged_ok()
        self.assertEqual(self.merge_calls(),
                         [["pr", "merge", URL % 1, "--rebase", "--match-head-commit", SHA, "--delete-branch"]])

    def test_refuses_when_the_head_moved(self):
        self.ready_pr(headRefOid=NEW_SHA)
        self.refused(words="head")

    def test_refuses_without_a_watched_green_sha(self):
        self.ready_pr(sidecar=False)
        self.refused(words="green")
        self.set_sidecar(1, stage="checks", head_sha=SHA)
        self.refused(words="green")

    def test_refuses_a_task_that_is_not_done(self):
        self.ready_pr()
        self.tasksfile([waiting(1) + " · merge auto"])
        self.refused(words="not done")

    def test_refuses_when_a_check_is_red(self):
        self.ready_pr(contexts=[fake_gh.check_run("build", conclusion="FAILURE")])
        self.refused(words="checks")

    def test_refuses_when_checks_are_pending_or_missing(self):
        self.ready_pr(contexts=[])
        self.refused(words="checks")

    def test_refuses_when_approval_is_missing(self):
        self.ready_pr(reviewDecision="REVIEW_REQUIRED")
        self.refused(words="approv")

    def test_approval_none_skips_the_review(self):
        self.ready_pr(reviewDecision=None)
        self.toml('[approval]\nrequire = "none"\n')
        self.merged_ok()

    def test_refuses_a_closed_pr(self):
        self.ready_pr(state="CLOSED")
        self.refused(words="CLOSED")

    def test_refuses_when_the_when_command_exits_1(self):
        self.ready_pr()
        self.toml('[merge]\nwhen = "exit 1"\n')
        self.refused(words="when")

    def test_when_gets_quoted_values_and_runs_in_the_repo(self):
        self.ready_pr()
        repo = os.path.join(self.e.root, "work")
        self.toml("[merge]\nwhen = '''test {task} = T1 && test {head_sha} = %s && test {pr} = %s "
                  "&& test \"$(pwd -P)\" = \"$(cd {repo} && pwd -P)\" && test \"$(cd {repo} && pwd -P)\" = "
                  "\"$(cd %s && pwd -P)\"'''\n" % (SHA, URL % 1, repo))
        self.merged_ok()

    def test_enqueues_when_merge_queue_is_enabled(self):
        self.ready_pr(isMergeQueueEnabled=True)
        code, out, err = self.merge()
        self.assertEqual(code, 0, err)
        self.assertEqual(out, {"event": "enqueued", "task": "T1", "pr": URL % 1, "sha": SHA})
        self.assertEqual(self.gh()["enqueued"], ["PR_1"])
        self.assertEqual(self.merge_calls(), [])
        enqueue = [c for c in self.gh_log() if c.get("op") == "EnqueuePullRequest"]
        self.assertEqual([c["vars"] for c in enqueue], [{"id": "PR_1"}])
        self.assertEqual(self.sidecar(1)["stage"], "queued")
        self.assertIn(("T1", "enqueued"), [(e.get("task"), e.get("event")) for e in self.events()])
        # Already queued: a second hsk merge does not enqueue again.
        code, _, err = self.merge()
        self.assertEqual(code, 1)
        self.assertIn("queue", err)
        self.assertEqual(self.gh()["enqueued"], ["PR_1"])

    def test_enqueues_with_method_queue_when_the_flag_is_unreadable(self):
        self.ready_pr(isMergeQueueEnabled="FORBIDDEN")
        self.toml('[merge]\nmethod = "queue"\n')
        code, out, err = self.merge()
        self.assertEqual(code, 0, err)
        self.assertEqual(out["event"], "enqueued")
        self.assertEqual(self.gh()["enqueued"], ["PR_1"])
        self.assertEqual(self.merge_calls(), [])

    def test_a_failed_merge_is_logged_and_exits_1(self):
        self.ready_pr(merge_error="Pull request is not mergeable: required status checks are expected.")
        code, out, err = self.merge()
        self.assertEqual(code, 1, (out, err))
        self.assertIn("not mergeable", err)
        self.assertIn(("T1", "merge_failed"), [(e.get("task"), e.get("event")) for e in self.events()])

    def test_watch_tracks_the_queue_and_reports_dequeued_once(self):
        self.ready_pr(isMergeQueueEnabled=True)
        self.assertEqual(self.merge()[0], 0)
        out = self.watch("--once")
        self.assertEqual(out["event"], "pending")
        self.assertIn("queue queued", out["tasks"][0]["summary"])
        self.assertIn("position 1", out["tasks"][0]["summary"])
        s = self.gh()
        s["prs"][URL % 1].update(mergeQueueEntry=None, timeline=["PullRequestCommit", "RemovedFromMergeQueueEvent"])
        write(self.gh_state, json.dumps(s))
        self.assertEqual(self.watch("--once"), {"event": "dequeued", "task": "T1", "pr": URL % 1})
        w = self.sidecar(1)
        self.assertEqual(w["stage"], "fix_needed")
        self.assertIn(("T1", "dequeued"), [(e.get("task"), e.get("event")) for e in self.events()])
        self.assertEqual(self.watch("--once")["event"], "pending")
        # A dequeued PR is not merged again until it is green on a new head.
        code, _, _ = self.merge()
        self.assertEqual(code, 1)


RUNNING = "repo . · tier haiku · effort low · gate cmd:true · status running · term f1 · owner tick · attempts haiku:low"


class CardMerge(WatchCase):
    """hsk merge applies the check card's cap: an `auto` line whose card says `ask` needs --yes."""

    gh, gh_log, merge_calls = Merge.gh, Merge.gh_log, Merge.merge_calls
    ready_pr, merge, refused, merged_ok = Merge.ready_pr, Merge.merge, Merge.refused, Merge.merged_ok

    def test_card_that_says_ask_refuses_without_yes(self):
        kb = os.path.join(self.e.root, "kb")
        write(os.path.join(kb, "checks", "c.md"),
              "---\ntype: check\nstatus: approved\nrun: c.sh\nmerge_advice: ask\n---\n")
        self.e.env["HSK_CONFIG_JSON"] = json.dumps({"kb": {"dir": kb}})
        self.ready_pr(merge="auto · verify check:c")
        self.refused(words="ask")
        self.assertIn(("T1", "ask_without_yes"),
                      [(e.get("task"), e.get("why")) for e in self.events()])
        self.merged_ok("--yes")


class TickCase(WatchCase):
    """hsk tick outside Herdr: HC_TERMINAL_ID unset, so workers start with --no-parent and owner tick."""

    def setUp(self):
        super().setUp()
        self.e.env.update(HSK_POLL="0.01", HSK_START_SECONDS="0.3", HC_TERMINAL_ID=None)
        self.inbox = os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "inbox.json")

    def tick(self):
        code, out, err = self.e.hsk("tick", self.tasks)
        self.assertEqual(code, 0, err)
        self.assertNotIn("HcError", err)
        return out

    def hc(self, **kv):
        with open(self.hc_state) as f:
            s = json.load(f)
        s.update(kv)
        write(self.hc_state, json.dumps(s))

    def live_worker(self, report_status):
        """T1's worker f1, its turn ended, with a report marker of `report_status`."""
        import time
        self.hc(terminals={"f1": {"name": "t1-t1", "argv": [], "cwd": None, "parent": None, "notify": False,
                                  "state": "live", "status": "done", "kind": None, "msg": None, "turn": 1}})
        write(os.path.join(self.handoffs, ".T1.wait.json"),
              json.dumps({"kind": "report", "turn": 0, "since_ts": time.time() - 5}))
        write(os.path.join(self.handoffs, "T1.md"),
              "# T1 handoff\n**Status:** %s\n**PR:** none\n**What changed:** x\n" % report_status)
        write(os.path.join(self.handoffs, ".T1.report"), json.dumps({"status": report_status, "ts": time.time()}))

    def tasks_py(self, *args):
        import subprocess
        scripts = os.path.join(os.path.dirname(HERE), "skills", "run", "scripts")
        env = {k: v for k, v in self.e.env.items() if v is not None}
        p = subprocess.run([sys.executable, os.path.join(scripts, "tasks.py")] + list(args), capture_output=True,
                           text=True, env=env)
        return p.returncode, p.stdout



class DispatchEvent(TickCase):
    """`dispatch` logs the needs edges it judged met, before it starts or messages a worker."""

    FIRST = ("repo . · tier haiku · effort low · gate cmd:true · verify cmd:true · status done"
             " · merged 2026-12-11T10:00:00Z")
    SECOND = "needs T1@verified · repo . · tier haiku · effort low · gate cmd:true · status pending"

    def dispatching(self):
        return [{k: v for k, v in e.items() if k != "time"} for e in self.events()
                if e.get("event") == "dispatching"]

    def record(self, met):
        return {"event": "dispatching", "task": "T2", "by": "dispatch",
                "needs": [{"id": "T1", "edge": "verified", "met": met}]}

    def test_the_line_is_written_before_the_branch_and_the_worker(self):
        import subprocess
        repo = os.path.dirname(self.plans)
        tracked = os.path.join(repo, "tracked.txt")
        write(tracked, "a\n")
        git = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com",
               "-c", "commit.gpgsign=false"]
        for args in (["init", "-q", "-b", "p/T2"], ["add", "tracked.txt"], ["commit", "-qm", "a"]):
            subprocess.run(git + args, check=True)
        self.tasksfile([self.FIRST, self.SECOND])
        code, out, err = self.e.hsk("dispatch", self.tasks, "T2")
        self.assertEqual((code, out["event"]), (0, "blocked"), err)
        self.assertEqual(self.dispatching(), [self.record(False)])
        self.assertEqual(self.hc_runs(), [])
        with open(self.hc_state) as f:
            self.assertFalse(json.load(f).get("sent"))

    def test_a_tick_logs_the_met_edge_before_its_step_line(self):
        self.tasksfile([self.FIRST + " · verified 2026-12-11T10:00:00Z", self.SECOND])
        self.hc(rules=[{"on": "run", "status": "working"}])
        out = self.tick()
        self.assertEqual((out["step"], out["task"]), ("dispatch", "T2"))
        self.assertEqual(self.dispatching(), [self.record(True)])
        kinds = [e.get("event") if e.get("event") == "dispatching" else e.get("step") for e in self.events()]
        self.assertLess(kinds.index("dispatching"), kinds.index("dispatch"))


class Trial(TickCase):
    """hsk tick tells the person why the pre-merge trial lowered the merge."""

    def ready_task(self, merge, **card):
        check_card(self, **card)
        self.tasksfile([waiting(1, "done") + " · merge %s · verify check:c" % merge])
        self.pr_records({1: dict(contexts=self.green(), reviewDecision="APPROVED", headRefName="p/T1",
                                 headRefOid=SHA)})

    def test_a_refused_trial_says_why_when_it_asks(self):
        self.ready_task("auto", status="draft")
        out = self.tick()
        self.assertEqual((out["step"], out.get("inbox")), ("ask", "merge"), out)
        self.assertIn("T1's merge is ask: card c is draft, not approved; ", out["say"])
        self.assertIn("hsk merge %s T1 --yes" % self.tasks, out["say"])

    def test_the_notice_says_why_too(self):
        self.ready_task("auto", advice="never", exit_code=1)
        out = self.tick()
        self.assertEqual(out["step"], "notice", out)
        self.assertIn("T1's merge is never: check card c says never", out["say"])


class ReviewGateNotices(TickCase):
    """hsk tick tells the person a watcher notice's say line, without stopping the run or using the inbox."""

    def test_awaiting_approval_is_a_notice(self):
        self.tasksfile([waiting(1, "done")])
        self.pr_records({1: dict(contexts=self.green(), reviewDecision="REVIEW_REQUIRED", headRefName="p/T1",
                                 headRefOid=SHA)})
        out = self.tick()
        self.assertEqual((out["step"], out["event"], out["task"]), ("notice", "awaiting_approval", "T1"), out)
        self.assertIn("waits for approval on `aaaaaaa`", out["say"])
        self.assertNotIn("inbox", out)
        self.assertFalse(os.path.exists(self.inbox))

    def test_bot_assessed_is_a_notice(self):
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"),
              '[approval]\nbots = ["review-bot"]\nassessment_pattern = "Risk:\\\\s*(?P<level>\\\\w+)"\n')
        self.tasksfile([waiting(1)])
        self.pr_records({1: dict(contexts=self.green(), headRefName="p/T1", headRefOid=SHA, reviews=[
            fake_gh.review("review-bot", "COMMENTED", bot=True, commit=SHA, body="Risk: low")])})
        out = self.tick()
        self.assertEqual((out["step"], out["event"]), ("notice", "bot_assessed"), out)
        self.assertEqual(out["say"], "review-bot rated risk low on `aaaaaaa` (PR #1). Approval is still needed "
                                     "before ready.")
        self.assertFalse(os.path.exists(self.inbox))


class VerifyBlocks(TickCase):
    """A verify that fails or cannot be evaluated blocks the task, and the event says which."""

    def verify(self, command):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · verify cmd:%s · status done · pr %s"
                        " · merged 2026-12-11T10:00:00Z" % (command, URL % 1)])
        out = self.tick()
        self.assertEqual((out["step"], out["event"], out["task"]), ("verify", "blocked", "T1"))
        self.assertEqual(self.task(1).get("status"), "blocked")
        self.assertIsNone(self.task(1).get("verified"))
        return out["say"], [e["why"] for e in self.events() if e.get("event") == "blocked"]

    def test_exit_75_is_unknown(self):
        say, whys = self.verify("exit 75")
        self.assertEqual(whys, ["verify unknown"])
        self.assertRegex(say, r"^T1's verify could not evaluate \(unknown\) after the merge; log: .*T1-verify\.log$")

    def test_exit_1_is_a_failure(self):
        say, whys = self.verify("exit 1")
        self.assertEqual(whys, ["verify failed"])
        self.assertRegex(say, r"^T1's verify failed after the merge; log: .*T1-verify\.log$")


class VerifyRefused(TickCase):
    """Only exit 0 of a post-merge verify passes: a refused card and any other code block the task."""

    def merged_task(self, verify):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · verify %s · status done · pr %s"
                        " · merged 2026-12-11T10:00:00Z" % (verify, URL % 1)])

    def assert_blocked(self, why):
        self.assertEqual(self.task(1).get("status"), "blocked")
        self.assertIsNone(self.task(1).get("verified"))
        self.assertNotIn("verified", [e.get("event") for e in self.events()])
        self.assertEqual([e["why"] for e in self.events() if e.get("event") == "blocked"], [why])

    def test_a_refused_card_blocks_with_its_why(self):
        kb = check_card(self, status="draft")
        self.merged_task("check:c")
        out = self.tick()
        self.assertEqual((out["step"], out["event"], out["task"]), ("verify", "blocked", "T1"))
        self.assertEqual(out["say"], "T1's verify refused after the merge: "
                                     "verify refused: card c is draft, not approved")
        self.assertEqual(read_lines(os.path.join(kb, "checks", "ran")), [])
        # `record` logs the blocked step; its why is what the run log keeps.
        self.assert_blocked("verify refused")

    def test_any_other_exit_code_blocks(self):
        import driver
        import tasks
        self.merged_task("cmd:true")
        env = {k: v for k, v in self.e.env.items() if v is not None}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(tasks, "cmd_verify", return_value=1):
            step, ev = driver.Tick(self.tasks, None).on_next()
        self.assertEqual((step, ev), ("verify", {
            "event": "blocked", "task": "T1", "why": "verify failed",
            "say": "T1's verify failed after the merge (exit 1)"}))
        self.assertEqual(self.task(1).get("status"), "blocked")
        self.assertIsNone(self.task(1).get("verified"))
        self.assertNotIn("verified", [e.get("event") for e in self.events()])


class Tick(TickCase):
    def test_a_ready_task_starts_with_no_parent_and_owner_tick(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.hc(rules=[{"on": "run", "status": "working"}])
        out = self.tick()
        self.assertEqual((out["state"], out["step"], out["task"]), ("stepped", "dispatch", "T1"))
        argv = self.hc_runs()[0]["argv"]
        self.assertIn("--no-parent", argv)
        self.assertNotIn("--parent", argv)
        self.assertEqual(argv[argv.index("--label") + 1], "hsk.run=p")
        self.assertIn("Coordinator: tick.", argv[-1])
        self.assertTrue(any(a.startswith("HSK=") for a in argv))
        with open(self.hc_state) as f:
            term = json.load(f)["terminals"]["f1"]
        self.assertEqual((term["parent"], term["labels"]), (None, {"hsk.run": "p"}))
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("owner"), t.get("term")), ("running", "tick", "f1"))
        self.assertEqual([(e["by"], e["step"], e["task"]) for e in self.events() if e.get("by") == "tick"],
                         [("tick", "dispatch", "T1")])

    def test_a_held_lock_is_busy(self):
        import fcntl
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        with open(os.path.join(self.plans, ".p.tick.lock"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.tick(), {"state": "busy"})
        self.assertEqual(self.hc_runs(), [])

    def test_a_paused_run_does_nothing(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        write(os.path.join(self.plans, ".p.pause"), "")
        self.assertEqual(self.tick(), {"state": "paused"})
        self.assertEqual(self.hc_runs(), [])

    def test_a_blocked_worker_writes_the_inbox(self):
        self.tasksfile([RUNNING])
        self.live_worker("blocked")
        out = self.tick()
        self.assertEqual((out["state"], out["step"], out["task"]), ("stepped", "blocked", "T1"))
        self.assertEqual(self.task(1).get("status"), "blocked")
        with open(self.inbox) as f:
            inbox = json.load(f)
        self.assertEqual((inbox["event"], inbox["task"], inbox["kind"]), ("blocked", "T1", "blocked"))
        self.assertTrue(inbox["say"] and inbox["time"])
        self.assertIn(("tick", "blocked", "T1"), [(e["by"], e.get("step"), e["task"]) for e in self.events()])
        code, out = self.tasks_py("next", self.tasks)
        self.assertEqual(json.loads(out)["inbox"], inbox)
        code, out = self.tasks_py("board", self.tasks)
        self.assertIn(inbox["say"], out.splitlines()[0])
        # Nothing new to do: the run waits on the person.
        self.assertEqual(self.tick()["state"], "idle")

    def test_no_inbox_is_null(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        code, out = self.tasks_py("next", self.tasks)
        self.assertIsNone(json.loads(out)["inbox"])

    def test_a_worker_step_and_an_ask_ready_both_happen_over_two_ticks(self):
        self.tasksfile([RUNNING, waiting(2, "done") + " · merge ask"])
        self.pr_records({2: dict(contexts=self.green(), reviewDecision="APPROVED")})
        self.live_worker("done")
        out = self.tick()
        self.assertEqual((out["step"], out["task"]), ("settle", "T1"))
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertFalse(os.path.exists(self.inbox))
        self.assertEqual([q["event"]["event"] for q in self.sidecar(2)["pending_events"]], ["ready"])
        out = self.tick()
        self.assertEqual((out["step"], out["task"]), ("ask", "T2"))
        with open(self.inbox) as f:
            inbox = json.load(f)
        self.assertEqual((inbox["event"], inbox["task"], inbox["kind"]), ("ready", "T2", "merge"))
        self.assertEqual(self.sidecar(2)["pending_events"], [])
        self.assertEqual(self.tick(), {"state": "idle"})

    def test_answer_clears_the_inbox(self):
        self.tasksfile([RUNNING])
        self.live_worker("blocked")
        self.tick()
        self.assertTrue(os.path.exists(self.inbox))
        code, out, err = self.e.hsk("answer", self.tasks, "T1", stdin="use the other API")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(self.inbox))

    def test_the_pr_rule_turn_starts_on_one_tick_and_is_collected_on_a_later_one(self):
        import time
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.md"), "The description of {pr} says why.\n")
        self.tasksfile([waiting(1)])
        self.pr_records({1: dict(contexts=self.green(), headRefName="p/T1")})
        self.set_sidecar(1, stage="checks", head_sha=SHA)
        self.hc(rules=[{"on": "run", "match": "Evaluate this rule once", "status": "working"}])
        out = self.tick()
        self.assertEqual((out["step"], out["task"], out["event"]), ("pr_rule_start", "T1", "started"))
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["term"], w["pr_rule_head"]), ("pr_rule_running", "f1", SHA))
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("owner")), ("running", "tick"))
        # Still working: nothing to collect, and the tick does not wait.
        self.assertEqual(self.tick(), {"state": "idle"})
        write(os.path.join(self.handoffs, "T1-gate.md"), "gate: pass says why\n")
        write(os.path.join(self.handoffs, ".T1-gate.md.ok"), json.dumps({"gate": "pass", "ts": time.time()}))
        with open(self.hc_state) as f:
            s = json.load(f)
        s["terminals"]["f1"].update(status="done", turn=1)
        write(self.hc_state, json.dumps(s))
        out = self.tick()
        self.assertEqual((out["step"], out["event"]), ("pr_rule_collect", "checks_passed"))
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertNotIn("term", self.sidecar(1))

    def test_a_complete_run(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status done"])
        self.assertEqual(self.tick(), {"state": "complete"})

    def test_tick_drives_feedback_to_fix_and_records_bot_timeout_in_inbox(self):
        import datetime
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"),
              '[approval]\nbots = ["review-bot"]\nfeedback = "all"\n[timing]\nbot_review = "10m"\n')
        self.tasksfile([waiting(1)])
        write(self.gh_state, json.dumps({
            "prs": {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1", headRefOid=SHA,
                                        reviews=[fake_gh.review("review-bot", "COMMENTED", bot=True, commit=SHA)])},
            "threads": {URL % 1: [fake_gh.thread("review-bot", "fix edge case", path="m.py", line=5, bot=True)]},
        }))
        self.hc(rules=[{"on": "run", "match": "Fix round", "status": "working"}])
        out = self.tick()
        self.assertEqual((out["step"], out["task"], out["event"]), ("fix", "T1", "started"))
        self.assertIn("m.py:5", self.hc_runs()[0]["argv"][-1])
        # A bot_timeout writes the run's inbox and blocks the task.
        self.tasksfile([waiting(1)])
        write(self.gh_state, json.dumps({
            "prs": {URL % 1: fake_gh.pr(URL % 1, contexts=self.green(), headRefName="p/T1", headRefOid=SHA)},
        }))
        old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=12)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        self.set_sidecar(1, stage="bot_review", head_sha=SHA, bot_seen_sha=SHA, bot_seen_at=old, handled_shas=[],
                         pending_events=[])
        out = self.tick()
        self.assertEqual((out["step"], out["event"], out["inbox"]), ("bot_timeout", "bot_timeout", "bot_timeout"))
        self.assertEqual(self.task(1).get("status"), "blocked")
        with open(self.inbox) as f:
            self.assertEqual(json.load(f)["event"], "bot_timeout")


PENDING = "repo . · tier haiku · effort low · gate cmd:true · status pending"


class DriveCase(TickCase):
    """Runs hsk drive in a subprocess."""

    def start(self, *extra, env=None, **popen):
        """hsk drive as the coordinator's background command runs: no terminal, no stdin, its own session."""
        e = {k: v for k, v in dict(self.e.env, **(env or {})).items() if v is not None}
        p = subprocess.Popen([sys.executable, HSK, "drive", self.tasks] + list(extra or ("--interval", "0.05")),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env=e, start_new_session=True, **popen)
        self.addCleanup(self.reap, p)
        return p

    def reap(self, p):
        if p.poll() is None:
            p.kill()
        p.communicate()

    def finish(self, p):
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        lines = out.splitlines()
        self.assertEqual(len(lines), 1, out)
        return json.loads(lines[0])

    def drive(self, *extra, **kw):
        return self.finish(self.start(*extra, **kw))

    def until(self, what):
        end = time.monotonic() + 30
        while not what():
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.02)


class Drive(DriveCase):
    """hsk drive: the tick step in a loop, until the person is needed, the run is finished or paused."""

    def reports(self, n, status):
        """A fake hc rule: task n's worker takes its brief and reports `status`."""
        return {"on": "run", "match": r"Task: T%d\." % n, "status": "working", "then": [
            {"delay": 0.2, "status": "done", "turn_add": 1, "write": [
                [os.path.join(self.handoffs, "T%d.md" % n), "# T%d handoff\n**Status:** %s\n" % (n, status)],
                [os.path.join(self.handoffs, ".T%d.report" % n), {"status": status}]]}]}

    def test_a_run_goes_from_pending_to_finished(self):
        self.tasksfile([PENDING, "needs T1 · " + PENDING])
        self.hc(rules=[self.reports(1, "done"), self.reports(2, "done")])
        self.assertEqual(self.drive(), {"event": "finished"})
        self.assertEqual([self.task(n).get("status") for n in (1, 2)], ["done", "done"])
        self.assertFalse(os.path.exists(self.inbox))
        self.assertEqual([e["step"] for e in self.events() if e.get("by") == "tick"],
                         ["dispatch", "settle", "dispatch", "settle"])

    def test_a_reordered_run_runs_in_the_new_order(self):
        self.tasksfile([PENDING + " · merge ask"] * 3)
        code, out = self.tasks_py("reorder", self.tasks, "T3", "--before", "T1", "--yes", "--request", "T3 first")
        self.assertEqual(code, 0, out)
        self.hc(rules=[self.reports(n, "done") for n in (1, 2, 3)])
        self.assertEqual(self.drive(), {"event": "finished"})
        self.assertEqual([e["task"] for e in self.events() if e.get("step") == "dispatch"], ["T3", "T1", "T2"])

    def test_a_blocked_worker_ends_it_with_the_inbox_words(self):
        self.tasksfile([PENDING])
        self.hc(rules=[self.reports(1, "blocked")])
        out = self.drive()
        with open(self.inbox) as f:
            inbox = json.load(f)
        self.assertEqual(out, {k: inbox[k] for k in ("event", "task", "kind", "say")})
        self.assertEqual((out["event"], out["task"]), ("blocked", "T1"))
        self.assertTrue(out["say"].startswith("T1 is blocked: # T1 handoff"), out["say"])

    def test_a_merge_that_needs_a_yes_ends_it(self):
        self.tasksfile([waiting(1, "done") + " · merge ask"])
        self.pr_records({1: dict(contexts=self.green(), reviewDecision="APPROVED")})
        out = self.drive()
        self.assertEqual((out["event"], out["task"], out["kind"]), ("ready", "T1", "merge"))
        self.assertIn("hsk merge %s T1 --yes" % self.tasks, out["say"])

    def test_a_notice_ends_it_once(self):
        self.tasksfile([waiting(1, "done")])
        self.pr_records({1: dict(contexts=self.green(), reviewDecision="REVIEW_REQUIRED", headRefName="p/T1")})
        out = self.drive()
        self.assertEqual((out["event"], out["task"], out["kind"]), ("awaiting_approval", "T1", "notice"))
        self.assertIn("waits for approval", out["say"])
        self.assertFalse(os.path.exists(self.inbox))  # nothing to answer
        # Started again it goes on: the merge finishes the run.
        self.pr_records({1: dict(state="MERGED", mergedAt="2026-12-11T10:00:00Z", mergeCommit={"oid": NEW_SHA})})
        self.assertEqual(self.drive(), {"event": "finished"})

    def test_a_pr_the_person_merges_ends_it_when_ready(self):
        self.tasksfile([waiting(1, "done") + " · merge never"])
        self.pr_records({1: dict(contexts=self.green(), reviewDecision="APPROVED")})
        self.assertEqual(self.drive(), {"event": "ready", "task": "T1", "kind": "notice",
                                        "say": "%s is ready for the person to merge" % (URL % 1)})

    def test_a_manual_gate_ends_it_and_the_result_goes_on(self):
        self.tasksfile([PENDING.replace("cmd:true", "manual")])
        self.hc(rules=[self.reports(1, "done")])
        out = self.drive()
        self.assertEqual((out["event"], out["task"], out["kind"]), ("manual", "T1", "manual"))
        self.assertIn("did it pass?", out["say"])
        code, _, err = self.e.hsk("settle", self.tasks, "T1", "--gate-result", "pass")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(self.inbox))
        self.assertEqual(self.drive(), {"event": "finished"})

    def test_a_handoff_with_no_pr_ends_it(self):
        self.tasksfile([PENDING.replace("cmd:true", "pr")])
        self.hc(rules=[self.reports(1, "done")])
        out = self.drive()
        self.assertEqual((out["event"], out["task"]), ("no_pr", "T1"))
        self.assertIn("names no PR", out["say"])

    def test_an_escalation_is_told(self):
        import driver
        import hsk
        self.tasksfile([RUNNING])
        self.hc(rules=[{"on": "run", "status": "working"}])
        env = {k: v for k, v in self.e.env.items() if v is not None}
        with mock.patch.dict(os.environ, env, clear=True):
            ev = hsk.escalate(self.tasks, "T1", hsk.kitconfig.Config(), "capability", None)
            line = driver.Tick(self.tasks, None).record("settle", "T1", ev, None)
        self.assertEqual((line["event"], line["notice"]), ("escalated", "escalated"), ev)
        self.assertIn("T1 moved up from haiku to sonnet", line["say"])

    def test_a_run_that_stopped_being_watched_says_so(self):
        self.tasksfile([RUNNING])
        self.live_worker("done")
        self.assertEqual(self.tick()["step"], "settle")
        self.tasksfile([PENDING])
        path = os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "drive.json")
        import driver
        import tasks
        env = {k: v for k, v in self.e.env.items() if v is not None}
        with mock.patch.dict(os.environ, env, clear=True):
            fp = driver.fingerprint(tasks.TasksFile(self.tasks))
        write(path, json.dumps({"fingerprint": fp, "last_change_ts": 1, "idle": True}))
        out = self.drive()
        self.assertEqual((out["event"], out["kind"]), ("idle", "idle"))
        self.assertIn("hsk resume", out["say"])
        self.assertEqual(self.hc_runs(), [])

    def test_a_paused_run_returns_at_once(self):
        self.tasksfile([PENDING])
        write(os.path.join(self.plans, ".p.pause"), "")
        self.assertEqual(self.drive("--interval", "600"), {"event": "paused"})
        self.assertEqual(self.hc_runs(), [])

    def test_a_pause_ends_a_long_sleep(self):
        self.tasksfile([PENDING])
        self.hc(rules=[{"on": "run", "status": "working"}])
        p = self.start("--interval", "600")
        self.until(lambda: self.task(1).get("status") == "running")
        self.assertEqual(self.e.hsk("pause", self.tasks)[0], 0)
        self.assertEqual(self.finish(p), {"event": "paused"})

    def test_it_holds_the_tick_lock_and_waits_for_it(self):
        import fcntl
        self.tasksfile([PENDING])
        self.hc(rules=[{"on": "run", "status": "working"}])
        with open(os.path.join(self.plans, ".p.tick.lock"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            p = self.start()
            time.sleep(0.6)
            self.assertIsNone(p.poll())
            self.assertEqual(self.hc_runs(), [])
        self.until(lambda: self.task(1).get("status") == "running")
        self.assertEqual(self.tick(), {"state": "busy"})
        self.assertEqual(self.e.hsk("pause", self.tasks)[0], 0)
        self.assertEqual(self.finish(p), {"event": "paused"})
        self.assertEqual(self.tick(), {"state": "paused"})

    def test_a_pause_ends_the_wait_for_the_lock(self):
        import fcntl
        self.tasksfile([PENDING])
        with open(os.path.join(self.plans, ".p.tick.lock"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            write(os.path.join(self.plans, ".p.pause"), "")
            self.assertEqual(self.drive("--interval", "600"), {"event": "paused"})

    def test_the_interval_must_be_positive(self):
        self.tasksfile([PENDING])
        code, _, err = self.e.hsk("drive", self.tasks, "--interval", "0")
        self.assertEqual(code, 1)
        self.assertIn("--interval", err)

    # The environment of a background process.

    def test_a_background_command_of_the_coordinator_starts_its_children(self):
        self.tasksfile([PENDING])
        self.hc(rules=[self.reports(1, "blocked")])
        self.drive(env={"HC_TERMINAL_ID": "t0"})
        argv = self.hc_runs()[0]["argv"]
        self.assertEqual(argv[argv.index("--parent") + 1], "t0")

    def bare_env(self):
        """What a systemd timer gives: no HC_ variable, no hc or claude on PATH, no config folders. python3 is
        for the fake hc's own first line."""
        bare = os.path.join(self.e.root, "bare")
        os.makedirs(bare)
        os.symlink(sys.executable, os.path.join(bare, "python3"))
        return {"PATH": bare + ":/usr/bin:/bin", "HC_TERMINAL_ID": None, "CLAUDE_CONFIG_DIR": None,
                "HSK_CONFIG": None, "XDG_CONFIG_HOME": None, "HSK_WORKTREES": None}

    def test_a_process_outside_herdr_takes_the_coordinators_environment(self):
        self.tasksfile([PENDING])
        write(os.path.join(self.plans, ".p.pause"), "")
        # Any drive or tick inside Herdr records it (runs/p/env.json), a paused one too.
        self.assertEqual(self.drive(env={"HC_TERMINAL_ID": "t0"}), {"event": "paused"})
        os.unlink(os.path.join(self.plans, ".p.pause"))
        self.hc(rules=[self.reports(1, "blocked")])
        self.assertEqual(self.drive(env=self.bare_env())["event"], "blocked")
        # Its workers get the PATH and the Claude folder too.
        argv = self.hc_runs()[0]["argv"]
        self.assertIn("--no-parent", argv)
        self.assertIn("CLAUDE_CONFIG_DIR=" + self.e.claude, argv)
        self.assertIn(self.e.bin, next(a for a in argv if a.startswith("PATH=")).partition("=")[2].split(":"))

    def test_without_the_state_folder_it_fails_before_any_step(self):
        # env.json lives under XDG_STATE_HOME, so a timer must set that itself when the person does.
        self.tasksfile([PENDING])
        write(os.path.join(self.plans, ".p.pause"), "")
        self.drive(env={"HC_TERMINAL_ID": "t0"})
        os.unlink(os.path.join(self.plans, ".p.pause"))
        code, out, err = self.e.hsk("drive", self.tasks, env=dict(self.bare_env(), XDG_STATE_HOME=None))
        self.assertEqual((code, out), (1, None))
        self.assertIn("hc is not on PATH", err)
        self.assertEqual(self.task(1).get("status"), "pending")

    def test_an_hc_that_does_not_answer_fails_before_any_step(self):
        self.tasksfile([RUNNING])
        hc = os.path.join(self.e.bin, "hc")
        os.unlink(hc)
        write(hc, "#!/bin/sh\necho 'no server' >&2\nexit 1\n", 0o755)
        code, out, err = self.e.hsk("drive", self.tasks)
        self.assertEqual((code, out), (1, None))
        self.assertIn("no server", err)
        # The running worker is not taken for one that exited.
        self.assertEqual(self.task(1).get("status"), "running")
        self.assertEqual(self.events(), [])


class Once(TickCase):
    """Each occurrence of an event is told once; an answer or a change makes the next one new."""

    def dialog(self, **term):
        self.hc(terminals={"f1": dict({"name": "t1-t1", "argv": [], "cwd": None, "parent": None, "notify": False,
                                       "state": "live", "status": "blocked", "kind": "permission", "msg": "Run ls?",
                                       "turn": 0}, **term)})

    def test_a_dialog_is_told_once_until_it_is_answered(self):
        self.tasksfile([RUNNING])
        self.dialog()
        out = self.tick()
        self.assertEqual((out["event"], out["inbox"]), ("dialog", "permission"))
        self.assertIn("Run ls?", out["say"])
        self.assertEqual(self.tick(), {"state": "idle"})
        # Another task's question in the one inbox slot does not bring it back.
        write(self.inbox, json.dumps({"event": "ready", "task": "T2", "kind": "merge", "say": "x", "time": "x"}))
        self.assertEqual(self.tick(), {"state": "idle"})
        self.assertEqual(self.e.hsk("resume", self.tasks)[0], 0)
        self.assertEqual(self.tick()["event"], "dialog")

    def test_the_same_dialog_later_is_a_new_one(self):
        self.tasksfile([RUNNING])
        self.dialog()
        self.assertEqual(self.tick()["event"], "dialog")
        self.dialog(status="working")
        self.assertEqual(self.tick(), {"state": "idle"})
        self.assertFalse(os.path.exists(self.inbox))
        self.dialog()
        self.assertEqual(self.tick()["inbox"], "permission")

    def test_an_error_that_stays_is_told_once(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        os.unlink(os.path.join(self.e.bin, "hc"))
        write(os.path.join(self.e.bin, "hc"), "#!/bin/sh\necho no >&2\nexit 1\n", 0o755)
        out = self.tick()
        self.assertEqual((out["event"], out["inbox"]), ("error", "error"))
        logged = len(self.events())
        out = self.tick()
        self.assertEqual((out["event"], out["repeated"]), ("error", True))
        self.assertNotIn("inbox", out)
        self.assertEqual([e.get("step") for e in self.events()[logged:] if e.get("step")], [])

    def test_a_new_head_asks_to_merge_again(self):
        self.tasksfile([waiting(1, "done") + " · merge ask"])
        self.pr_records({1: dict(contexts=self.green(), reviewDecision="APPROVED")})
        self.assertEqual(self.tick()["inbox"], "merge")
        self.set_sidecar(1, expect_new_head=True)
        self.pr_records({1: dict(contexts=self.green(), reviewDecision="APPROVED", headRefOid=NEW_SHA)})
        self.assertEqual(self.tick()["inbox"], "merge")


class NoReport(TickCase):
    """A worker that never reports is nudged once and then goes down the ladder, as under hsk wait."""

    def worker(self, ago=5, turn=1, line=RUNNING, **sidecar):
        self.tasksfile([line])
        self.live_worker("done")
        os.unlink(os.path.join(self.handoffs, ".T1.report"))
        write(os.path.join(self.handoffs, ".T1.wait.json"),
              json.dumps({"kind": "report", "turn": 0, "since_ts": time.time() - ago}))
        self.turn(turn)

    def turn(self, n, status="done"):
        with open(self.hc_state) as f:
            s = json.load(f)
        s["terminals"]["f1"].update(turn=n, status=status)
        write(self.hc_state, json.dumps(s))

    def sent(self):
        with open(self.hc_state) as f:
            return [r["argv"] for r in json.load(f).get("log", []) if r["argv"][:1] == ["send"]]

    def triaged(self):
        """The class the ladder's triage gives: brief blocks the task."""
        self.hc(rules=[{"on": "run", "name": "triage", "status": "done", "turn_add": 1, "write": [
            [os.path.join(self.handoffs, "T1-triage.md"), "class: brief\nthe brief is wrong\n"],
            [os.path.join(self.handoffs, ".T1-triage.md.ok"), {}]]}])

    def test_a_silent_worker_is_nudged_once_then_triaged(self):
        self.worker()
        self.triaged()
        self.assertEqual(self.tick(), {"state": "idle"})
        self.assertEqual(len(self.sent()), 1)
        self.assertIn("No report received", self.sent()[0][-1])
        self.assertEqual(self.tick(), {"state": "idle"})  # the nudge's own turn has not ended
        self.turn(2)
        out = self.tick()
        self.assertEqual((out["step"], out["event"]), ("triage", "blocked"), out)
        self.assertIn("the brief is wrong", out["say"])
        self.assertEqual(len(self.sent()), 1)

    def test_a_worker_past_its_time_is_triaged(self):
        self.worker(ago=61 * 60, turn=0)
        self.triaged()
        self.turn(0, "working")
        self.assertEqual(self.tick()["step"], "triage")
        self.assertEqual([l["result"] for l in self.ledger() if l.get("role") == "worker"], ["timeout"])

    def test_a_silent_fix_round_blocks_without_triage(self):
        self.worker(line=RUNNING.replace("cmd:true", "pr") + " · pr " + URL % 1)
        self.set_sidecar(1, stage="fixing", fix_rounds=1)
        self.tick()
        self.turn(2)
        out = self.tick()
        self.assertEqual((out["step"], out["event"]), ("fix_failed", "blocked"))
        self.assertIn("ended (silent)", out["say"])
        self.assertEqual(self.hc_runs(), [])


class EventNames(unittest.TestCase):
    """Every event name the scripts can produce is classified in driver.py, or listed here as one that no tick
    step returns. A new name fails this test until someone decides who hears of it."""

    ROUTED = {"checks_failed", "feedback_found", "pr_rule_ready"}  # hsk watch's, acted on by on_pr_event
    NOT_FROM_A_STEP = {
        "gate_pass", "gate_fail", "exited", "silent", "timeout",  # hcio.wait_report's, read by its callers
        "triage", "failed", "stale", "dry_run", "dispatching", "review", "skipped",  # other commands and records
        "person_request",  # a stage_event
        "none", "pending", "already_watching", "on_ready",  # hsk watch and hsk on-ready by hand
        "paused", "finished",  # drive's own
    }
    RECORDERS = ("log", "log_event", "log_task", "log_attempt", "save_wait")

    def names(self):
        """Constants given as an `event` in a dict display, a keyword or an item assignment, outside calls
        that only write events.jsonl."""
        import ast
        found = {}

        def constants(node):
            if isinstance(node, ast.IfExp):
                return constants(node.body) + constants(node.orelse)
            return [node.value] if isinstance(node, ast.Constant) and isinstance(node.value, str) else []

        def visit(node, where):
            if isinstance(node, ast.Call):
                f = node.func
                if (f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)) in self.RECORDERS:
                    return
                for k in node.keywords:
                    if k.arg in ("event", "event_"):
                        found.update((n, where) for n in constants(k.value))
            elif isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if isinstance(k, ast.Constant) and k.value == "event":
                        found.update((n, where) for n in constants(v))
            elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
                k = node.targets[0].slice
                k = getattr(k, "value", k)  # Python 3.8's Index, or the constant's own value
                if k == "event" or getattr(k, "value", None) == "event":
                    found.update((n, where) for n in constants(node.value))
            elif isinstance(node, ast.FunctionDef) and node.name == "for_person":
                return
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "for_person":
                found.update((n, where) for n in constants(node.args[2]))
            for child in ast.iter_child_nodes(node):
                visit(child, where)
        for name in ("driver", "hsk", "watch", "hcio"):
            with open(os.path.join(os.path.dirname(HSK), name + ".py"), encoding="utf-8") as f:
                visit(ast.parse(f.read()), name)
        return found

    def test_every_event_name_is_classified_once(self):
        import driver
        groups = [driver.PERSON_EVENTS, driver.NOTICES, driver.RECORD_ONLY, tuple(self.NOT_FROM_A_STEP),
                  tuple(self.ROUTED)]
        flat = [n for g in groups for n in g]
        self.assertEqual(sorted(flat), sorted(set(flat)), "a name is in two groups")
        found = self.names()
        self.assertEqual({n: w for n, w in found.items() if n not in flat}, {}, "unclassified event names")
        self.assertEqual([n for n in flat if n not in found], [], "names nothing produces")
        for n in ("manual", "no_pr", "escalated", "awaiting_approval"):
            self.assertIn(n, found)

    def test_a_name_no_one_classified_reaches_the_person(self):
        case = TickCase("setUp")
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.tasksfile([RUNNING])
        import driver
        with mock.patch.dict(os.environ, {k: v for k, v in case.e.env.items() if v is not None}, clear=True):
            line = driver.Tick(case.tasks, None).record("new", "T1", {"event": "brand_new"}, None)
        self.assertEqual(line["inbox"], "brand_new")


class Conflict(DriveCase):
    """A PR that conflicts with its base branch gets a fix round; only a failed round stops the run."""

    def record(self, **over):
        return fake_gh.pr(URL % 1, **dict(dict(contexts=self.green(), headRefName="p/T1", headRefOid=SHA,
                                               mergeStateStatus="DIRTY"), **over))

    def conflicted(self, line=None, **over):
        self.tasksfile([line or waiting(1)])
        write(self.gh_state, json.dumps({"prs": {URL % 1: self.record(**over)}}))

    def fixer(self, push=True, exits=False, **after):
        """The fix round's worker: it pushes a resolved head and reports done, reports with no push, or exits."""
        writes = [[os.path.join(self.handoffs, "T1.md"), "# T1 handoff\n**Status:** done\n"],
                  [os.path.join(self.handoffs, ".T1.report"), {"status": "done"}]]
        if push:
            rec = self.record(**dict(dict(headRefOid=NEW_SHA, mergeStateStatus="CLEAN",
                                          reviewDecision="APPROVED"), **after))
            writes.insert(0, [self.gh_state, json.dumps({"prs": {URL % 1: rec}})])
        then = {"delay": 0.2, "state": "finished"} if exits else {"delay": 0.2, "status": "done", "turn_add": 1,
                                                                  "write": writes}
        self.hc(rules=[{"on": "run", "match": "Fix round", "status": "working", "then": [then]}])

    def toml(self, text):
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"), text)

    def steps(self):
        return [(e["step"], e.get("event")) for e in self.events() if e.get("by") == "tick"]

    def test_a_resolved_conflict_does_not_stop_the_run(self):
        self.conflicted(waiting(1) + " · merge ask")
        self.fixer()
        out = self.drive()
        # The next thing the person hears of is the merge.
        self.assertEqual((out["event"], out["kind"]), ("ready", "merge"), out)
        self.assertEqual(self.steps(), [("fix", "started"), ("settle", "waiting"),
                                        ("checks_passed", "checks_passed"), ("ask", "ready")])
        msg = self.hc_runs()[0]["argv"][-1]
        for words in ("Fix round 1 of 2", "it conflicts with its base branch main", "merge origin/main into p/T1",
                      "never a rebase", "Run the project's checks", "push to p/T1 only", "never force-push"):
            self.assertIn(words, msg)
        with open(os.path.join(self.handoffs, "T1-gate.tail.log")) as f:
            self.assertIn("conflicts with main", f.read())
        self.assertEqual((self.sidecar(1)["fix_rounds"], self.sidecar(1)["head_sha"]), (1, NEW_SHA))

    def test_a_conflict_after_the_task_was_done_is_fixed_too(self):
        self.conflicted(waiting(1, "done") + " · attempts haiku:low")
        self.fixer()
        self.assertEqual(self.tick()["step"], "fix")
        self.assertEqual(self.task(1).get("attempts"), "haiku:low>haiku:low")
        # The attempt that made the PR did not fail.
        self.assertEqual([l["result"] for l in self.ledger() if l.get("role") == "worker"], ["pass"])

    def test_a_round_that_pushed_nothing_stops_the_run(self):
        self.conflicted()
        self.fixer(push=False)
        out = self.drive()
        self.assertEqual((out["event"], out["task"]), ("blocked", "T1"))
        self.assertIn("pushed nothing", out["say"])
        self.assertEqual(self.task(1).get("status"), "blocked")

    def test_a_worker_that_exits_stops_the_run(self):
        self.conflicted()
        self.fixer(exits=True)
        out = self.drive()
        self.assertEqual((out["event"], out["task"]), ("blocked", "T1"))
        self.assertIn("fix round 1", out["say"])

    def test_a_conflict_that_outlasts_the_round_cap_stops_the_run(self):
        self.conflicted()
        self.set_sidecar(1, stage="checks", head_sha=SHA, fix_rounds=1)
        self.fixer(mergeStateStatus="DIRTY")
        out = self.drive()
        self.assertEqual((out["event"], out["task"]), ("blocked", "T1"))
        self.assertIn("used its 2 fix rounds", out["say"])
        self.assertEqual(len(self.hc_runs()), 1)

    def test_on_fail_ask_asks_first(self):
        self.toml('[checks]\non_fail = "ask"\n')
        self.conflicted()
        out = self.drive()
        self.assertEqual((out["event"], out["kind"]), ("ask", "conflict"))
        self.assertIn("hsk fix T1 --yes", out["say"])
        self.assertEqual(self.tick(), {"state": "idle"})  # asked once
        self.fixer()
        code, out, err = self.e.hsk("fix", self.tasks, "T1", "--yes")
        self.assertEqual((code, out["event"]), (0, "started"), err)

    def test_an_approval_a_push_would_clear_asks_first(self):
        self.toml("[approval]\ncleared_by_push = true\n")
        self.conflicted(reviewDecision="APPROVED")
        out = self.drive()
        self.assertEqual((out["event"], out["kind"]), ("ask", "push_clears_approval"))
        self.assertIn("conflicts with main", out["say"])
        self.assertEqual(self.hc_runs(), [])

    def test_a_merge_refused_over_a_conflict_becomes_a_fix_round(self):
        import driver
        self.conflicted(waiting(1, "done") + " · merge auto", merge_error="Pull Request is not mergeable")
        self.set_sidecar(1, stage="done", head_sha=SHA, ready_notified_sha=SHA)
        env = {k: v for k, v in self.e.env.items() if v is not None}
        with mock.patch.dict(os.environ, env, clear=True):
            step, ev = driver.Tick(self.tasks, None).on_pr_event(
                {"event": "ready", "task": "T1", "pr": URL % 1, "sha": SHA, "effective_merge": "auto"})
            self.assertEqual((step, ev["event"]), ("merge", "conflict"), ev)
            self.assertNotIn("conflict", driver.PERSON_EVENTS)
        self.fixer()
        self.assertEqual(self.tick()["step"], "fix")


class PauseStopResume(TickCase):
    """hsk pause, stop and resume: the person's switch on a run."""

    def hsk(self, *args):
        code, out, err = self.e.hsk(*args)
        self.assertEqual(code, 0, err)
        return out

    def resume(self, *tid):
        return self.hsk("resume", self.tasks, *tid)

    def drive(self):
        return os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "drive.json")

    def test_tick_does_nothing_while_paused_and_steps_after_resume(self):
        import time
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.hc(rules=[{"on": "run", "status": "working"}])
        self.assertEqual(self.hsk("pause", self.tasks), {"ok": True, "paused": True})
        self.assertTrue(os.path.exists(os.path.join(self.plans, ".p.pause")))
        self.assertEqual(self.tick(), {"state": "paused"})
        self.assertEqual(self.hc_runs(), [])
        write(self.inbox, json.dumps({"event": "idle", "task": "T1", "kind": "idle", "say": "x", "time": "t"}))
        before = time.time()
        out = self.resume()
        self.assertEqual((out["ok"], out["paused"]), (True, False))
        self.assertFalse(os.path.exists(os.path.join(self.plans, ".p.pause")))
        self.assertFalse(os.path.exists(self.inbox))
        with open(self.drive()) as f:
            self.assertGreaterEqual(json.load(f)["last_change_ts"], before - 1)
        self.assertEqual(self.tick()["step"], "dispatch")
        self.assertEqual([e.get("event") for e in self.events() if e.get("by") in ("pause", "resume")],
                         ["paused", "resumed"])

    def test_stop_ends_the_worker_blocks_the_task_and_restores_the_branch(self):
        import subprocess
        import tasks
        self.tasksfile([RUNNING + " · started 2026-12-10T10:00:00Z"])
        repo = tasks.TasksFile(self.tasks).repo_abs(".")
        git = ["git", "-C", repo, "-c", "user.email=a@b", "-c", "user.name=a"]
        subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run(git + ["checkout", "-q", "-b", "p/T1"], check=True)
        write(os.path.join(self.handoffs, ".T1.prev"), "main\n")
        self.hc(terminals={
            "f1": {"name": "t1-t1", "argv": [], "cwd": None, "parent": None, "notify": False, "state": "live",
                   "status": "working", "kind": None, "msg": None, "turn": 0},
            "f2": {"name": "triage", "argv": [], "cwd": None, "parent": None, "notify": False, "state": "live",
                   "status": "working", "kind": None, "msg": None, "turn": 0, "labels": {"hsk.run": "p"}},
            "f3": {"name": "other", "argv": [], "cwd": None, "parent": None, "notify": False, "state": "live",
                   "status": "working", "kind": None, "msg": None, "turn": 0, "labels": {"hsk.run": "q"}}})
        out = self.hsk("stop", self.tasks)
        self.assertEqual((out["ok"], out["paused"], sorted(out["ended"])), (True, True, ["f1", "f2"]))
        self.assertEqual(out["restored"], {"T1": "main"})
        self.assertTrue(os.path.exists(os.path.join(self.plans, ".p.pause")))
        with open(self.hc_state) as f:
            s = json.load(f)
        self.assertEqual(sorted(s["removed"]), ["f1", "f2"])
        self.assertIn("f3", s["terminals"])
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("term"), t.get("owner"), t.get("started")),
                         ("blocked", None, None, None))
        branch = subprocess.run(["git", "-C", repo, "symbolic-ref", "--short", "HEAD"], capture_output=True,
                                text=True).stdout.strip()
        self.assertEqual(branch, "main")
        self.assertIn(("stop", "T1", "blocked"), [(e["by"], e["task"], e.get("status")) for e in self.events()])
        self.assertEqual(self.tick(), {"state": "paused"})

    def test_resume_after_a_blocked_fix_round_waits_and_reports_the_red_checks_again(self):
        failed = [fake_gh.check_run("build", "COMPLETED", "FAILURE", url=FAIL_URL)]
        self.tasksfile([waiting(1, "blocked")])
        self.pr_records({1: dict(contexts=failed, headRefOid=NEW_SHA)})
        self.set_sidecar(1, stage="fix_needed", head_sha=SHA, fix_rounds=1, stage_event={"event": "checks_failed"},
                         handled_shas=[SHA, NEW_SHA, "conflict:" + NEW_SHA, "ask:" + SHA])
        out = self.resume("T1")
        self.assertEqual((out["task"], out["status"]), ("T1", "waiting"))
        self.assertEqual(self.task(1).get("status"), "waiting")
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["head_sha"], w["handled_shas"]), ("checks", NEW_SHA, [SHA, "ask:" + SHA]))
        self.assertNotIn("stage_event", w)
        self.assertTrue(w["head_seen_at"])
        ev = self.watch("--once")
        self.assertEqual((ev["event"], ev["task"]), ("checks_failed", "T1"))
        self.assertIn(("resume", "T1", "waiting"), [(e["by"], e["task"], e.get("status")) for e in self.events()])

    def test_resume_after_main_failed_is_done_with_a_fresh_merge_seen_at(self):
        self.tasksfile([waiting(1, "blocked") + " · merge_sha %s" % NEW_SHA])
        self.set_sidecar(1, stage="main_ci", head_sha=SHA, merge_seen_at="2026-01-01T00:00:00Z",
                         no_checks_alerted_sha=NEW_SHA)
        out = self.resume("T1")
        self.assertEqual(out["status"], "done")
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("merged")), ("done", None))
        w = self.sidecar(1)
        self.assertNotEqual(w["merge_seen_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(w["stage"], "main_ci")
        self.assertNotIn("no_checks_alerted_sha", w)
        self.assertEqual(self.hc_runs(), [])

    def test_resume_after_no_checks_on_an_open_pr_waits(self):
        self.tasksfile([waiting(1, "blocked")])
        self.pr_records({1: dict(contexts=[])})
        self.set_sidecar(1, stage="checks", head_sha=SHA, no_checks_alerted_sha=SHA,
                         head_seen_at="2026-01-01T00:00:00Z")
        self.assertEqual(self.resume("T1")["status"], "waiting")
        w = self.sidecar(1)
        self.assertEqual(w["stage"], "checks")
        self.assertNotEqual(w["head_seen_at"], "2026-01-01T00:00:00Z")
        self.assertNotIn("no_checks_alerted_sha", w)

    def test_resume_after_closed_waits(self):
        self.tasksfile([waiting(1, "blocked")])
        self.pr_records({1: dict(contexts=self.green())})
        self.set_sidecar(1, stage="checks", head_sha=SHA)
        self.assertEqual(self.resume("T1")["status"], "waiting")
        self.assertEqual(self.task(1).get("status"), "waiting")

    def test_a_trust_blocked_task_with_no_pr_goes_pending(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status blocked · term f1 · owner tick"])
        self.assertEqual(self.resume("T1")["status"], "pending")
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("term")), ("pending", None))

    def test_a_live_agent_is_not_reset(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status blocked · term f1 · owner tick"])
        self.hc(terminals={"f1": {"name": "t1-t1", "argv": [], "cwd": None, "parent": None, "notify": False,
                                  "state": "live", "status": "blocked", "kind": None, "msg": None, "turn": 1}})
        code, out, err = self.e.hsk("resume", self.tasks, "T1")
        self.assertEqual(code, 1)
        self.assertIn("hsk answer", err)
        self.assertEqual(self.task(1).get("status"), "blocked")

    def test_no_pr_task_ever_becomes_pending(self):
        self.tasksfile([waiting(1, "blocked"), waiting(2, "blocked") + " · merge_sha %s" % NEW_SHA])
        self.pr_records({1: dict(contexts=self.green()), 2: dict(contexts=self.green())})
        self.assertEqual(self.resume("T1")["status"], "waiting")
        self.assertEqual(self.resume("T2")["status"], "done")
        self.assertEqual([self.task(n).get("status") for n in (1, 2)], ["waiting", "done"])
        # A PR the forge cannot read is refused, never reset.
        self.tasksfile([waiting(3, "blocked")])
        self.prs({})
        code, out, err = self.e.hsk("resume", self.tasks, "T1")
        self.assertEqual(code, 1)
        self.assertEqual(self.task(1).get("status"), "blocked")


class Budget(TickCase):
    """[run] stop_task_over_budget and idle_hours."""

    def setUp(self):
        super().setUp()
        self.n = 0

    def session(self, role, dollars, task=None):
        """A registered session of `role` whose transcript costs `dollars` (Sonnet 5.5 output, $10/MTok)."""
        self.n += 1
        sid = "%08d-0000-0000-0000-000000000000" % self.n
        rec = {"role": role, "session": sid, "program": "claude", "since": "2026-12-10T09:00:00Z",
               "model": "claude-sonnet-5-5"}
        if task:
            rec["task"] = task
        path = os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "sessions.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(rec) + "\n")
        self.e.transcript(sid, [entry("r%d" % self.n, "2026-12-10T09:30:00Z", out=int(dollars * 100000), read=0,
                                      w1=0)])
        return sid

    def live(self, term="f1", status="working"):
        self.hc(terminals={term: {"name": "t1-t1", "argv": [], "cwd": None, "parent": None, "notify": False,
                                  "state": "live", "status": status, "kind": None, "msg": None, "turn": 0}},
                rules=[{"on": "run", "status": "working"}])

    def drive(self):
        path = os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "drive.json")
        if not os.path.exists(path):
            return {}
        with open(path) as f:
            return json.load(f)

    def set_drive(self, **kv):
        d = self.drive()
        d.update(kv)
        write(os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "drive.json"), json.dumps(d))

    def read_inbox(self):
        with open(self.inbox) as f:
            return json.load(f)

    def over_3x(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.hc(rules=[{"on": "run", "status": "working"}])
        code, out, err = self.e.hsk("dispatch", self.tasks, "T1")
        self.assertEqual(code, 0, err)
        write(os.path.join(self.e.state, "herdr-spec-kit", "sessions", out["session"] + ".json"),
              json.dumps({"cost": 0.35, "context_pct": 20}))

    def test_stop_task_over_budget_false_only_emits_over_budget(self):
        self.over_3x()
        code, out, err = self.e.hsk("wait", self.tasks, "T1")
        self.assertEqual((out["event"], out["ratio"]), ("over_budget", 3.5), err)
        self.assertNotIn("stopped", out)
        self.assertEqual(self.task(1).get("status"), "running")

    def test_stop_task_over_budget_true_blocks_the_task_at_3x(self):
        self.e.config("[run]\nstop_task_over_budget = true\n")
        self.over_3x()
        code, out, err = self.e.hsk("wait", self.tasks, "T1")
        self.assertEqual((out["event"], out["status"], out["stopped"]), ("over_budget", "blocked", True), err)
        t = self.task(1)
        self.assertEqual((t.get("status"), t.get("term")), ("blocked", None))
        with open(self.hc_state) as f:
            self.assertEqual(json.load(f)["removed"], ["f1"])

    def test_tick_blocks_a_task_at_3x_when_set(self):
        self.e.config("[run]\nstop_task_over_budget = true\n")
        self.over_3x()
        out = self.tick()
        self.assertEqual((out["step"], out["event"], out["task"], out["inbox"]),
                         ("over_budget", "over_budget", "T1", "over_budget"))
        self.assertEqual(self.task(1).get("status"), "blocked")

    def test_idle_fires_after_idle_hours_with_no_change(self):
        import time
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status blocked"])
        self.tick()  # the board's own idle: T1 needs the person
        self.assertEqual(self.tick(), {"state": "idle"})
        ts = self.drive()["last_change_ts"]
        self.assertAlmostEqual(ts, time.time(), delta=60)
        self.set_drive(last_change_ts=time.time() - 23 * 3600)
        self.assertEqual(self.tick(), {"state": "idle"})
        self.set_drive(last_change_ts=time.time() - 24 * 3600 - 1)
        out = self.tick()
        self.assertEqual((out["state"], out["step"], out["event"], out["inbox"]), ("idle", "idle", "idle", "idle"))
        self.assertIn("idle_hours", out["say"])
        self.assertIn("idle_hours", self.read_inbox()["say"])
        self.assertTrue(self.drive()["idle"])
        self.assertEqual(self.tick(), {"state": "idle", "stopped": True})
        # A change starts watching again.
        self.tasks_py("set", self.tasks, "T1", "status=pending")
        self.hc(rules=[{"on": "run", "status": "working"}])
        self.assertEqual(self.tick()["step"], "dispatch")
        self.assertNotIn("idle", self.drive())

    def test_idle_hours_from_config_and_resume_restarts_the_clock(self):
        import time
        self.e.config("[run]\nidle_hours = 1\n")
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status blocked"])
        self.tick()
        self.set_drive(last_change_ts=time.time() - 3601)
        self.assertEqual(self.tick()["step"], "idle")
        code, out, err = self.e.hsk("resume", self.tasks)
        self.assertEqual(code, 0, err)
        self.assertNotIn("idle", self.drive())
        self.assertEqual(self.tick()["state"], "idle")
        self.assertNotIn("stopped", self.tick())

    def test_a_new_pr_snapshot_restarts_the_idle_clock(self):
        self.tasksfile([waiting(1)])
        self.pr_records({1: dict(contexts=[])})
        self.set_drive(last_change_ts=1.0)
        self.watch("--once")
        self.assertGreater(self.drive()["last_change_ts"], 1.0)
        self.set_drive(last_change_ts=1.0)
        self.watch("--once")
        self.assertEqual(self.drive()["last_change_ts"], 1.0)

    def test_a_leftover_max_run_dollars_is_ignored(self):
        """The dollar cap is gone: an old config that still sets it changes nothing and says nothing."""
        self.e.config("[run]\nmax_run_dollars = 5\n")
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.hc(rules=[{"on": "run", "status": "working"}])
        self.assertEqual(self.tick()["step"], "dispatch")


if __name__ == "__main__":
    unittest.main()
