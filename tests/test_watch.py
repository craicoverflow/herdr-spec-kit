"""Tests for `hsk watch`, against a fake gh (tests/fake_gh.py) and a fake hc (tests/fake_hc.py).

Run from the repo root: python3 -m unittest tests.test_watch -v
"""

import datetime
import hashlib
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(os.path.dirname(HERE), "skills", "run", "scripts"))
import fake_gh  # noqa: E402
import watch  # noqa: E402
from test_hsk import Env, write  # noqa: E402

FAKE_GH = os.path.join(HERE, "fake_gh.py")
FAKE_HC = os.path.join(HERE, "fake_hc.py")
HEADER = ('---\ntype: tasks\ntitle: T\nstatus: approved\ncreated: 2026-12-08\nspec: "[[p-spec]]"\n'
          'plan: "[[p-plan]]"\n---\n\n# Tasks\n\n')
BRIEF = ("# T{n}: Task {n}\n\nSize: S.\n\n## Scope\n- Branch: `p/T{n}`, from `main`\n\n## Sizing\n"
         "D0 S0 V0 R0 N0 C0 → haiku:low · advisor none · budget $0.10\noverride: test\n\n## Handoff\nx\n")
URL = "https://github.com/owner/repo/pull/%d"
SHA = "a" * 40


def waiting(n, status="waiting"):
    return "repo . · tier haiku · effort low · gate pr · status %s · pr %s" % (status, URL % n)


def check_card(case, exit_code=0, status="approved", advice="auto"):
    """Card `c` in a temp KB; its script marks a run in `ran` and exits `exit_code`. Returns the KB folder."""
    kb = os.path.join(case.e.root, "kb")
    script = '#!/bin/sh\necho "$HSK_VERIFY_PHASE" >> "$(dirname "$0")/ran"\nexit %d\n' % exit_code
    path = os.path.join(kb, "checks", "c.sh")
    write(path, script)
    os.chmod(path, 0o755)
    write(os.path.join(kb, "checks", "c.md"),
          "---\ntype: check\nstatus: %s\nrun: c.sh\nmerge_advice: %s\nsha256: %s\n---\n1. step\n"
          % (status, advice, hashlib.sha256(script.encode()).hexdigest()))
    case.e.env["HSK_CONFIG_JSON"] = json.dumps({"kb": {"dir": kb}})
    return kb


