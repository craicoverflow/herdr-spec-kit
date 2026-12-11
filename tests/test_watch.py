"""Tests for `hsk watch`, against a fake gh (tests/fake_gh.py) and a fake hc (tests/fake_hc.py).

Run from the repo root: python3 -m unittest tests.test_watch -v
"""

import datetime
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

    def test_duration(self):
        self.assertEqual(watch.duration(None, "15m"), 900)
        self.assertEqual(watch.duration("1h", "15m"), 3600)
        self.assertEqual(watch.duration("90s", "15m"), 90)
        with self.assertRaises(ValueError):
            watch.duration("soon", "15m")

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

    def test_no_checks_timing_from_config(self):
        self.e.config('[timing]\nno_checks = "5m"\n')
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

    def test_conflict_once_per_head(self):
        self.tasksfile([waiting(1)])
        self.pr_records({1: {"mergeStateStatus": "DIRTY", "contexts": []}})
        self.assertEqual(self.watch("--once"), {"event": "conflict", "task": "T1", "pr": URL % 1})
        self.assertEqual(self.task(1).get("status"), "waiting")
        self.assertIn("conflict:" + SHA, self.sidecar(1)["handled_shas"])
        self.assertEqual(self.watch("--once")["event"], "pending")
        self.assertIn(("T1", "conflict"), [(e.get("task"), e.get("event")) for e in self.events()])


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


if __name__ == "__main__":
    unittest.main()