def read_lines(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return f.read().splitlines()


class WatchCase(unittest.TestCase):
    def setUp(self):
        self.e = Env(self)
        os.chmod(FAKE_GH, 0o755)
        os.chmod(FAKE_HC, 0o755)
        os.symlink(FAKE_GH, os.path.join(self.e.bin, "gh"))
        for prog in ("hc", "herdr-app"):
            os.symlink(FAKE_HC, os.path.join(self.e.bin, prog))
        self.gh_state = os.path.join(self.e.root, "gh.json")
        self.hc_state = os.path.join(self.e.root, "hc.json")
        self.xdg = os.path.join(self.e.root, "xdg")
        self.e.env.update(FAKE_GH_STATE=self.gh_state, FAKE_HC_STATE=self.hc_state, XDG_CONFIG_HOME=self.xdg,
                          HC_TERMINAL_ID="t0", HSK_WATCH_POLL="0.01")
        write(self.hc_state, json.dumps({"terminals": {}, "rules": [], "me": "t0"}))
        self.plans = os.path.join(self.e.root, "work", "plans")
        self.handoffs = os.path.join(self.plans, "p-handoffs")
        self.tasks = os.path.join(self.plans, "p-tasks.md")
        self.prs({})

    def tasksfile(self, lines):
        write(self.tasks, HEADER + "".join("- [ ] [[p-briefs/T%d]] · T%d · %s\n" % (i + 1, i + 1, l)
                                           for i, l in enumerate(lines)))
        for i in range(len(lines)):
            write(os.path.join(self.plans, "p-briefs", "T%d.md" % (i + 1)), BRIEF.format(n=i + 1))

    def prs(self, contexts_by_n):
        write(self.gh_state, json.dumps({"prs": {URL % n: fake_gh.pr(URL % n, contexts=c)
                                                 for n, c in contexts_by_n.items()}}))

    def pr_records(self, records):
        """records: {n: fields to override on the default open PR}."""
        write(self.gh_state, json.dumps({"prs": {URL % n: fake_gh.pr(URL % n, **over)
                                                 for n, over in records.items()}}))

    def watch(self, *extra):
        code, out, err = self.e.hsk("watch", self.tasks, *extra)
        self.assertEqual(code, 0, err)
        return out

    def task(self, n):
        import tasks
        return tasks.TasksFile(self.tasks).task("T%d" % n)

    def sidecar(self, n):
        path = os.path.join(self.handoffs, ".T%d.watch.json" % n)
        if not os.path.exists(path):
            return {}
        with open(path) as f:
            return json.load(f)

    def set_sidecar(self, n, **kv):
        w = self.sidecar(n)
        w.update(kv)
        write(os.path.join(self.handoffs, ".T%d.watch.json" % n), json.dumps(w))

    def ledger(self):
        path = os.path.join(self.e.state, "herdr-spec-kit", "ledger.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(x) for x in f if x.strip()]

    def events(self):
        path = os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "events.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(x) for x in f if x.strip()]

    def hc_runs(self):
        with open(self.hc_state) as f:
            s = json.load(f)
        return [r for r in s.get("log", []) if r.get("argv", [])[:1] == ["run"]]

    def green(self):
        return [fake_gh.check_run("build"), fake_gh.status_context("ci/lint")]


class Checks(WatchCase):

    # The rule.

    def test_evaluate_rule(self):
        def ctx(nodes):
            return [{"type": n["__typename"], "name": n.get("name") or n.get("context"),
                     "status": n.get("status"), "conclusion": n.get("conclusion"), "state": n.get("state"),
                     "url": n.get("detailsUrl") or n.get("targetUrl")} for n in nodes]
        self.assertEqual(watch.evaluate([])["result"], "pending")
        self.assertTrue(watch.evaluate([])["empty"])
        self.assertEqual(watch.evaluate(ctx(self.green()))["result"], "passed")
        self.assertEqual(watch.evaluate(ctx([fake_gh.status_context("x", "EXPECTED")]))["result"], "pending")
        self.assertEqual(watch.evaluate(ctx([fake_gh.check_run("x", "IN_PROGRESS", None)]))["result"], "pending")
        self.assertEqual(watch.evaluate([{"type": None, "name": None}])["result"], "pending")
        for c in ("SUCCESS", "NEUTRAL", "SKIPPED"):
            self.assertEqual(watch.evaluate(ctx([fake_gh.check_run("x", conclusion=c)]))["result"], "passed")
        for c in ("FAILURE", "TIMED_OUT", "CANCELLED", "STARTUP_FAILURE", "ACTION_REQUIRED", "STALE"):
            self.assertEqual(watch.evaluate(ctx([fake_gh.check_run("x", conclusion=c)]))["result"], "failed")
        for s in ("FAILURE", "ERROR"):
            self.assertEqual(watch.evaluate(ctx([fake_gh.status_context("x", s)]))["result"], "failed")
        # A failure waits for the pending checks, then lists every failing one.
        mixed = ctx([fake_gh.check_run("a", conclusion="FAILURE"), fake_gh.check_run("b", "QUEUED", None)])
        self.assertEqual(watch.evaluate(mixed)["result"], "pending")
        both = ctx([fake_gh.check_run("a", conclusion="FAILURE"), fake_gh.status_context("b", "ERROR")])
        self.assertEqual([f["name"] for f in watch.evaluate(both)["failed"]], ["a", "b"])
        self.assertEqual(watch.evaluate(both, require=["c"])["result"], "pending")

    # hsk watch.

    def test_no_active_pr_prints_none(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · status pending",
                        "repo . · tier haiku · effort low · gate pr · status waiting · pr https://x/pull/1",
                        "repo . · tier haiku · effort low · gate pr · status waiting · "
                        "pr https://gitlab.example/g/p/-/merge_requests/3",
                        "repo . · tier haiku · effort low · gate pr · status done · merged 2026-12-10T00:00:00Z · pr %s" % (URL % 4)])
        self.assertEqual(self.watch("--once"), {"event": "none"})
        self.assertEqual(self.watch(), {"event": "none"})

    def test_two_failures_in_one_poll_are_both_reported(self):
        self.tasksfile([waiting(1), waiting(2)])
        bad = [fake_gh.check_run("build", conclusion="FAILURE", url="https://ci/1")]
        self.prs({1: bad, 2: bad})
        first = self.watch("--once")
        self.assertEqual((first["event"], first["task"], first["sha"]), ("checks_failed", "T1", SHA))
        self.assertEqual(first["failed"], [{"name": "build", "url": "https://ci/1"}])
        self.assertEqual(self.sidecar(1)["handled_shas"], [SHA])
        self.assertNotIn(SHA, self.sidecar(2).get("handled_shas", []))  # not printed yet, so not marked
        second = self.watch("--once")
        self.assertEqual((second["event"], second["task"]), ("checks_failed", "T2"))
        self.assertEqual(self.sidecar(2)["handled_shas"], [SHA])
        self.assertEqual(self.sidecar(2)["pending_events"], [])
        self.assertEqual((self.sidecar(1)["stage"], self.sidecar(2)["stage"]), ("fix_needed", "fix_needed"))
        self.assertEqual(self.ledger(), [])
        self.assertIn({"task": "T1", "stage": "fix_needed", "was": "checks"},
                      [{k: e.get(k) for k in ("task", "stage", "was")} for e in self.events()])

    def test_failure_repeats_only_while_its_repo_is_idle(self):
        self.tasksfile([waiting(1), "repo . · tier haiku · effort low · gate cmd:true · status running"])
        self.prs({1: [fake_gh.check_run("build", conclusion="FAILURE")]})
        self.assertEqual(self.watch("--once")["event"], "checks_failed")
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.tasksfile([waiting(1), "repo . · tier haiku · effort low · gate cmd:true · status done"])
        again = self.watch("--once")
        self.assertEqual((again["event"], again["sha"]), ("checks_failed", SHA))
        self.assertEqual(self.sidecar(1)["handled_shas"], [SHA])

    def test_all_green_without_rule_passes_once(self):
        self.tasksfile([waiting(1)])
        self.prs({1: self.green()})
        self.assertEqual(self.watch("--once"), {"event": "checks_passed", "task": "T1", "pr": URL % 1})
        self.assertEqual(self.task(1).get("status"), "done")
        lines = self.ledger()
        self.assertEqual([(l["task"], l["result"]) for l in lines], [("T1", "pass")])
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["head_sha"]), ("done", SHA))
        self.assertTrue(w["summary"].startswith("PR #1: checks 2/2"), w["summary"])
        self.assertTrue(w["polled_at"])
        # Green and clean but not approved (require = "forge"): said once for the head, then pending.
        self.assertEqual(self.watch("--once")["event"], "awaiting_approval")
        again = self.watch("--once")
        self.assertEqual(again["event"], "pending")
        self.assertEqual(again["tasks"][0]["task"], "T1")
        self.assertEqual(len(self.ledger()), 1)
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertIn(("T1", "done", "checks_passed"),
                      [(e.get("task"), e.get("status"), e.get("why")) for e in self.events()])
        self.assertEqual(self.hc_runs(), [])

    def test_all_green_without_once_exits_on_the_event(self):
        self.tasksfile([waiting(1)])
        self.prs({1: self.green()})
        self.assertEqual(self.watch()["event"], "checks_passed")

    def test_all_green_with_rule_is_pr_rule_ready_and_starts_no_agent(self):
        rule = os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.md")
        write(rule, "Check the PR description.\n")
        self.tasksfile([waiting(1)])
        self.prs({1: self.green()})
        self.assertEqual(self.watch("--once"),
                         {"event": "pr_rule_ready", "task": "T1", "pr": URL % 1, "rule": rule})
        self.assertEqual(self.hc_runs(), [])
        self.assertEqual(self.ledger(), [])
        self.assertEqual(self.task(1).get("status"), "waiting")
        self.assertEqual(self.sidecar(1)["stage"], "pr_rule")
        # Its repo is busy: no second pr_rule_ready.
        self.tasksfile([waiting(1), "repo . · tier haiku · effort low · gate cmd:true · status running"])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertEqual(self.ledger(), [])
        self.assertEqual(self.hc_runs(), [])
        self.assertEqual(self.sidecar(1)["stage"], "pr_rule")

    def test_empty_rollup_stays_pending_then_blocks_with_no_checks(self):
        self.tasksfile([waiting(1)])
        self.prs({1: []})
        out = self.watch("--once")
        self.assertEqual(out["event"], "pending")
        self.assertEqual(out["tasks"][0]["stage"], "checks")
        self.assertIn("no checks yet", out["tasks"][0]["summary"])
        self.assertEqual(self.watch("--once")["event"], "pending")
        old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=16))
        self.set_sidecar(1, head_seen_at=old.strftime("%Y-%m-%dT%H:%M:%SZ"))
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["pr"], out["sha"], out["stage"]),
                         ("no_checks", "T1", URL % 1, SHA, "checks"))
        self.assertIn("15m", out["say"])
        self.assertEqual(self.task(1).get("status"), "blocked")
        self.assertEqual(self.sidecar(1)["no_checks_alerted_sha"], SHA)
        self.assertEqual(self.ledger(), [])
        self.assertIn(("T1", "blocked", "no_checks"),
                      [(e.get("task"), e.get("status"), e.get("why")) for e in self.events()])
        self.assertEqual(self.watch("--once"), {"event": "none"})

    def test_no_checks_timing_from_machine_pr_toml(self):
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"), '[timing]\nno_checks = "5m"\n')
        self.tasksfile([waiting(1)])
        self.prs({1: []})
        old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=6))
        self.set_sidecar(1, head_seen_at=old.strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertEqual(self.watch("--once")["event"], "no_checks")

    def test_expected_status_stays_pending(self):
        self.tasksfile([waiting(1)])
        self.prs({1: [fake_gh.check_run("build"), fake_gh.status_context("ci/required", "EXPECTED")]})
        old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2))
        self.set_sidecar(1, head_seen_at=old.strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertEqual(self.task(1).get("status"), "waiting")

    def test_stale_check_run_fails(self):
        self.tasksfile([waiting(1)])
        self.prs({1: [fake_gh.check_run("build"), fake_gh.check_run("old", conclusion="STALE", url="https://ci/9")]})
        out = self.watch("--once")
        self.assertEqual((out["event"], out["failed"]), ("checks_failed", [{"name": "old", "url": "https://ci/9"}]))
        self.assertEqual(self.watch("--once")["event"], "checks_failed")  # repeated while idle, same sha
        self.assertEqual(self.sidecar(1)["handled_shas"], [SHA])


MERGE_SHA = "b" * 40
NEW_SHA = "c" * 40
MERGED_AT = "2026-12-11T09:30:00Z"


class Merges(WatchCase):
    def merged_pr(self, n):
        return {n: {"state": "MERGED", "mergedAt": MERGED_AT, "mergeCommit": {"oid": MERGE_SHA},
                    "contexts": self.green()}}

    def next_state(self):
        import tasks
        code, data = watch.call_tasks(tasks.cmd_next, tasks.TasksFile(self.tasks), set())
        return data

    def test_merge_records_merged_and_starts_dependents(self):
        self.tasksfile([waiting(1, "done"), "needs T1@merged · repo . · tier haiku · gate pr · status pending"])
        self.pr_records(self.merged_pr(1))
        self.assertEqual(self.next_state()["state"], "wait")
        self.assertEqual(self.watch("--once"),
                         {"event": "merged", "task": "T1", "pr": URL % 1, "merge_sha": MERGE_SHA})
        t = self.task(1)
        self.assertEqual((t.get("merged"), t.get("merge_sha"), t.get("status")), (MERGED_AT, MERGE_SHA, "done"))
        w = self.sidecar(1)
        self.assertEqual(w["stage"], "merged")
        self.assertTrue(w["merge_seen_at"])
        self.assertEqual(self.ledger(), [])  # done already: no second cost line
        self.assertIn(("T1", "merged"), [(e.get("task"), e.get("stage")) for e in self.events()])
        nxt = self.next_state()
        self.assertEqual((nxt["state"], nxt["task"]["id"]), ("ready", "T2"))
        self.assertEqual(self.watch("--once"), {"event": "none"})  # merged: no longer watched

    def test_poll_records_the_prs_refs_and_keeps_them_on_merge(self):
        self.tasksfile([waiting(1, "done")])
        self.pr_records({1: {"headRefName": "p/T1", "baseRefName": "main", "contexts": self.green()}})
        self.watch("--once")
        w = self.sidecar(1)
        self.assertEqual((w["base_ref"], w["head_ref"], w["head_sha"]), ("main", "p/T1", "a" * 40))
        # A snapshot without the names, as of a deleted branch, leaves what is recorded.
        merged = self.merged_pr(1)[1]
        self.pr_records({1: dict(merged, headRefName="", baseRefName=None)})
        self.assertEqual(self.watch("--once")["event"], "merged")
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["base_ref"], w["head_ref"]), ("merged", "main", "p/T1"))

    def test_merge_while_waiting_makes_it_done(self):
        self.tasksfile([waiting(1)])
        self.pr_records(self.merged_pr(1))
        self.assertEqual(self.watch("--once")["event"], "merged")
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertEqual([(l["task"], l["result"]) for l in self.ledger()], [("T1", "pass")])
        self.assertEqual(self.sidecar(1)["cost_recorded_attempt"], 0)
        self.assertEqual(self.next_state()["state"], "complete")

    def test_merge_while_waiting_skips_a_recorded_cost(self):
        self.tasksfile([waiting(1) + " · attempts haiku:low"])
        self.set_sidecar(1, cost_recorded_attempt=1, stage="pr_rule")
        self.pr_records(self.merged_pr(1))
        self.assertEqual(self.watch("--once")["event"], "merged")
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertEqual(self.ledger(), [])

    def test_checks_passed_records_the_cost_attempt(self):
        self.tasksfile([waiting(1) + " · attempts haiku:low>sonnet:medium"])
        self.prs({1: self.green()})
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        self.assertEqual(self.sidecar(1)["cost_recorded_attempt"], 2)

    def test_closed_blocks(self):
        self.tasksfile([waiting(1)])
        self.pr_records({1: {"state": "CLOSED", "contexts": self.green()}})
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["pr"]), ("closed", "T1", URL % 1))
        self.assertTrue(out["say"])
        self.assertEqual(self.task(1).get("status"), "blocked")
        self.assertIn(("T1", "blocked", "closed"),
                      [(e.get("task"), e.get("status"), e.get("why")) for e in self.events()])
        self.assertEqual(self.watch("--once"), {"event": "none"})

    def test_head_moved_outside_the_kit_blocks(self):
        self.tasksfile([waiting(1)])
        self.prs({1: []})
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.pr_records({1: {"headRefOid": NEW_SHA, "contexts": self.green()}})
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["pr"], out["old_sha"], out["new_sha"]),
                         ("head_moved", "T1", URL % 1, SHA, NEW_SHA))
        self.assertEqual(self.task(1).get("status"), "blocked")
        self.assertEqual(self.sidecar(1)["head_sha"], SHA)  # not taken: hsk resume confirms it
        self.assertIn(("T1", "blocked", "head_moved"),
                      [(e.get("task"), e.get("status"), e.get("why")) for e in self.events()])

    def test_kit_push_takes_the_new_head_silently(self):
        self.tasksfile([waiting(1)])
        self.prs({1: [fake_gh.check_run("build", conclusion="FAILURE")]})
        self.assertEqual(self.watch("--once")["event"], "checks_failed")
        import tasks
        tf = tasks.TasksFile(self.tasks)
        watch.mark_kit_push(tf, tf.task("T1"))
        self.assertTrue(self.sidecar(1)["expect_new_head"])
        self.pr_records({1: {"headRefOid": NEW_SHA, "contexts": []}})
        self.assertEqual(self.watch("--once")["event"], "pending")
        w = self.sidecar(1)
        self.assertEqual((w["head_sha"], w["stage"]), (NEW_SHA, "checks"))
        self.assertNotIn("expect_new_head", w)
        self.assertEqual(self.task(1).get("status"), "waiting")
        # The new head's checks are decided as usual.
        self.pr_records({1: {"headRefOid": NEW_SHA, "contexts": self.green()}})
        self.assertEqual(self.watch("--once")["event"], "checks_passed")

    CONFLICT = {"event": "conflict", "task": "T1", "pr": URL % 1, "sha": SHA, "base": "main"}

    def test_a_conflict_needs_a_fix_round_and_hides_green_checks(self):
        self.tasksfile([waiting(1)])
        self.pr_records({1: {"mergeStateStatus": "DIRTY", "contexts": self.green()}})
        self.assertEqual(self.watch("--once"), self.CONFLICT)
        self.assertEqual(self.task(1).get("status"), "waiting")
        self.assertEqual((self.sidecar(1)["stage"], self.sidecar(1)["stage_event"]), ("fix_needed", self.CONFLICT))
        # Repeated until a round starts, never checks_passed; logged once.
        self.assertEqual(self.watch("--once"), self.CONFLICT)
        self.assertEqual([e.get("event") for e in self.events()].count("conflict"), 1)

    def test_a_conflict_on_a_done_task_takes_it_back_to_waiting(self):
        self.tasksfile([waiting(1, "done")])
        self.pr_records({1: {"mergeStateStatus": "DIRTY", "contexts": self.green(), "reviewDecision": None}})
        self.assertEqual(self.watch("--once"), self.CONFLICT)
        self.assertEqual(self.task(1).get("status"), "waiting")
        self.assertIn(("waiting", "conflict"), [(e.get("status"), e.get("why")) for e in self.events()])

    def test_a_conflict_that_went_away_goes_back_to_the_checks(self):
        self.tasksfile([waiting(1), "repo . · tier haiku · effort low · gate cmd:true · status running"])
        self.pr_records({1: {"mergeStateStatus": "DIRTY", "contexts": self.green()}})
        self.assertEqual(self.watch("--once"), self.CONFLICT)
        self.assertEqual(self.watch("--once")["event"], "pending")  # the repo is busy: not repeated
        self.pr_records({1: {"mergeStateStatus": "UNKNOWN", "contexts": self.green()}})
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertEqual(self.sidecar(1)["stage"], "fix_needed")
        self.pr_records({1: {"mergeStateStatus": "CLEAN", "contexts": self.green()}})
        self.assertEqual(self.watch("--once")["event"], "checks_passed")

    def test_a_conflict_in_the_merge_queue_is_left_to_the_queue(self):
        self.tasksfile([waiting(1, "done")])
        self.set_sidecar(1, stage="queued", head_sha=SHA)
        self.pr_records({1: {"mergeStateStatus": "DIRTY", "contexts": self.green(), "isMergeQueueEnabled": True,
                             "mergeQueueEntry": {"state": "QUEUED", "position": 1, "estimatedTimeToMerge": 60}}})
        self.assertEqual(self.watch("--once")["event"], "pending")


FAIL_URL = "https://github.com/owner/repo/actions/runs/77/job/1"


class ApprovalGuard(WatchCase):
    def setUp(self):
        super().setUp()
        self.e.env.update(HSK_POLL="0.01", HSK_START_SECONDS="0.3")
        self.tasksfile([waiting(1)])

    def failing(self, rules="FORBIDDEN", **over):
        rec = dict(contexts=[fake_gh.check_run("build", conclusion="FAILURE", url=FAIL_URL)], headRefName="p/T1",
                   reviewDecision="APPROVED")
        rec.update(over)
        state = {"prs": {URL % 1: fake_gh.pr(URL % 1, **rec)}, "run_logs": {"77": "Error: test_x failed\n"}}
        if rules is not None:
            state["branch_rules"] = {URL % 1: rules}
        write(self.gh_state, json.dumps(state))

    def agent_starts(self):
        with open(self.hc_state) as f:
            s = json.load(f)
        s["rules"] = [{"on": "run", "match": "Fix round", "status": "working"}]
        write(self.hc_state, json.dumps(s))

    def test_approved_pr_asks_once_and_fix_needs_yes(self):
        self.failing()
        out = self.watch("--once")
        self.assertEqual((out["event"], out["kind"], out["task"], out["pr"]),
                         ("ask", "push_clears_approval", "T1", URL % 1))
        self.assertTrue(out["say"])
        w = self.sidecar(1)
        self.assertEqual(w["handled_shas"], [SHA, "ask:" + SHA])
        self.assertEqual((w["stage"], w["stage_event"]["event"]), ("fix_needed", "checks_failed"))
        # The same head asks no more: a "no" is not asked again at once.
        self.assertEqual(self.watch("--once")["event"], "pending")
        code, _, err = self.e.hsk("fix", self.tasks, "T1")
        self.assertEqual(code, 1)
        self.assertIn("--yes", err)
        self.assertEqual(self.hc_runs(), [])
        self.agent_starts()
        code, out, err = self.e.hsk("fix", self.tasks, "T1", "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual((out["event"], out["fix_round"]), ("started", 1))
        self.assertEqual(len(self.hc_runs()), 1)
        self.assertEqual(self.task(1).get("status"), "running")
        self.assertEqual(self.sidecar(1).get("extra_fix_rounds", 0), 0)  # --yes below the cap grants nothing

    def test_a_new_head_asks_again(self):
        self.failing()
        self.assertEqual(self.watch("--once")["event"], "ask")
        import tasks
        tf = tasks.TasksFile(self.tasks)
        watch.mark_kit_push(tf, tf.task("T1"))
        self.failing(headRefOid=NEW_SHA)
        out = self.watch("--once")
        self.assertEqual(out["event"], "ask")
        self.assertIn("ask:" + NEW_SHA, self.sidecar(1)["handled_shas"])

    def test_latest_reviews_decide_when_the_decision_is_empty(self):
        self.failing(reviewDecision=None, latestReviews=[fake_gh.review("ana")])
        self.assertEqual(self.watch("--once")["event"], "ask")
        self.tasksfile([waiting(1)])
        self.set_sidecar(1, handled_shas=[], stage="checks", stage_event=None)
        self.failing(reviewDecision=None, latestReviews=[fake_gh.review("ana"),
                                                         fake_gh.review("bo", "CHANGES_REQUESTED")])
        self.assertEqual(self.watch("--once")["event"], "checks_failed")

    def test_a_push_that_keeps_approvals_is_a_plain_failure(self):
        self.failing(rules={"branchProtectionRule": {"dismissesStaleReviews": False}, "rules": []})
        self.assertEqual(self.watch("--once")["event"], "checks_failed")

    def test_an_unapproved_pr_is_a_plain_failure(self):
        self.failing(reviewDecision="REVIEW_REQUIRED")
        self.assertEqual(self.watch("--once")["event"], "checks_failed")

    def test_a_repeated_pr_rule_failure_asks(self):
        self.failing(contexts=self.green())
        event = {"event": "pr_rule_failed", "task": "T1", "why": "no description", "pr": URL % 1}
        self.set_sidecar(1, head_sha=SHA, stage="fix_needed", stage_event=event)
        out = self.watch("--once")
        self.assertEqual((out["event"], out["kind"]), ("ask", "push_clears_approval"))
        self.assertEqual(self.watch("--once")["event"], "pending")

    def test_cleared_by_push_rule(self):
        class Forge:
            def __init__(self, value):
                self.value = value

            def cleared_by_push(self, url):
                if isinstance(self.value, Exception):
                    raise self.value
                return self.value
        self.assertIs(watch.cleared_by_push(None, Forge(None), URL % 1), True)
        self.assertIs(watch.cleared_by_push(None, Forge(False), URL % 1), False)
        self.assertIs(watch.cleared_by_push(None, Forge(watch.forges.ForgeError("x")), URL % 1), True)
        self.assertIs(watch.cleared_by_push({"cleared_by_push": False}, None, URL % 1), False)
        self.assertIs(watch.cleared_by_push({"cleared_by_push": True}, Forge(False), URL % 1), True)


class PrToml(WatchCase):
    """tasks.pr_toml: the per-repo PR policy, validated, with a default for every key."""

    def setUp(self):
        super().setUp()
        self.tasksfile([waiting(1)])

    def gates(self, *parts):
        return os.path.join(self.xdg, "herdr-spec-kit", "gates", *parts)

    def folder_toml(self, text):
        import tasks
        tf = tasks.TasksFile(self.tasks)
        key = tasks.folder_key(tf.repo_abs(tf.task("T1").get("repo")))
        p = self.gates("folders", key, "pr.toml")
        write(p, text)
        return p

    def load(self, text=None, gate_file=None):
        import tasks
        if text is not None:
            write(self.gates("pr.toml"), text)
        old = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self.xdg
        try:
            tf = tasks.TasksFile(self.tasks)
            return tasks.pr_toml(tf, tf.task("T1"), gate_file)
        finally:
            if old is None:
                del os.environ["XDG_CONFIG_HOME"]
            else:
                os.environ["XDG_CONFIG_HOME"] = old

    def test_defaults_with_no_file(self):
        settings, source, path = self.load()
        self.assertEqual((source, path), ("none", None))
        self.assertEqual(settings, {
            "checks": {"require": "all", "on_fail": "fix", "max_fix_rounds": 2, "rerun_failed_actions": False},
            "approval": {"require": "forge", "feedback": "humans", "bots": [], "cleared_by_push": None,
                         "assessment_pattern": None, "rerequest": {}},
            "merge": {"policy": None, "method": "squash", "delete_branch": False, "when": None,
                      "after_merge": "none", "on_verify_fail": "block"},
            "timing": {"no_checks": 900, "checks": 900, "bot_review": 1200, "approval": 14400, "queue": 1800,
                       "main_ci": 1800},
            "ci": {},
            "hooks": {"on_ready": None, "on_merged": None},
            "fix": {"instructions": None, "instructions_file": None, "feedback_instructions": None,
                    "feedback_instructions_file": None, "checks_instructions": None,
                    "checks_instructions_file": None},
        })

    def test_values_are_read_and_others_default(self):
        settings, source, path = self.load(
            '[checks]\nrequire = ["build", "lint"]\nmax_fix_rounds = 0\n'
            '[approval]\nfeedback = "bots"\nbots = ["renovate"]\ncleared_by_push = false\n'
            '[approval.rerequest."renovate"]\ncmd = "trigger {pr} {head_sha}"\n'
            '[merge]\npolicy = "auto"\nmethod = "queue"\nwhen = "make ready"\n'
            '[timing]\nbot_review = "10m"\napproval = "1d"\n'
            '[ci."ci.example.com"]\nmcp = "jenkins"\nhint = "logs at /job"\n'
            '[hooks]\non_ready = "add-reviewers {pr}"\non_merged = "notify"\n'
            '[fix]\ninstructions = "use our skill"\n')
        self.assertEqual((source, path), ("machine", self.gates("pr.toml")))
        self.assertEqual(settings["checks"]["require"], ["build", "lint"])
        self.assertEqual(settings["checks"]["max_fix_rounds"], 0)
        self.assertEqual(settings["checks"]["on_fail"], "fix")
        self.assertEqual(settings["approval"]["feedback"], "bots")
        self.assertEqual(settings["approval"]["bots"], ["renovate"])
        self.assertEqual(settings["approval"]["rerequest"], {"renovate": {"cmd": "trigger {pr} {head_sha}"}})
        self.assertIs(settings["approval"]["cleared_by_push"], False)
        self.assertEqual((settings["merge"]["policy"], settings["merge"]["method"], settings["merge"]["when"]),
                         ("auto", "queue", "make ready"))
        self.assertEqual(settings["timing"]["bot_review"], 600)
        self.assertEqual(settings["timing"]["approval"], 86400)
        self.assertEqual(settings["timing"]["no_checks"], 900)
        self.assertEqual(settings["ci"], {"ci.example.com": {"mcp": "jenkins", "hint": "logs at /job",
                                                             "log": None, "rerun": None}})
        self.assertEqual(settings["hooks"], {"on_ready": "add-reviewers {pr}", "on_merged": "notify"})
        self.assertEqual(settings["fix"]["instructions"], "use our skill")

    def test_bad_values_raise_naming_the_key(self):
        import tasks
        cases = {
            '[checks]\nrequire = "some"\n': "[checks] require",
            '[checks]\nrequire = [1]\n': "[checks] require",
            '[checks]\non_fail = "retry"\n': "[checks] on_fail",
            '[checks]\nmax_fix_rounds = -1\n': "[checks] max_fix_rounds",
            '[checks]\nmax_fix_rounds = true\n': "[checks] max_fix_rounds",
            '[checks]\nrerun_failed_actions = "yes"\n': "[checks] rerun_failed_actions",
            '[approval]\nrequire = "two"\n': "[approval] require",
            '[approval]\nfeedback = "some"\n': "[approval] feedback",
            '[approval]\nbots = "renovate"\n': "[approval] bots",
            '[approval]\nbots = [""]\n': "[approval] bots",
            '[approval]\ncleared_by_push = 1\n': "[approval] cleared_by_push",
            '[approval]\nrerequest = "x"\n': "[approval.rerequest]",
            '[approval.rerequest."b"]\ncmd = ""\n': '[approval.rerequest."b"] cmd',
            '[approval.rerequest."b"]\nurl = "x"\n': '[approval.rerequest."b"] url',
            '[merge]\npolicy = "always"\n': "[merge] policy",
            '[merge]\nmethod = "fast-forward"\n': "[merge] method",
            '[merge]\ndelete_branch = "no"\n': "[merge] delete_branch",
            '[merge]\nwhen = 3\n': "[merge] when",
            '[merge]\nafter_merge = "deploy"\n': "[merge] after_merge",
            '[merge]\non_verify_fail = "ignore"\n': "[merge] on_verify_fail",
            '[timing]\nno_checks = "soon"\n': "[timing] no_checks",
            '[timing]\nbot_review = "soon"\n': "[timing] bot_review",
            '[timing]\nqueue = 30\n': "[timing] queue",
            '[timing]\nslow = "1h"\n': "[timing] slow",
            '[ci."x"]\nmcp = 1\n': '[ci."x"] mcp',
            '[ci."x"]\nurl = "y"\n': '[ci."x"] url',
            'ci = "x"\n': "[ci]",
            '[hooks]\non_ready = 1\n': "[hooks] on_ready",
            '[hooks]\non_merged = ["a"]\n': "[hooks] on_merged",
            '[hooks]\non_open = "a"\n': "[hooks] on_open",
            '[fix]\ninstructions = 1\n': "[fix] instructions",
            '[fix]\nunknown = "x"\n': "[fix] unknown",
            '[extra]\nx = 1\n': "[extra]",
            'checks = 1\n': "[checks]",
        }
        for text, key in cases.items():
            with self.subTest(text=text):
                with self.assertRaises(tasks.Usage) as cm:
                    self.load(text)
                self.assertIn(key, str(cm.exception))

    def test_unreadable_toml_raises(self):
        import tasks
        with self.assertRaises(tasks.Usage):
            self.load("[checks\n")

    def test_missing_session_file_raises_and_never_falls_back(self):
        import tasks
        write(self.gates("pr.toml"), "")
        with self.assertRaises(tasks.Usage) as cm:
            self.load(gate_file=os.path.join(self.e.root, "nope.toml"))
        self.assertIn("nope.toml", str(cm.exception))

    def test_folder_beats_machine(self):
        write(self.gates("pr.toml"), '[checks]\nmax_fix_rounds = 5\n')
        p = self.folder_toml('[checks]\nmax_fix_rounds = 1\n')
        settings, source, path = self.load()
        self.assertEqual((settings["checks"]["max_fix_rounds"], source, path), (1, "folder", p))

    def test_parse_duration(self):
        import tasks
        self.assertEqual([tasks.parse_duration(d) for d in ("5m", "15m", "1h", "1d", "90s")],
                         [300, 900, 3600, 86400, 90])
        for bad in ("", "5", "m", "1w", "-5m", "1.5h", 5, None):
            with self.subTest(bad=bad):
                with self.assertRaises(tasks.Usage):
                    tasks.parse_duration(bad)

    def test_folder_no_checks_blocks_empty_rollup_after_five_minutes(self):
        self.folder_toml('[timing]\nno_checks = "5m"\n')
        self.prs({1: []})
        four = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=4)
        self.set_sidecar(1, head_seen_at=four.strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertEqual(self.watch("--once")["event"], "pending")
        six = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=6)
        self.set_sidecar(1, head_seen_at=six.strftime("%Y-%m-%dT%H:%M:%SZ"))
        out = self.watch("--once")
        self.assertEqual(out["event"], "no_checks")
        self.assertIn("5m", out["say"])
        self.assertEqual(self.task(1).get("status"), "blocked")

    def test_bad_pr_toml_stops_the_watch_naming_the_key(self):
        self.folder_toml('[timing]\nno_checks = "soon"\n')
        self.prs({1: []})
        code, out, err = self.e.hsk("watch", self.tasks, "--once")
        self.assertNotEqual(code, 0)
        self.assertIn("[timing] no_checks", err)


class ChecksPolicy(WatchCase):
    """pr.toml's [checks] require and on_fail, [approval] cleared_by_push and [timing] stage ceilings."""

    failing = ApprovalGuard.failing
    agent_starts = ApprovalGuard.agent_starts

    def setUp(self):
        super().setUp()
        self.e.env.update(HSK_POLL="0.01", HSK_START_SECONDS="0.3")
        self.tasksfile([waiting(1)])
        self.gates = os.path.join(self.xdg, "herdr-spec-kit", "gates")

    def toml(self, text):
        write(os.path.join(self.gates, "pr.toml"), text)

    def seen(self, minutes):
        at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)
        self.set_sidecar(1, head_seen_at=at.strftime("%Y-%m-%dT%H:%M:%SZ"))

    def test_cleared_by_push_false_lets_an_approved_pr_fail_plainly(self):
        self.toml('[approval]\ncleared_by_push = false\n')
        self.failing()  # the forge says a push dismisses approvals
        self.assertEqual(self.watch("--once")["event"], "checks_failed")

    def test_cleared_by_push_true_asks_even_when_the_forge_keeps_approvals(self):
        self.toml('[approval]\ncleared_by_push = true\n')
        self.failing(rules={"branchProtectionRule": {"dismissesStaleReviews": False}, "rules": []})
        out = self.watch("--once")
        self.assertEqual((out["event"], out["kind"]), ("ask", "push_clears_approval"))

    def test_on_fail_ask_asks_once_and_fix_needs_yes(self):
        self.toml('[checks]\non_fail = "ask"\n')
        self.failing(reviewDecision="REVIEW_REQUIRED")
        out = self.watch("--once")
        self.assertEqual((out["event"], out["kind"], out["task"], out["pr"]), ("ask", "checks_failed", "T1", URL % 1))
        self.assertEqual([c["name"] for c in out["failed"]], ["build"])
        self.assertIn("--yes", out["say"])
        self.assertEqual(self.watch("--once")["event"], "pending")  # once per SHA
        code, _, err = self.e.hsk("fix", self.tasks, "T1")
        self.assertEqual(code, 1)
        self.assertIn("on_fail", err)
        self.assertEqual(self.hc_runs(), [])
        self.agent_starts()
        code, out, err = self.e.hsk("fix", self.tasks, "T1", "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["event"], "started")

    def test_none_passes_an_empty_rollup(self):
        self.toml('[checks]\nrequire = "none"\n')
        self.prs({1: []})
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        self.assertEqual(self.task(1).get("status"), "done")

    def test_required_ignores_non_required_and_waits_for_required(self):
        self.toml('[checks]\nrequire = "required"\n')
        self.prs({1: [fake_gh.check_run("build", required=True),
                      fake_gh.check_run("flaky", conclusion="FAILURE")]})
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        self.tasksfile([waiting(1)])
        self.set_sidecar(1, stage="checks", handled_shas=[])
        self.prs({1: [fake_gh.check_run("flaky")]})
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertEqual(self.task(1).get("status"), "waiting")
        self.seen(20)
        self.assertEqual(self.watch("--once")["event"], "no_checks")

    def test_required_on_a_commit_rollup_selects_everything(self):
        ctx = [{"type": "CheckRun", "name": "a", "status": "COMPLETED", "conclusion": "FAILURE", "required": None}]
        self.assertEqual(watch.evaluate(ctx, "required")["result"], "failed")

    def test_named_list_waits_for_a_missing_name_then_blocks(self):
        self.toml('[checks]\nrequire = ["build", "e2e"]\n[timing]\nno_checks = "5m"\n')
        self.prs({1: [fake_gh.check_run("build")]})
        self.seen(4)
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertIn("e2e", self.sidecar(1)["summary"])
        self.seen(6)
        out = self.watch("--once")
        self.assertEqual((out["event"], out["missing"]), ("no_checks", ["e2e"]))
        self.assertIn("e2e", out["say"])
        self.assertEqual(self.task(1).get("status"), "blocked")

    def test_all_with_an_empty_list_blocks(self):
        self.toml('[checks]\nrequire = "all"\n')
        self.prs({1: []})
        self.seen(20)
        self.assertEqual(self.watch("--once")["event"], "no_checks")

    def test_timing_scales_the_ceiling(self):
        import tasks
        hour, five = watch.ceiling(tasks.parse_duration("1h")), watch.ceiling(tasks.parse_duration("5m"))
        self.assertGreater(hour, five)
        for c in (hour, five, watch.ceiling(1), watch.ceiling(86400)):
            self.assertTrue(30 <= c <= 900, c)
        self.assertEqual(watch.ceiling(3600, floor=3.0), watch.ceiling(3600) / 10)  # HSK_WATCH_POLL scales it
        settings = {"timing": {"checks": 300, "approval": 3600, "queue": 1800, "main_ci": 1800}}
        self.assertEqual(watch.stage_ceiling(settings, "checks"), watch.ceiling(300))
        self.assertEqual(watch.stage_ceiling(settings, "done"), watch.ceiling(3600))


class Ready(WatchCase):
    """`ready`: a done task's PR with green checks on its head and approval satisfied, once per head SHA."""

    def setUp(self):
        super().setUp()
        self.gates = os.path.join(self.xdg, "herdr-spec-kit", "gates")

    def toml(self, text):
        write(os.path.join(self.gates, "pr.toml"), text)

    def records(self, *ns, **over):
        rec = dict(contexts=self.green(), reviewDecision="APPROVED")
        rec.update(over)
        self.pr_records({n: rec for n in ns})

    def ready(self, n, sha=SHA, policy="never"):
        return {"event": "ready", "task": "T%d" % n, "pr": URL % n, "sha": sha, "effective_merge": policy}

    def test_forge_waits_for_approval(self):
        self.tasksfile([waiting(1, "done")])
        self.records(1, reviewDecision="REVIEW_REQUIRED")
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["pr"], out["sha"], out["review_decision"]),
                         ("awaiting_approval", "T1", URL % 1, SHA, "REVIEW_REQUIRED"))
        self.assertEqual(out["say"], 'PR #1 waits for approval on `aaaaaaa`: its checks passed, and [approval] '
                                     'require = "forge" needs an approving review on the forge (now: review '
                                     'required).')
        self.assertEqual(self.sidecar(1)["awaiting_approval_sha"], SHA)
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertNotIn("ready_notified_sha", self.sidecar(1))
        self.records(1, reviewDecision=None, latestReviews=[fake_gh.review("ana"),
                                                            fake_gh.review("bo", "CHANGES_REQUESTED")])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.records(1, reviewDecision=None, latestReviews=[fake_gh.review("ana")])
        self.assertEqual(self.watch("--once"), self.ready(1))

    def test_forge_is_the_default_and_none_skips_the_wait(self):
        self.tasksfile([waiting(1, "done")])
        self.records(1, reviewDecision=None)
        self.assertEqual(self.watch("--once")["event"], "awaiting_approval")
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.toml('[approval]\nrequire = "none"\n')
        self.assertEqual(self.watch("--once"), self.ready(1))

    def test_red_or_pending_checks_are_not_ready(self):
        self.tasksfile([waiting(1, "done")])
        self.records(1, contexts=[fake_gh.check_run("build", "IN_PROGRESS", None)])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.records(1, contexts=[])
        self.assertEqual(self.watch("--once")["event"], "pending")

    def test_never_notifies_once_per_sha_and_still_reports_merged(self):
        self.tasksfile([waiting(1, "done")])
        self.records(1)
        self.assertEqual(self.watch("--once"), self.ready(1))
        self.assertEqual(self.sidecar(1)["ready_notified_sha"], SHA)
        self.assertIn(("T1", "ready", "never"),
                      [(e.get("task"), e.get("event"), e.get("effective_merge")) for e in self.events()])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.records(1, state="MERGED", mergedAt=MERGED_AT, mergeCommit={"oid": MERGE_SHA})
        self.assertEqual(self.watch("--once"),
                         {"event": "merged", "task": "T1", "pr": URL % 1, "merge_sha": MERGE_SHA})

    def test_a_new_head_gets_a_new_ready(self):
        self.tasksfile([waiting(1, "done")])
        self.records(1)
        self.assertEqual(self.watch("--once"), self.ready(1))
        import tasks
        tf = tasks.TasksFile(self.tasks)
        watch.mark_kit_push(tf, tf.task("T1"))
        self.records(1, headRefOid=NEW_SHA)
        self.assertEqual(self.watch("--once"), self.ready(1, NEW_SHA))
        self.assertEqual(self.watch("--once")["event"], "pending")

    def test_effective_merge_is_clamped_by_pr_toml(self):
        self.tasksfile([waiting(1, "done") + " · merge auto", waiting(2, "done")])
        self.toml('[merge]\npolicy = "ask"\n')
        self.records(1)
        self.assertEqual(self.watch("--once"), self.ready(1, policy="ask"))
        self.toml('[merge]\npolicy = "auto"\n')
        self.records(2)
        self.assertEqual(self.watch("--once"), self.ready(2))  # omitted line: never, whatever pr.toml says

    def test_two_prs_ready_in_one_poll_are_both_reported(self):
        self.tasksfile([waiting(1, "done"), waiting(2, "done")])
        self.records(1, 2)
        first = self.watch("--once")
        self.assertEqual(first, self.ready(1))
        self.assertNotIn("ready_notified_sha", self.sidecar(2))
        self.assertEqual(self.watch("--once"), self.ready(2))
        self.assertEqual(self.sidecar(2)["ready_notified_sha"], SHA)
        self.assertEqual(self.watch("--once")["event"], "pending")


class OutsideTheKit(WatchCase):
    def test_outside_enqueue_is_recorded_once_instead_of_ready(self):
        self.tasksfile([waiting(1, "done")])
        self.pr_records({1: {"contexts": [fake_gh.check_run("ci")], "reviewDecision": "APPROVED",
                             "mergeQueueEntry": {"state": "QUEUED", "position": 1, "estimatedTimeToMerge": None}}})
        self.assertEqual(self.watch("--once")["event"], "enqueued")
        self.assertEqual(self.sidecar(1)["stage"], "queued")
        self.assertEqual(self.watch("--once")["event"], "pending")

    def test_second_watch_leaves_the_first_alone(self):
        import fcntl
        self.tasksfile([waiting(1)])
        folder = os.path.join(self.e.state, "herdr-spec-kit", "runs", "p")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "watch.lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.watch(), {"event": "already_watching"})

    def test_on_ready_runs_again_on_demand(self):
        self.tasksfile([waiting(1, "done")])
        self.pr_records({1: {}})
        mark = os.path.join(self.e.root, "ran")
        write(os.path.join(self.xdg, "herdr-spec-kit", "gates", "pr.toml"), '[hooks]\non_ready = "echo {task} >> %s"\n' % mark)
        for _ in range(2):
            code, out, err = self.e.hsk("on-ready", self.tasks, "T1")
            self.assertEqual(code, 0, err)
            self.assertEqual(out["event"], "on_ready")
        self.assertEqual(read_lines(mark), ["T1", "T1"])
        self.assertEqual(self.sidecar(1)["on_ready_sha"], out["sha"])


class CardReady(WatchCase):
    """The `ready` event's effective_merge is capped by the check card and the trial."""

    records, ready = Ready.records, Ready.ready

    def check_line(self, advice, extra=""):
        kb = os.path.join(self.e.root, "kb")
        write(os.path.join(kb, "checks", "c.md"),
              "---\ntype: check\nstatus: approved\nrun: c.sh\nmerge_advice: %s\n---\n" % advice)
        self.e.env["HSK_CONFIG_JSON"] = json.dumps({"kb": {"dir": kb}})
        self.tasksfile([waiting(1, "done") + " · merge auto · verify check:c" + extra])
        self.records(1)

    def test_card_that_says_ask_caps_ready(self):
        self.check_line("ask", " · trial fail")
        self.assertEqual(self.watch("--once"),
                         dict(self.ready(1, policy="ask"), merge_reason="check card c says ask"))
        self.assertEqual([e["effective_merge"] for e in self.events() if e.get("event") == "ready"], ["ask"])

    def test_trial_pass_caps_ready(self):
        self.check_line("auto", " · trial pass")
        self.assertEqual(self.watch("--once"), dict(
            self.ready(1, policy="ask"), merge_reason="check passes before the change, proves nothing"))

    def test_trial_fail_leaves_auto(self):
        self.check_line("auto", " · trial fail")
        self.assertEqual(self.watch("--once"), self.ready(1, policy="auto"))


class Trial(WatchCase):
    """The first `ready` of a `verify check:` task runs the card once with --phase before."""

    records, ready, toml = Ready.records, Ready.ready, Ready.toml
    PROVES_NOTHING = "check passes before the change, proves nothing"

    def setUp(self):
        super().setUp()
        self.gates = os.path.join(self.xdg, "herdr-spec-kit", "gates")

    def done(self, verify="check:c", merge="auto", **card):
        self.kb = check_card(self, **card)
        self.tasksfile([waiting(1, "done") + " · merge %s · verify %s" % (merge, verify)])
        self.records(1)

    def runs(self):
        return read_lines(os.path.join(self.kb, "checks", "ran"))

    def history(self):
        return [json.loads(x) for x in read_lines(os.path.join(self.kb, "history.jsonl"))]

    def logged(self, name):
        return [{k: v for k, v in e.items() if k not in ("time", "task", "by", "event")}
                for e in self.events() if e.get("event") == name]

    def assert_trial(self, result, reason, policy, merge_reason=None):
        expected = self.ready(1, policy=policy)
        if merge_reason:
            expected["merge_reason"] = merge_reason
        self.assertEqual(self.watch("--once"), expected)
        self.assertEqual(self.task(1).get("trial"), result)
        self.assertEqual(self.logged("trial"), [{"result": result, "reason": reason}])
        names = [e.get("event") for e in self.events()]
        self.assertLess(names.index("trial"), names.index("ready"))
        self.assertEqual(self.logged("ready")[0].get("merge_reason"), merge_reason)

    def test_fail_leaves_the_policy_and_runs_once(self):
        self.done(exit_code=1)
        self.assert_trial("fail", None, "auto")
        self.records(1, headRefOid="b" * 40)
        self.set_sidecar(1, expect_new_head=True)
        self.watch("--once")
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertEqual(self.sidecar(1)["ready_notified_sha"], "b" * 40)
        self.assertEqual(self.runs(), ["before"])
        self.assertEqual([(h["phase"], h["result"]) for h in self.history()], [("before", "fail")])

    def test_pass_caps_auto_to_ask(self):
        self.done(exit_code=0)
        self.assert_trial("pass", self.PROVES_NOTHING, "ask", self.PROVES_NOTHING)
        self.assertIsNone(self.task(1).get("verified"))

    def test_unknown_caps_to_ask(self):
        self.done(exit_code=75)
        self.assert_trial("unknown", "cannot evaluate", "ask", "cannot evaluate")

    def test_refused_is_unknown_with_the_why(self):
        self.done(status="draft")
        why = "card c is draft, not approved"
        self.assert_trial("unknown", why, "ask", why)
        self.assertEqual((self.runs(), self.history()), ([], []))

    def test_a_usage_error_is_unknown_with_its_message(self):
        self.done(verify="check:c 'open")
        out = self.watch("--once")
        self.assertEqual((out["effective_merge"], self.task(1).get("trial")), ("ask", "unknown"))
        self.assertIn("bad verify check", self.logged("trial")[0]["reason"])

    def test_no_reason_when_nothing_was_lowered(self):
        self.done(merge="ask", exit_code=0)
        self.assert_trial("pass", self.PROVES_NOTHING, "ask")

    def test_verify_cmd_gets_no_trial(self):
        self.done(verify="cmd:false")
        self.assertEqual(self.watch("--once"), self.ready(1, policy="auto"))
        self.assertIsNone(self.task(1).get("trial"))
        self.assertEqual(self.logged("trial"), [])

    def test_merged_before_ready_gets_no_trial(self):
        self.done()
        self.records(1, state="MERGED")
        self.assertEqual(self.watch("--once")["event"], "merged")
        self.assertIsNone(self.task(1).get("trial"))
        self.assertEqual((self.runs(), self.history(), self.logged("trial")), ([], [], []))


class MainCi(WatchCase):
    """after_merge main_ci: `merged` waits for green checks on the merge commit."""

    DEP = "needs T1@merged · repo . · tier haiku · gate pr · status pending"

    def setUp(self):
        super().setUp()
        self.gates = os.path.join(self.xdg, "herdr-spec-kit", "gates")

    def toml(self, text):
        write(os.path.join(self.gates, "pr.toml"), text)

    def merged_pr(self, commit=None):
        state = {"prs": {URL % 1: fake_gh.pr(URL % 1, state="MERGED", mergedAt=MERGED_AT,
                                             mergeCommit={"oid": MERGE_SHA}, contexts=self.green())}}
        if commit is not None:
            state["commits"] = {MERGE_SHA: commit}
        write(self.gh_state, json.dumps(state))

    def next_state(self):
        return Merges.next_state(self)

    def merge_seen(self, minutes):
        at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)
        self.set_sidecar(1, merge_seen_at=at.strftime("%Y-%m-%dT%H:%M:%SZ"))

    def assert_held(self):
        t = self.task(1)
        self.assertIsNone(t.get("merged"))
        self.assertEqual(t.get("merge_sha"), MERGE_SHA)
        w = self.sidecar(1)
        self.assertEqual(w["stage"], "main_ci")
        self.assertTrue(w["merge_seen_at"])

    def test_merged_while_waiting_becomes_done_then_completes(self):
        self.tasksfile([waiting(1) + " · after_merge main_ci"])
        self.merged_pr([])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assert_held()
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertEqual([(l["task"], l["result"]) for l in self.ledger()], [("T1", "pass")])
        self.assertEqual(self.next_state()["state"], "wait")
        self.merged_pr(self.green())
        self.assertEqual(self.watch("--once"), {"event": "main_passed", "task": "T1", "sha": MERGE_SHA})
        self.assertEqual(self.next_state()["state"], "complete")
        self.assertEqual(len(self.ledger()), 1)  # no second cost line

    def test_task_line_holds_merged_until_green(self):
        self.tasksfile([waiting(1, "done") + " · after_merge main_ci", self.DEP])
        self.merged_pr([fake_gh.check_run("build", "IN_PROGRESS", None)])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assert_held()
        self.assertEqual(self.next_state()["state"], "wait")
        self.assertEqual(self.watch("--once")["event"], "pending")  # still held, no second merge record
        self.merged_pr(self.green())
        self.assertEqual(self.watch("--once"), {"event": "main_passed", "task": "T1", "sha": MERGE_SHA})
        t = self.task(1)
        self.assertTrue(t.get("merged"))
        self.assertEqual(self.sidecar(1)["stage"], "merged")
        nxt = self.next_state()
        self.assertEqual((nxt["state"], nxt["task"]["id"]), ("ready", "T2"))
        self.assertEqual(self.watch("--once"), {"event": "none"})
        self.assertIn(("T1", "merged", "main_ci"),
                      [(e.get("task"), e.get("stage"), e.get("was")) for e in self.events()])

    def test_empty_rollup_blocks_with_no_checks_after_the_timer(self):
        self.toml('[timing]\nno_checks = "5m"\n')
        self.tasksfile([waiting(1, "done") + " · after_merge main_ci"])
        self.merged_pr([])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.merge_seen(4)
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.merge_seen(6)
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["stage"], out["sha"]),
                         ("no_checks", "T1", "main_ci", MERGE_SHA))
        self.assertTrue(out["say"])
        t = self.task(1)
        self.assertEqual(t.get("status"), "blocked")
        self.assertIsNone(t.get("merged"))

    def test_require_none_passes_an_empty_rollup(self):
        self.toml('[checks]\nrequire = "none"\n')
        self.tasksfile([waiting(1, "done") + " · after_merge main_ci"])
        self.merged_pr([])
        self.assertEqual(self.watch("--once")["event"], "main_passed")
        self.assertTrue(self.task(1).get("merged"))

    def test_red_rollup_blocks_with_main_failed(self):
        self.tasksfile([waiting(1, "done") + " · after_merge main_ci", self.DEP])
        self.merged_pr([fake_gh.check_run("build", conclusion="FAILURE", url=FAIL_URL), fake_gh.status_context("ci/lint")])
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["sha"]), ("main_failed", "T1", MERGE_SHA))
        self.assertEqual(out["failed"], [{"name": "build", "url": FAIL_URL}])
        t = self.task(1)
        self.assertEqual(t.get("status"), "blocked")
        self.assertIsNone(t.get("merged"))
        self.assertNotEqual(self.next_state().get("state"), "ready")
        self.assertIn(("T1", "blocked", "main_failed"),
                      [(e.get("task"), e.get("status"), e.get("why")) for e in self.events()])

    def test_pr_toml_after_merge_alone_holds_merged(self):
        self.toml('[merge]\nafter_merge = "main_ci"\n')
        self.tasksfile([waiting(1, "done"), self.DEP])
        self.merged_pr([])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assert_held()
        self.assertEqual(self.next_state()["state"], "wait")
        self.merged_pr(self.green())
        self.assertEqual(self.watch("--once")["event"], "main_passed")
        self.assertEqual(self.next_state()["task"]["id"], "T2")
        self.merged_pr([fake_gh.check_run("build", conclusion="FAILURE")])
        self.tasksfile([waiting(1, "done"), self.DEP])
        self.set_sidecar(1, stage="done")
        self.assertEqual(self.watch("--once")["event"], "main_failed")


class BotReviewsAndFeedback(WatchCase):
    """[approval] bots, [timing] bot_review, [approval] feedback, [approval.rerequest], [hooks] and fail-closed."""

    def setUp(self):
        super().setUp()
        self.gates = os.path.join(self.xdg, "herdr-spec-kit", "gates")

    def toml(self, text):
        write(os.path.join(self.gates, "pr.toml"), text)

    def state(self, pr_over=None, threads=None):
        rec = dict(contexts=self.green(), headRefName="p/T1", headRefOid=SHA)
        rec.update(pr_over or {})
        s = {"prs": {URL % 1: fake_gh.pr(URL % 1, **rec)}}
        if threads is not None:
            s["threads"] = {URL % 1: threads}
        write(self.gh_state, json.dumps(s))

    def bot_seen(self, minutes):
        at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)
        self.set_sidecar(1, bot_seen_at=at.strftime("%Y-%m-%dT%H:%M:%SZ"))

    def test_bot_pending_then_clean_reaches_ready_at_zero_tokens(self):
        self.toml('[approval]\nrequire = "none"\nbots = ["review-bot"]\nfeedback = "all"\n')
        self.tasksfile([waiting(1)])
        # A review on an older commit SHA does not count for the current head.
        old_sha = "0" * 40
        self.state(pr_over={"reviews": [fake_gh.review("review-bot", "COMMENTED", bot=True, commit=old_sha)]})
        out = self.watch("--once")
        self.assertEqual(out["event"], "pending")
        self.assertIn("waiting for review-bot", out["tasks"][0]["summary"])
        self.assertEqual(self.sidecar(1)["stage"], "bot_review")
        self.assertEqual(self.task(1).get("status"), "waiting")
        self.assertEqual(self.hc_runs(), [])
        self.assertIn(("T1", "bot_review", "checks"),
                      [(e.get("task"), e.get("stage"), e.get("was")) for e in self.events()])
        # Late bot review arrives on the current head SHA -> checks_passed, then ready.
        self.state(pr_over={"reviews": [fake_gh.review("review-bot", "COMMENTED", bot=True, commit=old_sha),
                                        fake_gh.review("review-bot[bot]", "COMMENTED", bot=True, commit=SHA)]})
        self.assertEqual(self.watch("--once"), {"event": "checks_passed", "task": "T1", "pr": URL % 1})
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertEqual(self.watch("--once"),
                         {"event": "ready", "task": "T1", "pr": URL % 1, "sha": SHA, "effective_merge": "never"})
        self.assertEqual(self.hc_runs(), [])

    def test_bot_never_reviews_expires_with_bot_timeout(self):
        self.toml('[approval]\nbots = ["review-bot"]\n[timing]\nbot_review = "10m"\n')
        self.tasksfile([waiting(1)])
        self.state()
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.bot_seen(9)
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.bot_seen(11)
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["pr"], out["sha"], out["bots"]),
                         ("bot_timeout", "T1", URL % 1, SHA, ["review-bot"]))
        self.assertIn("review-bot", out["say"])
        self.assertIn("10m", out["say"])
        self.assertEqual(self.task(1).get("status"), "blocked")
        self.assertIn(("T1", "blocked", "bot_timeout"),
                      [(e.get("task"), e.get("status"), e.get("why")) for e in self.events()])
        self.assertEqual(self.hc_runs(), [])

    def test_feedback_scope_filters_bots_and_humans(self):
        bot_th = fake_gh.thread("review-bot", "null check missing", path="x.py", line=12, bot=True)
        hum_th = fake_gh.thread("alice", "rename this", path="y.py", line=4, bot=False)
        bot_rev = fake_gh.review("review-bot", "COMMENTED", bot=True, commit=SHA)
        # feedback = "none": ignores both.
        self.toml('[approval]\nbots = ["review-bot"]\nfeedback = "none"\n')
        self.tasksfile([waiting(1)])
        self.state(pr_over={"reviews": [bot_rev]}, threads=[bot_th, hum_th])
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        # feedback = "bots": emits only the bot thread.
        self.toml('[approval]\nbots = ["review-bot"]\nfeedback = "bots"\n')
        self.tasksfile([waiting(1)])
        self.set_sidecar(1, stage="checks", handled_shas=[])
        out = self.watch("--once")
        self.assertEqual(out["event"], "feedback_found")
        self.assertEqual([t["author"] for t in out["threads"]], ["review-bot"])
        # feedback = "humans": emits only the human thread.
        self.toml('[approval]\nbots = ["review-bot"]\nfeedback = "humans"\n')
        self.tasksfile([waiting(1)])
        self.set_sidecar(1, stage="checks", handled_shas=[])
        out = self.watch("--once")
        self.assertEqual(out["event"], "feedback_found")
        self.assertEqual([t["author"] for t in out["threads"]], ["alice"])
        # Bot CHANGES_REQUESTED review body without inline threads also triggers feedback_found.
        self.toml('[approval]\nbots = ["review-bot"]\nfeedback = "all"\n')
        self.tasksfile([waiting(1)])
        self.set_sidecar(1, stage="checks", handled_shas=[])
        self.state(pr_over={"reviews": [fake_gh.review("review-bot", "CHANGES_REQUESTED", bot=True, commit=SHA,
                                                       body="split this module", url=URL % 1 + "#r9")]}, threads=[])
        out = self.watch("--once")
        self.assertEqual((out["event"], out["threads"]), ("feedback_found", []))
        self.assertEqual(out["reviews"], [{"author": "review-bot", "bot": True, "body": "split this module",
                                           "url": URL % 1 + "#r9"}])

    def test_feedback_under_on_fail_ask_emits_ask_once(self):
        self.toml('[checks]\non_fail = "ask"\n[approval]\nfeedback = "humans"\n')
        self.tasksfile([waiting(1)])
        self.state(threads=[fake_gh.thread("alice", "please add test", path="t.py", line=8)])
        out = self.watch("--once")
        self.assertEqual((out["event"], out["kind"], out["task"]), ("ask", "feedback_found", "T1"))
        self.assertEqual(len(out["threads"]), 1)
        self.assertIn("--yes", out["say"])
        self.assertEqual(self.watch("--once")["event"], "pending")

    def test_rerequest_runs_once_per_new_head(self):
        marker = os.path.join(self.e.root, "rereq.log")
        self.toml('[approval]\nbots = ["review-bot"]\n[approval.rerequest."review-bot"]\n'
                  'cmd = "printf \'%%s %%s\\n\' {pr} {head_sha} >> %s"\n' % marker)
        self.tasksfile([waiting(1)])
        self.state()
        # Initial head (no fix round yet): does not run rerequest.
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertFalse(os.path.exists(marker))
        # Simulate a kit fix push to NEW_SHA.
        import tasks
        tf = tasks.TasksFile(self.tasks)
        self.set_sidecar(1, fix_rounds=1)
        watch.mark_kit_push(tf, tf.task("T1"))
        self.state(pr_over={"headRefOid": NEW_SHA})
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertEqual(self.watch("--once")["event"], "pending")
        with open(marker) as f:
            self.assertEqual(f.read().splitlines(), ["%s %s" % (URL % 1, NEW_SHA)])

    def test_on_ready_runs_once_per_head(self):
        marker = os.path.join(self.e.root, "ready.log")
        self.toml('[approval]\nrequire = "none"\n[hooks]\n'
                  'on_ready = "printf \'%%s %%s %%s\\n\' {task} {pr} {head_sha} >> %s"\n' % marker)
        self.tasksfile([waiting(1, "done")])
        self.state()
        out = self.watch("--once")
        self.assertEqual((out["event"], out["sha"]), ("ready", SHA))
        self.assertEqual(self.watch("--once")["event"], "pending")  # not again on the same head
        import tasks
        tf = tasks.TasksFile(self.tasks)
        watch.mark_kit_push(tf, tf.task("T1"))
        self.state(pr_over={"headRefOid": NEW_SHA})
        out = self.watch("--once")
        self.assertEqual((out["event"], out["sha"]), ("ready", NEW_SHA))
        with open(marker) as f:
            self.assertEqual(f.read().splitlines(), ["T1 %s %s" % (URL % 1, SHA), "T1 %s %s" % (URL % 1, NEW_SHA)])
        self.assertEqual(self.sidecar(1)["on_ready_sha"], NEW_SHA)

    def test_a_failing_on_ready_is_an_event_and_does_not_block(self):
        self.toml('[approval]\nrequire = "none"\n[hooks]\non_ready = "echo boom >&2; exit 2"\n')
        self.tasksfile([waiting(1, "done")])
        self.state()
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["sha"], out["why"]),
                         ("on_ready_failed", "T1", SHA, "exit 2: boom"))
        self.assertEqual(out["say"], "PR #1's [hooks] on_ready failed on `aaaaaaa`: exit 2: boom. The watch goes on; "
                                     "check the hook.")
        self.assertEqual(self.watch("--once")["event"], "ready")  # the hook is not re-run on the same head
        self.assertEqual(self.task(1).get("status"), "done")
        self.assertIn(("T1", "on_ready_failed"), [(e.get("task"), e.get("event")) for e in self.events()])

    def test_on_ready_stops_when_the_head_moves(self):
        moved = os.path.join(self.e.root, "moved.json")
        rec = dict(contexts=self.green(), headRefName="p/T1", headRefOid=NEW_SHA)
        write(moved, json.dumps({"prs": {URL % 1: fake_gh.pr(URL % 1, **rec)}}))
        # The hook's own gate pushes a new head, then would run on for 30 s.
        self.toml('[approval]\nrequire = "none"\n[hooks]\non_ready = "cp %s %s; sleep 30"\n'
                  % (moved, self.gh_state))
        self.tasksfile([waiting(1, "done")])
        self.state()
        import time
        began = time.monotonic()
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertLess(time.monotonic() - began, 15)
        self.assertIn(("T1", "on_ready_stopped", SHA),
                      [(e.get("task"), e.get("event"), e.get("sha")) for e in self.events()])
        self.assertNotIn("ready_notified_sha", self.sidecar(1))
        # The kit did not push the new head: the watcher says so, as for any foreign push.
        self.assertEqual(self.watch("--once")["event"], "head_moved")

    def test_on_merged_runs_once_and_failure_does_not_block(self):
        marker = os.path.join(self.e.root, "merged.log")
        self.toml('[hooks]\non_merged = "printf \'%%s %%s %%s\\n\' {task} {pr} {merge_sha} >> %s"\n' % marker)
        self.tasksfile([waiting(1, "done")])
        self.state(pr_over={"state": "MERGED", "mergedAt": MERGED_AT, "mergeCommit": {"oid": MERGE_SHA}})
        out = self.watch("--once")
        self.assertEqual(out["event"], "merged")
        with open(marker) as f:
            self.assertEqual(f.read().splitlines(), ["T1 %s %s" % (URL % 1, MERGE_SHA)])
        # A failing on_merged hook logs on_merged_failed without blocking the merge record.
        self.toml('[hooks]\non_merged = "exit 3"\n')
        self.tasksfile([waiting(1, "done")])
        self.set_sidecar(1, stage="done", on_merged_sha=None)
        self.state(pr_over={"state": "MERGED", "mergedAt": MERGED_AT, "mergeCommit": {"oid": MERGE_SHA}})
        self.assertEqual(self.watch("--once")["event"], "merged")
        self.assertTrue(self.task(1).get("merged"))
        self.assertIn(("T1", "on_merged_failed"), [(e.get("task"), e.get("event")) for e in self.events()])

    def test_unreadable_reviews_and_threads_block_fail_closed(self):
        # Unreadable reviews block with why="unreadable_reviews", never pass.
        self.toml('[approval]\nbots = ["review-bot"]\n')
        self.tasksfile([waiting(1)])
        self.state(pr_over={"reviews": "FORBIDDEN"})
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["why"]), ("blocked", "T1", "unreadable_reviews"))
        self.assertEqual(self.task(1).get("status"), "blocked")
        # Unreadable threads block with why="unreadable_threads", never pass.
        self.toml('[approval]\nfeedback = "humans"\n')
        self.tasksfile([waiting(1)])
        self.set_sidecar(1, stage="checks", handled_shas=[])
        self.state(threads="FORBIDDEN")
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["why"]), ("blocked", "T1", "unreadable_threads"))
        self.assertEqual(self.task(1).get("status"), "blocked")


class BotAssessment(WatchCase):
    """[approval] assessment_pattern: bot_assessed once per head, and awaiting_approval."""

    PATTERN = 'assessment_pattern = "Risk:\\\\s*(?P<level>low|medium|high)"\n'

    def setUp(self):
        super().setUp()
        self.gates = os.path.join(self.xdg, "herdr-spec-kit", "gates")

    def toml(self, require="forge", feedback="bots"):
        write(os.path.join(self.gates, "pr.toml"), '[approval]\nrequire = "%s"\nbots = ["review-bot"]\nfeedback = '
              '"%s"\n%s' % (require, feedback, self.PATTERN))

    def state(self, body, state="COMMENTED"):
        rec = dict(contexts=self.green(), headRefName="p/T1", headRefOid=SHA,
                   reviews=[fake_gh.review("review-bot[bot]", state, bot=True, commit=SHA, body=body,
                                           url=URL % 1 + "#r1")])
        write(self.gh_state, json.dumps({"prs": {URL % 1: fake_gh.pr(URL % 1, **rec)}}))

    def test_assessment_reads_the_last_rating(self):
        pattern = r"Risk:\s*(?P<level>low|medium|high)"
        self.assertEqual(watch.assessment("Risk: high\n> was Risk: low", pattern), "low")
        self.assertEqual(watch.assessment("> earlier: Risk: low\nRisk: high", pattern), "high")
        self.assertEqual(watch.assessment("Looks fine.", pattern), "unknown")
        self.assertEqual(watch.assessment("", pattern), "unknown")
        self.assertEqual(watch.assessment("Risk: High", r"(?i)risk:\s*(?P<level>\w+)"), "high")
        self.assertEqual(watch.assessment("Risk: critical", r"Risk:\s*(?P<level>\w+)"), "unknown")

    def test_a_pattern_without_a_level_group_is_refused(self):
        write(os.path.join(self.gates, "pr.toml"), '[approval]\nassessment_pattern = "Risk: (low|high)"\n')
        self.tasksfile([waiting(1)])
        self.state("Risk: low")
        code, out, err = self.e.hsk("watch", self.tasks, "--once")
        self.assertNotEqual(code, 0)
        self.assertIn("[approval] assessment_pattern", err + json.dumps(out))

    def test_low_rating_is_assessed_then_awaits_approval(self):
        self.toml()
        self.tasksfile([waiting(1)])
        self.state("Summary of the change.\n\nRisk: low")
        out = self.watch("--once")
        self.assertEqual((out["event"], out["task"], out["pr"], out["sha"], out["bot"], out["level"]),
                         ("bot_assessed", "T1", URL % 1, SHA, "review-bot[bot]", "low"))
        self.assertEqual(out["say"], "review-bot[bot] rated risk low on `aaaaaaa` (PR #1). Approval is still needed "
                                     "before ready.")
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        out = self.watch("--once")
        self.assertEqual((out["event"], out["sha"]), ("awaiting_approval", SHA))
        self.assertIn("review-bot reviewed it", out["say"])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertEqual([e.get("level") for e in self.events() if e.get("event") == "bot_assessed"], ["low"])
        self.assertEqual(self.hc_runs(), [])

    def test_low_rating_with_require_none_is_ready_without_awaiting(self):
        self.toml(require="none")
        self.tasksfile([waiting(1)])
        self.state("Risk: low")
        out = self.watch("--once")
        self.assertEqual((out["event"], out["level"]), ("bot_assessed", "low"))
        self.assertEqual(out["say"], "review-bot[bot] rated risk low on `aaaaaaa` (PR #1).")
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        self.assertEqual(self.watch("--once")["event"], "ready")
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertNotIn("awaiting_approval", [e.get("event") for e in self.events()])

    def test_high_rating_is_assessed_then_feedback_for_a_fix_round(self):
        self.toml()
        self.tasksfile([waiting(1)])
        self.state("Risk: high. The migration drops a column.")
        out = self.watch("--once")
        self.assertEqual((out["event"], out["level"]), ("bot_assessed", "high"))
        self.assertEqual(out["say"], "review-bot[bot] rated risk high on `aaaaaaa` (PR #1): that counts as review "
                                     "feedback, so a fix round follows.")
        out = self.watch("--once")
        self.assertEqual((out["event"], out["threads"]), ("feedback_found", []))
        self.assertEqual(out["reviews"], [{"author": "review-bot[bot]", "bot": True, "url": URL % 1 + "#r1",
                                           "body": "Risk: high. The migration drops a column.",
                                           "bot_assessment": "high"}])
        w = self.sidecar(1)
        self.assertEqual((w["stage"], w["stage_event"]["event"]), ("fix_needed", "feedback_found"))
        self.assertEqual(self.task(1).get("status"), "waiting")

    def test_medium_on_a_done_task_sends_it_back_to_a_fix_round(self):
        self.toml()
        self.tasksfile([waiting(1, "done")])
        self.state("Risk: medium")
        self.assertEqual(self.watch("--once")["level"], "medium")
        self.assertEqual(self.watch("--once")["event"], "feedback_found")
        self.assertEqual(self.task(1).get("status"), "waiting")

    def test_no_rating_is_unknown_and_said(self):
        self.toml()
        self.tasksfile([waiting(1)])
        self.state("I had a look. Nice work.")
        out = self.watch("--once")
        self.assertEqual((out["event"], out["level"]), ("bot_assessed", "unknown"))
        self.assertEqual(out["say"], "review-bot[bot]'s review on `aaaaaaa` (PR #1) has no risk rating. Check it.")
        self.assertEqual(self.watch("--once")["event"], "checks_passed")

    def test_a_new_head_is_assessed_again(self):
        self.toml(require="none")
        self.tasksfile([waiting(1)])
        self.state("Risk: low")
        self.assertEqual(self.watch("--once")["event"], "bot_assessed")
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        self.assertEqual(self.watch("--once")["event"], "ready")
        import tasks
        tf = tasks.TasksFile(self.tasks)
        watch.mark_kit_push(tf, tf.task("T1"))
        rec = dict(contexts=self.green(), headRefName="p/T1", headRefOid=NEW_SHA,
                   reviews=[fake_gh.review("review-bot[bot]", "COMMENTED", bot=True, commit=NEW_SHA,
                                           body="Risk: low")])
        write(self.gh_state, json.dumps({"prs": {URL % 1: fake_gh.pr(URL % 1, **rec)}}))
        out = self.watch("--once")
        self.assertEqual((out["event"], out["sha"]), ("bot_assessed", NEW_SHA))
        self.assertEqual(self.watch("--once")["event"], "ready")

    def test_without_a_pattern_commented_reviews_are_not_assessed(self):
        write(os.path.join(self.gates, "pr.toml"), '[approval]\nrequire = "none"\nbots = ["review-bot"]\n'
              'feedback = "bots"\n')
        self.tasksfile([waiting(1)])
        self.state("Risk: high")
        self.assertEqual(self.watch("--once")["event"], "checks_passed")
        self.assertEqual(self.watch("--once")["event"], "ready")


if __name__ == "__main__":
    unittest.main()
