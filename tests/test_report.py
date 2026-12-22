"""Tests for what a control room reads about a run: the coordinator's terminal and runs/<key>/run.json.

Run from the repo root: python3 -m unittest discover -s tests -v
"""

import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "skills", "run", "scripts"))
import ledger  # noqa: E402
import tasks  # noqa: E402
import test_driver  # noqa: E402  (modules, so their tests are not collected again here)
import test_hsk_run  # noqa: E402
import test_watch  # noqa: E402
from test_hsk import COORD, HSK, Env, entry, write  # noqa: E402

MOD = "herdr-spec-kit-control-room"
LINE = "repo %s · tier haiku · effort low · gate cmd:true · status pending"


class RunMeta(unittest.TestCase):
    setUp = test_hsk_run.Run.setUp
    rules = test_hsk_run.Run.rules
    tasksfile = test_hsk_run.Run.tasksfile
    report = test_hsk_run.Run.report
    handoff = test_hsk_run.Run.handoff
    hsk = test_hsk_run.Run.hsk

    def plan(self):
        path = os.path.join(self.plans, "p-plan.md")
        write(path, "---\nstatus: draft\n---\n\n# Plan\n")
        return path

    def coordinator(self):
        return [r for r in self.e.registry("p") if r["role"] == "coordinator" and not r.get("close")]

    def meta_path(self):
        return os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "run.json")

    def meta(self):
        with open(self.meta_path()) as f:
            return json.load(f)

    def expected(self, spec=None, repos=(".",)):
        return {"tasks_file": self.tasks, "spec": spec,
                "repos": sorted(os.path.normpath(os.path.join(self.spec_dir, r)) for r in repos)}

    def test_coordinator_record_carries_its_terminal(self):
        self.hsk("approve", "plan", self.plan(), env={"HC_TERMINAL_ID": "t42"})
        self.assertEqual([r.get("term") for r in self.coordinator()], ["t42"])

    def test_no_term_key_without_a_terminal(self):
        for value in (None, ""):
            self.hsk("approve", "plan", self.plan(), env={"HC_TERMINAL_ID": value})
        records = self.coordinator()
        self.assertTrue(records)
        for r in records:
            self.assertNotIn("term", r)

    def test_unknown_program_coordinator_has_term_and_open_until(self):
        self.hsk("approve", "plan", self.plan(), env={"HC_TERMINAL_ID": "t42", "CLAUDE_CODE_SESSION_ID": None})
        [r] = self.coordinator()
        self.assertEqual((r["program"], r["term"]), ("unknown", "t42"))
        self.assertIn("until", r)
        self.assertIsNone(r["until"])

    def test_pause_writes_run_json(self):
        self.tasksfile([LINE % "b", LINE % ".", LINE % "b"])
        self.hsk("pause", self.tasks)
        self.assertEqual(self.meta(), self.expected(repos=(".", "b")))

    def test_run_json_names_the_spec_file_when_there_is_one(self):
        spec = os.path.join(self.spec_dir, "specs", "p-spec.md")
        write(spec, "# Spec\n")
        self.tasksfile([LINE % "."])
        self.hsk("pause", self.tasks)
        self.assertEqual(self.meta(), self.expected(spec=spec))

    def test_approve_plan_writes_run_json(self):
        self.tasksfile([LINE % "."])
        self.hsk("approve", "plan", self.plan(), "--tasks")
        self.assertEqual(self.meta(), self.expected())

    def test_approve_plan_without_a_usable_tasks_file_writes_none(self):
        self.hsk("approve", "plan", self.plan())
        self.assertFalse(os.path.exists(self.meta_path()))
        write(self.tasks, "---\nstatus: draft\n---\n\n- [ ] no id here\n")
        self.hsk("approve", "plan", self.plan())
        self.assertFalse(os.path.exists(self.meta_path()))

    def test_unchanged_run_json_is_not_rewritten_and_a_changed_one_is(self):
        self.tasksfile([LINE % "."])
        self.hsk("pause", self.tasks)
        os.utime(self.meta_path(), (1, 1))
        self.hsk("pause", self.tasks)
        self.assertEqual(os.stat(self.meta_path()).st_mtime, 1)
        self.tasksfile([LINE % "b"])
        self.hsk("pause", self.tasks)
        self.assertEqual(self.meta(), self.expected(repos=("b",)))

    def test_dispatch_answer_tick_and_resume_each_write_run_json(self):
        self.tasksfile([LINE % "."])
        self.rules([{"on": "run", "status": "working"}])
        for args, words in ((("dispatch", self.tasks, "T1"), None), (("answer", self.tasks, "T1"), "yes\n"),
                            (("tick", self.tasks), None), (("resume", self.tasks), None)):
            if os.path.exists(self.meta_path()):
                os.unlink(self.meta_path())
            self.hsk(*args, stdin=words)
            self.assertTrue(os.path.exists(self.meta_path()), args[0])

    def test_a_run_json_that_cannot_be_written_does_not_break_the_command(self):
        self.tasksfile([LINE % "."])
        os.makedirs(self.meta_path())
        self.assertEqual(self.hsk("pause", self.tasks), {"ok": True, "paused": True})

    def test_record_run_starts_no_subprocess(self):
        self.tasksfile([LINE % "."])
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.e.state}), \
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError("subprocess")):
            ledger.record_run(tasks.TasksFile(self.tasks))
            self.assertEqual(ledger.read_run_meta("p"), self.expected())
            self.assertIsNone(ledger.read_run_meta("other"))


PR = "https://github.com/o/r/pull/87"
RUNNING_HERE = ("repo . · tier haiku · effort low · gate cmd:true · status running · term f1 · owner t0"
                " · attempts haiku:low")
RUN_KEYS = {"supports", "key", "title", "tasks_file", "spec", "paused", "pause_why", "cost", "coordinator", "live",
            "changed_at", "finished_at", "review_models", "review_models_error"}
GROUP_KEYS = {"worker", "worktree", "branch", "pr", "pr_number", "pr_state"}
TASK_KEYS = {"brief", "handoff", "id", "title", "summary", "tier", "effort", "status", "worker", "needs", "pr", "pr_number", "pr_state", "merge",
             "merged", "verified", "term", "started", "ctx_pct", "cost", "waiting_on", "triage", "attempts",
             "last_handoff_line", "criteria", "review"}
ATTEMPT_KEYS = {"tier", "effort", "result", "cost", "started", "ended", "triage"}
SESSION = "99999999-2222-3333-4444-555555555555"


class ModInstall(unittest.TestCase):
    """hsk mod install, and hsk coordinator's re-point, in a temp HOME."""

    def setUp(self):
        self.e = Env(self)
        self.e.env["HOME"] = self.e.root
        home = os.path.join(self.e.root, ".config", "herdr-app")
        self.mods = os.path.join(home, "mods")
        self.link = os.path.join(self.mods, MOD)
        self.kit_json = os.path.join(home, "data", MOD, "kit.json")
        self.target = os.path.join(os.path.dirname(HERE), "mods", MOD)

    def install(self):
        code, data, err = self.e.hsk("mod", "install")
        self.assertEqual(code, 0, err)
        return data

    def stale_link(self):
        old = os.path.join(self.e.root, "old-kit")
        os.makedirs(old)
        os.makedirs(self.mods)
        os.symlink(old, self.link)

    def coordinator(self):
        code, data, err = self.e.hsk("coordinator")
        self.assertEqual((code, err), (0, ""))
        return data

    def assert_installed(self):
        self.assertEqual(os.readlink(self.link), self.target)
        with open(self.kit_json) as f:
            self.assertEqual(json.load(f), {"python": sys.executable, "hsk": HSK})
        self.assertEqual(os.listdir(self.mods), [MOD])

    def test_install_creates_the_link_and_kit_json(self):
        self.assertEqual(self.install(), {"ok": True, "changed": True, "link": self.link, "target": self.target})
        self.assert_installed()
        self.assertTrue(os.path.isfile(os.path.join(self.link, "main.js")))

    def test_a_second_install_changes_nothing(self):
        self.install()
        os.utime(self.kit_json, (1, 1))
        self.assertIs(self.install()["changed"], False)
        self.assertEqual(os.stat(self.kit_json).st_mtime, 1)

    def test_a_different_kit_json_is_rewritten(self):
        self.install()
        write(self.kit_json, "{}")
        self.assertIs(self.install()["changed"], True)
        self.assert_installed()

    def test_install_re_points_a_link_to_another_folder(self):
        self.stale_link()
        self.assertIs(self.install()["changed"], True)
        self.assert_installed()

    def test_coordinator_re_points_and_prints_only_its_line(self):
        line = self.coordinator()
        self.stale_link()
        self.assertEqual(self.coordinator(), line)
        self.assert_installed()

    def test_coordinator_creates_no_missing_link(self):
        self.coordinator()
        self.assertFalse(os.path.exists(os.path.join(self.e.root, ".config")))

    def sync(self):
        code, data, err = self.e.hsk("mod", "sync")
        self.assertEqual((code, data, err), (0, None, ""))

    def test_sync_leaves_a_machine_without_the_app_alone(self):
        self.sync()
        self.assertFalse(os.path.exists(os.path.join(self.e.root, ".config")))

    def test_sync_installs_where_the_app_is_then_changes_nothing(self):
        os.makedirs(os.path.dirname(self.mods))
        self.sync()
        self.assert_installed()
        os.utime(self.kit_json, (1, 1))
        self.sync()
        self.assertEqual(os.stat(self.kit_json).st_mtime, 1)

    def test_sync_updates_a_link_left_by_an_older_plugin_version(self):
        self.stale_link()
        self.sync()
        self.assert_installed()

    def test_sync_is_silent_about_a_real_folder_and_leaves_it(self):
        mine = os.path.join(self.link, "main.js")
        write(mine, "mine")
        self.sync()
        with open(mine) as f:
            self.assertEqual(f.read(), "mine")

    def test_the_session_start_hook_runs_sync(self):
        root = os.path.dirname(HERE)
        with open(os.path.join(root, "hooks", "hooks.json")) as f:
            [group] = json.load(f)["hooks"]["SessionStart"]
        [hook] = group["hooks"]
        os.makedirs(os.path.dirname(self.mods))
        env = {k: v for k, v in self.e.env.items() if v is not None}
        p = subprocess.run(["sh", "-c", hook["command"]], capture_output=True, text=True,
                           env=dict(env, CLAUDE_PLUGIN_ROOT=root))
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assert_installed()

    def test_a_real_folder_is_refused_and_nothing_changes(self):
        mine = os.path.join(self.link, "main.js")
        write(mine, "mine")
        write(self.kit_json, "old")
        code, data, err = self.e.hsk("mod", "install")
        self.assertEqual((code, data), (1, None))
        self.assertIn(self.link, err)
        self.coordinator()
        self.assertFalse(os.path.islink(self.link))
        with open(mine) as f, open(self.kit_json) as k:
            self.assertEqual((f.read(), k.read()), ("mine", "old"))

    def test_coordinator_survives_an_unwritable_kit_json(self):
        self.stale_link()
        os.makedirs(self.kit_json)
        self.assertIn("claude", self.coordinator())


class ReportCase(unittest.TestCase):
    setUp = test_hsk_run.Run.setUp
    rules = test_hsk_run.Run.rules
    tasksfile = test_hsk_run.Run.tasksfile
    hsk = test_hsk_run.Run.hsk

    def state_path(self, *parts):
        return os.path.join(self.e.state, "herdr-spec-kit", *parts)

    def fixture(self):
        """Every status, a two-task worker group with a PR, merge and verify edges, three attempts."""
        base = "repo . · tier haiku · effort low · gate pr · "
        self.tasksfile([
            "worker W1 · " + base + "status done · pr %s · merged 2026-12-01T09:00:00Z" % PR,
            "needs T1 · worker W1 · " + base + "status accepted · pr " + PR,
            "needs T1@merged · " + base + "status running · term t7 · started 2026-12-01T12:00:00Z · session %s"
            " · triage gate · attempts haiku:low>sonnet:medium>opus:high" % SESSION,
            "needs T2@verified · " + base + "status pending",
            base + "status waiting · pr https://github.com/o/r/pull/88",
            base + "status blocked",
        ])
        write(os.path.join(self.spec_dir, "specs", "p-spec.md"), "# Spec\n")
        write(os.path.join(self.handoffs, "T1.md"), "# T1 handoff\n**Status:** done\n  last words  \n\n")
        write(os.path.join(self.handoffs, ".T2.watch.json"), json.dumps({"stage": "review"}))
        write(os.path.join(self.handoffs, ".T5.watch.json"), json.dumps({"stage": "checks", "summary": "CI running"}))
        self.worktree = os.path.join(self.e.root, "wt")
        os.makedirs(self.worktree)
        write(os.path.join(self.handoffs, ".T1.worktree"), self.worktree + "\n")
        attempt = {"spec": "p", "role": "worker", "task": "T3"}
        write(self.state_path("ledger.jsonl"), "".join(json.dumps(dict(attempt, **kw)) + "\n" for kw in (
            {"attempt": 1, "dollars": 0.5, "result": "fail", "minutes": 2, "triage": "gate"},
            {"attempt": 2, "dollars": 0.25, "result": "timeout", "minutes": 1.5},
            {"attempt": 1, "dollars": 9, "result": "pass", "spec": "other"})))
        events = [{"time": "2026-12-01T10:%02d:00Z" % i, "task": "T1", "event": "n%d" % i} for i in range(55)]
        events.insert(1, {"time": "2026-12-01T10:00:30Z", "task": "T3", "event": "dispatched", "attempt": 1})
        write(self.state_path("runs", "p", "events.jsonl"),
              "".join(json.dumps(x) + "\n" for x in events) + "not json\n")
        write(self.state_path("runs", "p", "sessions.jsonl"), "".join(json.dumps(x) + "\n" for x in (
            {"role": "coordinator", "session": "old", "program": "claude", "since": "2026-12-01T08:00:00Z",
             "until": None, "term": "t1"},
            {"role": "coordinator", "session": "old", "until": "2026-12-01T08:30:00Z", "close": True},
            {"role": "coordinator", "session": COORD, "program": "claude", "since": "2026-12-01T09:00:00Z",
             "until": None, "term": "t2"})))
        self.e.transcript(COORD, [entry("r1", "2026-12-01T09:10:00Z", out=100000)])
        write(self.state_path("sessions", SESSION + ".json"), json.dumps({"cost": 2.0, "context_pct": 40}))

    def report(self, **kw):
        out = self.hsk("report", self.tasks, **kw)
        self.assertEqual(out["v"], 1)
        return out


class Report(ReportCase):
    def test_run(self):
        self.fixture()
        out = self.report()
        self.assertEqual(set(out), {"v", "run", "groups", "tasks", "needs_you", "events"})
        run = out["run"]
        self.assertEqual(set(run), RUN_KEYS)
        self.assertEqual((run["key"], run["title"], run["tasks_file"]), ("p", "T", self.tasks))
        self.assertEqual(run["spec"], os.path.join(self.spec_dir, "specs", "p-spec.md"))
        self.assertEqual((run["paused"], run["pause_why"], run["live"], run["finished_at"]),
                         (False, None, True, None))
        self.assertEqual(run["coordinator"], {"term": "t2", "window_open": True})
        self.assertGreater(run["cost"], 0)
        self.assertEqual(run["changed_at"], "2026-12-01T10:54:00Z")
        write(os.path.join(self.plans, ".p.pause"), "x\n")
        self.assertTrue(self.report()["run"]["paused"])

    def test_groups_and_tasks(self):
        self.fixture()
        out = self.report()
        [group] = out["groups"]
        self.assertEqual(group, {"worker": "W1", "worktree": self.worktree, "branch": "p/T1", "pr": PR,
                                 "pr_number": 87, "pr_state": "review"})
        self.assertEqual(set(group), GROUP_KEYS)
        tasks_ = {t["id"]: t for t in out["tasks"]}
        self.assertEqual(list(tasks_), ["T1", "T2", "T3", "T4", "T5", "T6"])
        for t in tasks_.values():
            self.assertEqual(set(t), TASK_KEYS, t["id"])
        self.assertEqual([t["status"] for t in tasks_.values()],
                         ["done", "accepted", "running", "pending", "waiting", "blocked"])
        t1, t3 = tasks_["T1"], tasks_["T3"]
        self.assertEqual((t1["title"], t1["tier"], t1["effort"], t1["worker"], t1["merge"]),
                         ("Task 1", "haiku", "low", "W1", "never"))
        self.assertEqual((t1["pr_number"], t1["pr_state"], t1["merged"], t1["last_handoff_line"]),
                         (87, "merged", "2026-12-01T09:00:00Z", "last words"))
        self.assertEqual((tasks_["T5"]["pr_number"], tasks_["T5"]["pr_state"]), (88, "checks"))
        self.assertEqual((t3["term"], t3["started"], t3["triage"], t3["ctx_pct"], t3["cost"], t3["verified"]),
                         ("t7", "2026-12-01T12:00:00Z", "gate", 40, 2.0, None))
        self.assertEqual(t3["needs"], [{"id": "T1", "at": "merged", "met": True}])
        self.assertEqual(tasks_["T4"]["needs"], [{"id": "T2", "at": "verified", "met": False}])
        self.assertEqual(tasks_["T2"]["needs"], [{"id": "T1", "at": None, "met": True}])

    def test_attempts(self):
        self.fixture()
        attempts = self.report()["tasks"][2]["attempts"]
        for a in attempts:
            self.assertEqual(set(a), ATTEMPT_KEYS)
        self.assertEqual([(a["tier"], a["effort"], a["result"], a["cost"], a["triage"]) for a in attempts],
                         [("haiku", "low", "fail", 0.5, "gate"), ("sonnet", "medium", "timeout", 0.25, None),
                          ("opus", "high", "running", None, None)])
        self.assertEqual([(a["started"], a["ended"]) for a in attempts],
                         [("2026-12-01T10:00:30Z", "2026-12-01T10:02:30Z"), (None, None),
                          ("2026-12-01T12:00:00Z", None)])

    def test_waiting_on_is_the_boards_note(self):
        self.fixture()
        notes = {t["id"]: t["waiting_on"] for t in self.report()["tasks"]}
        self.assertEqual(notes, {"T1": None, "T2": None, "T3": None, "T4": "PR " + PR, "T5": "CI running",
                                 "T6": "person"})
        board = subprocess.run([sys.executable, os.path.join(test_hsk_run.SCRIPTS, "tasks.py"), "board", self.tasks],
                               capture_output=True, text=True, env=self.e.env).stdout.splitlines()
        for tid, note in notes.items():
            if note:
                [line] = [x for x in board if x.startswith(tid + " ")]
                self.assertIn(note, line)

    def test_events_are_the_last_50_newest_first(self):
        self.fixture()
        events = self.report()["events"]
        self.assertLessEqual(len(events), 50)
        self.assertEqual((events[0]["event"], events[1]["event"]), ("n54", "n53"))

    def test_a_bad_pr_toml_gives_a_null_merge_policy(self):
        self.tasksfile([LINE % "."])
        write(os.path.join(self.e.root, "xdg", "herdr-spec-kit", "gates", "pr.toml"), "[nope]\n")
        self.assertIsNone(self.report()["tasks"][0]["merge"])

    def test_a_tasks_file_that_never_ran(self):
        self.tasksfile([LINE % "."])
        out = self.report()
        self.assertFalse(os.path.exists(self.e.state))
        self.assertEqual(out["run"]["coordinator"], {"term": None, "window_open": False})
        self.assertEqual((out["groups"], out["events"], out["tasks"][0]["attempts"]), ([], [], []))
        self.assertRegex(out["run"]["changed_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_grammar_errors_fail(self):
        write(self.tasks, "- [ ] no id here\n")
        code, _, err = self.e.hsk("report", self.tasks)
        self.assertEqual(code, 1)
        self.assertIn("grammar", err)


def write_review(case, tid, k, findings=None, **rec):
    folder = case.state_path("runs", "p", "reviews")
    record = dict({"task": tid, "n": k, "id": None, "label": "claude sonnet", "state": "done", "pid": 1,
                   "why": None, "closed": False}, **rec)
    write(os.path.join(folder, "%s-%d.json" % (tid, k)), json.dumps(record))
    if findings is not None:
        write(os.path.join(folder, "%s-%d.findings.json" % (tid, k)), json.dumps(findings))


def dead_pid():
    p = subprocess.Popen([sys.executable, "-c", ""])
    p.wait()
    return p.pid


class Reviews(ReportCase):
    def reviews(self):
        out = self.report()
        return {t["id"]: t["review"] for t in out["tasks"]}

    def test_a_task_without_a_review_has_none(self):
        self.fixture()
        self.assertEqual(set(self.reviews().values()), {None})

    def test_the_latest_done_review_carries_its_findings_and_counts(self):
        self.fixture()
        rows = [{"severity": s, "text": "x"} for s in ("blocker", "suggestion", "suggestion")]
        write_review(self, "T1", 2, state="failed")
        write_review(self, "T1", 10, {"verdict": "fix", "summary": "three", "findings": rows}, closed=True)
        write_review(self, "T1", 9, {"verdict": "approve", "summary": "old", "findings": []})
        write(self.state_path("runs", "p", "reviews", "T1-11.json"), "{not json")
        write(self.state_path("runs", "p", "reviews", "T2-1.json"), "[]")
        r = self.reviews()
        self.assertEqual((r["T1"]["n"], r["T1"]["verdict"], r["T1"]["summary"], r["T1"]["findings"],
                          r["T1"]["blockers"], r["T1"]["suggestions"], r["T1"]["closed"]),
                         (10, "fix", "three", rows, 1, 2, True))
        self.assertIsNone(r["T2"])

    def test_a_done_review_with_unreadable_findings_is_still_reported(self):
        self.fixture()
        write_review(self, "T1", 1)
        write(self.state_path("runs", "p", "reviews", "T1-1.findings.json"), "Verdict: approve\n")
        r = self.reviews()["T1"]
        self.assertEqual((r["state"], r["closed"], "verdict" in r), ("done", False, False))

    def test_only_a_done_review_has_findings(self):
        self.fixture()
        write_review(self, "T1", 1, {"verdict": "fix", "summary": "s", "findings": []}, state="failed", why="w")
        r = self.reviews()["T1"]
        self.assertEqual((r["state"], r["why"], "findings" in r), ("failed", "w", False))

    def test_a_running_review_whose_process_is_gone_reads_as_failed(self):
        self.fixture()
        write_review(self, "T1", 1, state="running", pid=os.getpid())
        for tid, pid in (("T2", dead_pid()), ("T3", None), ("T4", 0), ("T5", True)):
            write_review(self, tid, 1, state="running", pid=pid)
        path = self.state_path("runs", "p", "reviews", "T2-1.json")
        with open(path) as f:
            before = f.read()
        r = self.reviews()
        self.assertEqual((r["T1"]["state"], r["T1"]["why"]), ("running", None))
        for tid in ("T2", "T3", "T4", "T5"):
            self.assertEqual((r[tid]["state"], r[tid]["why"]), ("failed", "it stopped without a result"), tid)
        with open(path) as f:
            self.assertEqual(f.read(), before)

    def test_reviews_add_nothing_to_needs_you(self):
        self.fixture()
        before = self.report()["needs_you"]
        write_review(self, "T1", 1, {"verdict": "fix", "summary": "s",
                                     "findings": [{"severity": "blocker", "text": "x"}]})
        write_review(self, "T6", 1, state="failed")
        self.assertEqual(self.report()["needs_you"], before)

    def test_the_run_lists_the_models_to_review_with_or_why_not(self):
        self.fixture()
        run = self.report()["run"]
        self.assertEqual((run["review_models"], run["review_models_error"]), ([], None))
        self.assertIn("review", run["supports"])
        self.e.config('[review.models]\nclaude = ["opus:high"]\n')
        run = self.report()["run"]
        self.assertEqual((run["review_models"], run["review_models_error"]),
                         ([{"id": "claude/opus:high", "cli": "claude", "label": "opus:high"}], None))
        self.e.config('[review.models]\nnope = ["m"]\n')
        run = self.report()["run"]
        self.assertEqual(run["review_models"], [])
        self.assertIn("nope", run["review_models_error"])


class ReadOnly(ReportCase):
    def snapshot(self, tops=None):
        out = {}
        for top in tops or (self.spec_dir, self.e.state):
            for folder, dirs, files in os.walk(top):
                for name in dirs:
                    out[os.path.join(folder, name)] = None
                for name in files:
                    path = os.path.join(folder, name)
                    if name == "cost-cache.json" and os.path.dirname(folder) == self.state_path("runs"):
                        continue
                    st = os.stat(path)
                    with open(path, "rb") as f:
                        out[path] = (st.st_size, st.st_mtime_ns, hashlib.sha1(f.read()).hexdigest())
        return out

    def test_report_changes_nothing_and_starts_no_program(self):
        self.fixture()
        write_review(self, "T1", 1, {"verdict": "approve", "summary": "s", "findings": []})
        write_review(self, "T3", 1, state="running", pid=dead_pid())
        self.e.config('[review.models]\nnope = ["m"]\n')
        log = os.path.join(self.e.root, "shims.log")
        shims = os.path.join(self.e.root, "shims")
        for name in ("hc", "gh", "git"):
            write(os.path.join(shims, name), '#!/bin/sh\necho "%s $*" >> "%s"\nexit 1\n' % (name, log), 0o755)
        before = self.snapshot()
        self.report(env={"PATH": shims + os.pathsep + self.e.env["PATH"]})
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(os.path.exists(self.state_path("runs", "p", "cost-cache.json")))
        self.assertFalse(os.path.exists(log))

PASSED_LINE = "repo . · tier haiku · effort low · gate pr · status done"


class StateCase(ReportCase):
    """One task per test, with the state each rule reads written by the test."""

    def task_lines(self, *extra):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · " + x for x in extra])
        os.utime(self.tasks, (0, 0))

    def pr_toml(self, policy="ask", rounds=2):
        write(os.path.join(self.e.root, "xdg", "herdr-spec-kit", "gates", "pr.toml"),
              '[merge]\npolicy = "%s"\n\n[checks]\nmax_fix_rounds = %d\n' % (policy, rounds))

    def sidecar(self, n, **kw):
        write(os.path.join(self.handoffs, ".T%d.watch.json" % n), json.dumps(kw))

    def events(self, *lines):
        write(self.state_path("runs", "p", "events.jsonl"), "".join(json.dumps(x) + "\n" for x in lines))

    def drive(self, **kw):
        write(self.state_path("runs", "p", "drive.json"), json.dumps(kw))

    def pause(self):
        write(os.path.join(self.plans, ".p.pause"), "x\n")

    def windows(self, *records):
        write(self.state_path("runs", "p", "sessions.jsonl"), "".join(json.dumps(x) + "\n" for x in records))

    def items(self):
        return self.report()["needs_you"]

    def kinds(self):
        return [(x["kind"], x["task"]) for x in self.items()]


EPOCH = "1970-01-01T00:00:00Z"
NINE = "2026-12-01T09:00:00Z"
TEN = "2026-12-01T10:00:00Z"


class NeedsYou(StateCase):
    def test_merge_when_done_and_the_policy_asks(self):
        self.task_lines("status done · merge ask · pr " + PR)
        self.pr_toml()
        self.assertEqual(self.items(), [])
        self.sidecar(1, stage="done")
        self.assertEqual(self.items(), [{"kind": "merge", "task": "T1", "pr": PR, "question": None, "since": EPOCH}])
        self.pr_toml(policy="never")
        self.assertEqual(self.items(), [])
        self.pr_toml()
        self.task_lines("status done · merge ask · merged %s · pr %s" % (NINE, PR))
        self.assertEqual(self.items(), [])

    def test_fix_once_the_round_cap_is_reached(self):
        self.task_lines("status waiting · pr " + PR)
        self.pr_toml(rounds=2)
        self.sidecar(1, stage="fix_needed", fix_rounds=1)
        self.assertEqual(self.items(), [])
        self.sidecar(1, stage="fix_needed", fix_rounds=2)
        self.assertEqual(self.items(), [{"kind": "fix", "task": "T1", "pr": PR, "question": None, "since": EPOCH}])
        self.sidecar(1, stage="fix_needed", fix_rounds=2, extra_fix_rounds=1)
        self.assertEqual(self.items(), [])
        self.sidecar(1, stage="fix_needed", fix_rounds=3, extra_fix_rounds=1)
        self.assertEqual(self.kinds(), [("fix", "T1")])

    def test_answer_asks_the_handoffs_last_line(self):
        self.task_lines("status blocked")
        write(os.path.join(self.handoffs, "T1.md"), "# T1 handoff\nWhich region?\n")
        self.events({"time": NINE, "task": "T1", "why": "from the event"})
        self.assertEqual(self.items(), [{"kind": "answer", "task": "T1", "pr": None, "question": "Which region?",
                                         "since": NINE}])

    def test_answer_falls_back_to_the_latest_events_why(self):
        self.task_lines("status blocked")
        self.assertEqual(self.items()[0]["question"], None)
        self.events({"time": NINE, "task": "T1", "why": "old"}, {"time": TEN, "task": "T1", "why": "git refused"},
                    {"time": TEN, "task": "T2", "why": "other"})
        self.assertEqual(self.items()[0]["question"], "git refused")

    def test_resume_when_paused(self):
        self.task_lines("status pending")
        self.pause()
        self.events({"time": NINE, "event": "paused"}, {"time": TEN, "event": "resumed"})
        self.assertEqual(self.items(), [{"kind": "resume", "task": None, "pr": None, "question": None,
                                         "since": NINE}])

    def test_since_is_the_event_then_polled_at_then_the_mtime(self):
        self.task_lines("status blocked")
        self.assertEqual(self.items()[0]["since"], EPOCH)
        self.sidecar(1, polled_at=NINE)
        self.assertEqual(self.items()[0]["since"], NINE)
        self.events({"time": TEN, "task": "T1"})
        self.assertEqual(self.items()[0]["since"], TEN)

    def test_oldest_first(self):
        self.task_lines("status blocked", "status blocked")
        self.pause()
        self.events({"time": TEN, "task": "T1"}, {"time": NINE, "task": "T2"},
                    {"time": "2026-12-01T09:30:00Z", "event": "paused"})
        self.assertEqual(self.kinds(), [("answer", "T2"), ("resume", None), ("answer", "T1")])

    def test_a_bad_pr_toml_skips_merge_and_fix_only(self):
        self.task_lines("status blocked · pr " + PR)
        self.sidecar(1, stage="fix_needed", fix_rounds=9)
        write(os.path.join(self.e.root, "xdg", "herdr-spec-kit", "gates", "pr.toml"), "[nope]\n")
        out = self.report()
        self.assertEqual([x["kind"] for x in out["needs_you"]], ["answer"])
        self.assertIsNone(out["run"]["finished_at"])
        self.task_lines("status done · pr " + PR)  # here next_state needs the pr.toml
        self.assertIsNone(self.report()["run"]["finished_at"])


    def test_a_manual_gate_asks_whether_it_passed(self):
        self.task_lines("status waiting")
        text = open(self.tasks, encoding="utf-8").read()
        write(self.tasks, re.sub(r"gate [^·]+·", "gate manual ·", text))
        self.assertEqual(self.kinds(), [("gate", "T1")])
        self.assertIn("did it pass", self.items()[0]["question"])

    def test_a_pr_gate_with_no_pr_asks_what_to_do(self):
        self.task_lines("status waiting")
        self.assertEqual(self.kinds(), [("answer", "T1")])
        self.assertIn("names no PR", self.items()[0]["question"])
        self.task_lines("status waiting · pr " + PR)
        self.assertEqual(self.kinds(), [])


class RunState(StateCase):
    def run_info(self):
        return self.report()["run"]

    def test_pause_why_person(self):
        self.task_lines("status pending")
        self.assertIsNone(self.run_info()["pause_why"])
        self.pause()
        self.assertEqual(self.run_info()["pause_why"], "person")

    def test_finished_at_only_when_every_task_is_done(self):
        self.task_lines("status done", "status pending")
        self.assertIsNone(self.run_info()["finished_at"])
        self.task_lines("status done", "status accepted")
        self.assertEqual(self.run_info()["finished_at"], EPOCH)
        self.events({"time": NINE}, {"time": TEN})
        self.assertEqual(self.run_info()["finished_at"], TEN)

    def test_window_open_follows_the_windows(self):
        self.task_lines("status pending")
        opened = {"role": "coordinator", "session": COORD, "since": NINE, "until": None}
        self.windows(opened)
        self.assertTrue(self.run_info()["coordinator"]["window_open"])
        self.windows(opened, {"role": "coordinator", "session": COORD, "until": TEN, "close": True})
        self.assertFalse(self.run_info()["coordinator"]["window_open"])

    def test_live_with_an_open_window_or_a_running_or_waiting_task_until_finished(self):
        self.task_lines("status pending")
        self.assertFalse(self.run_info()["live"])
        for status in ("running", "waiting"):
            self.task_lines("status " + status)
            self.assertTrue(self.run_info()["live"], status)
        window = {"role": "coordinator", "session": COORD, "since": NINE, "until": None}
        self.windows(window)
        self.task_lines("status pending")
        self.assertTrue(self.run_info()["live"])
        self.task_lines("status done")
        self.assertFalse(self.run_info()["live"])

RUN_ROW = {"key", "title", "tasks_file", "spec", "repos", "worktrees", "coordinator", "terms", "live", "changed_at",
           "finished_at", "paused", "needs_you"}


class Runs(ReportCase):
    def add_run(self, key, lines, changed=None, meta=True):
        """A throwaway spec folder with a tasks file, and the run.json and events the kit would leave."""
        top = os.path.join(self.e.root, "work-" + key)
        path = os.path.join(top, "plans", key + "-tasks.md")
        write(path, test_hsk_run.HEADER + "".join("- [ ] [[x]] · T%d · %s\n" % (i + 1, x)
                                                 for i, x in enumerate(lines)))
        if meta:
            write(self.state_path("runs", key, "run.json"),
                  json.dumps({"tasks_file": path, "spec": None, "repos": [top]}))
        if changed:
            write(self.state_path("runs", key, "events.jsonl"), json.dumps({"time": changed}) + "\n")
        return path

    def runs(self, **kw):
        out = self.hsk("runs", **kw)
        self.assertEqual(out["v"], 1)
        return out["runs"]

    def by_key(self):
        return {r["key"]: r for r in self.runs()}

    def open_window(self, key, term="t5"):
        write(self.state_path("runs", key, "sessions.jsonl"), json.dumps(
            {"role": "coordinator", "session": COORD, "since": NINE, "until": None, "term": term}) + "\n")

    def two_runs(self):
        base = "repo . · tier haiku · gate pr · status "
        a = self.add_run("a", ["worker W1 · " + base + "running · term t7", "worker W1 · " + base + "blocked · term t7",
                               base + "pending · term t9"], changed=NINE)
        plans = os.path.dirname(a)
        self.worktree = os.path.join(self.e.root, "wt-a")
        os.makedirs(self.worktree)
        write(os.path.join(plans, "a-handoffs", ".T1.worktree"), self.worktree + "\n")
        write(os.path.join(os.path.dirname(plans), "specs", "a-spec.md"), "# Spec\n")
        write(os.path.join(plans, ".a.pause"), "x\n")
        self.open_window("a")
        b = self.add_run("b", [base + "done"], changed=TEN)
        return a, b

    def test_every_field(self):
        a, b = self.two_runs()
        newest, older = self.runs()
        self.assertEqual(set(newest), RUN_ROW)
        self.assertEqual(set(older), RUN_ROW)
        self.assertEqual((newest["key"], older["key"]), ("b", "a"))
        top = os.path.dirname(os.path.dirname(a))
        self.assertEqual(older, {
            "key": "a", "title": "T", "tasks_file": a, "spec": os.path.join(top, "specs", "a-spec.md"),
            "repos": [top], "worktrees": [self.worktree], "coordinator": {"term": "t5", "window_open": True},
            "terms": ["t7", "t9"], "live": True, "changed_at": NINE, "finished_at": None, "paused": True,
            "needs_you": 2})
        self.assertEqual((newest["spec"], newest["worktrees"], newest["terms"], newest["needs_you"]),
                         (None, [], [], 0))
        for row, path in ((older, a), (newest, b)):
            report = self.hsk("report", path)
            for k in ("key", "title", "tasks_file", "spec", "coordinator", "live", "changed_at", "finished_at",
                      "paused"):
                self.assertEqual(row[k], report["run"][k], k)
            self.assertEqual(row["needs_you"], len(report["needs_you"]))

    def test_only_runs_with_a_readable_tasks_file_are_listed(self):
        self.add_run("good", [LINE % "."])
        self.add_run("nometa", [LINE % "."], changed=NINE, meta=False)
        os.unlink(self.add_run("gone", [LINE % "."]))
        write(self.add_run("broken", [LINE % "."]), "- [ ] no id here\n")
        with open(self.add_run("binary", [LINE % "."]), "wb") as f:
            f.write(b"\xff\xfe")
        write(self.state_path("runs", "odd name!", "run.json"), "{}")
        write(self.state_path("runs", "empty", "run.json"), "[]")
        self.assertEqual([r["key"] for r in self.runs()], ["good"])

    def test_no_state_folder_is_an_empty_list(self):
        self.assertEqual(self.runs(), [])

    def test_live(self):
        self.add_run("window", [LINE % "."])
        self.open_window("window")
        self.add_run("running", ["repo . · tier haiku · gate pr · status running"])
        self.add_run("done", ["repo . · tier haiku · gate pr · status done"])
        self.open_window("done")
        self.assertEqual({k: r["live"] for k, r in self.by_key().items()},
                         {"window": True, "running": True, "done": False})

    def test_runs_changes_nothing_and_starts_no_program(self):
        self.two_runs()
        log = os.path.join(self.e.root, "shims.log")
        shims = os.path.join(self.e.root, "shims")
        for name in ("hc", "gh", "git"):
            write(os.path.join(shims, name), '#!/bin/sh\necho "%s $*" >> "%s"\nexit 1\n' % (name, log), 0o755)
        tops = [os.path.join(self.e.root, x) for x in ("work-a", "work-b")] + [self.e.state]
        before = ReadOnly.snapshot(self, tops)
        self.assertEqual(len(self.runs(env={"PATH": shims + os.pathsep + self.e.env["PATH"]})), 2)
        self.assertEqual(ReadOnly.snapshot(self, tops), before)
        self.assertFalse(os.path.exists(log))

class ScanFolders(Runs):
    """`[runs] roots` in the machine config, and `[runs] folders` in each project's .herdr-spec-kit.toml: tasks
    files in a plans/ folder under them are listed like registered runs."""

    def configure(self, *roots):
        path = os.path.join(self.e.root, "config.toml")
        write(path, "[runs]\nroots = [%s]\n" % ", ".join('"%s"' % f for f in roots))
        return {"HSK_CONFIG": path}

    def plan(self, *parts, text=None):
        path = os.path.join(self.e.root, *parts)
        write(path, text if text is not None else test_hsk_run.HEADER + "- [ ] [[x]] · T1 · %s\n" % (LINE % "."))
        return path

    def listed(self, env):
        return {os.path.realpath(r["tasks_file"]): r for r in self.runs(env=env)}

    def test_tasks_files_in_plans_folders_are_listed_without_a_registration(self):
        a = self.plan("examples", "one", "plans", "one-tasks.md")
        b = self.plan("examples", "two", "deep", "plans", "two-tasks.md")
        self.plan("examples", "one", "specs", "one-spec.md", text="# Spec\n")
        self.plan("examples", ".hidden", "plans", "hidden-tasks.md")
        self.plan("examples", "node_modules", "plans", "pkg-tasks.md")
        self.plan("examples", "one", "plans", "notes.md")
        self.plan("examples", "one", "plans", "bad-tasks.md", text="- [ ] no id here\n")
        rows = self.listed(self.configure(os.path.join(self.e.root, "examples")))
        self.assertEqual(sorted(rows), sorted(os.path.realpath(x) for x in (a, b)))
        self.assertEqual((rows[os.path.realpath(a)]["key"], rows[os.path.realpath(a)]["repos"]), ("one", []))

    def test_unset_lists_nothing_extra(self):
        self.plan("examples", "one", "plans", "one-tasks.md")
        self.assertEqual(self.runs(), [])

    def test_a_project_file_lists_several_folders_outside_the_roots(self):
        proj = os.path.join(self.e.root, "code", "proj")
        self.plan("code", "proj", ".herdr-spec-kit.toml", text='[runs]\nfolders = ["../other", "runs", "missing"]\n')
        one = self.plan("code", "other", "plans", "o-tasks.md")
        two = self.plan("code", "proj", "runs", "plans", "r-tasks.md")
        self.plan("code", "proj", "plans", "own-tasks.md")
        rows = self.listed(self.configure(os.path.join(self.e.root, "code")))
        self.assertEqual(sorted(rows), sorted(os.path.realpath(x) for x in (one, two, os.path.join(proj, "plans", "own-tasks.md"))))

    def test_a_project_folder_is_walked_once_even_when_two_projects_name_it(self):
        self.plan("code", "a", ".herdr-spec-kit.toml", text='[runs]\nfolders = ["../shared"]\n')
        self.plan("code", "b", ".herdr-spec-kit.toml", text='[runs]\nfolders = ["../shared"]\n')
        one = self.plan("code", "shared", "plans", "s-tasks.md")
        listed = self.runs(env=self.configure(os.path.join(self.e.root, "code")))
        self.assertEqual([os.path.realpath(r["tasks_file"]) for r in listed], [os.path.realpath(one)])

    def test_a_registered_run_is_listed_once(self):
        registered = self.add_run("reg", [LINE % "."], changed=NINE)
        top = os.path.dirname(os.path.dirname(registered))
        listed = self.runs(env=self.configure(top))
        self.assertEqual([os.path.realpath(r["tasks_file"]) for r in listed], [os.path.realpath(registered)])
        self.assertEqual(listed[0]["repos"], [top])

    def test_a_bad_list_is_a_config_error_that_names_the_file(self):
        path = os.path.join(self.e.root, "config.toml")
        write(path, '[runs]\nroots = "~/code"\n')
        code, out, err = self.e.hsk("runs", env={"HSK_CONFIG": path})
        self.assertEqual(code, 2)
        self.assertIn("runs.roots must be a list", err)
        project = self.plan("code", "p", ".herdr-spec-kit.toml", text='[runs]\nfolders = 3\n')
        code, out, err = self.e.hsk("runs", env=self.configure(os.path.join(self.e.root, "code")))
        self.assertEqual(code, 2)
        self.assertIn("runs.folders in", err)
        self.assertIn(project, err)


class CostCache(ReportCase):
    def priced_run(self):
        self.tasksfile([LINE % "."])
        write(self.state_path("runs", "p", "sessions.jsonl"), json.dumps(
            {"role": "coordinator", "session": COORD, "program": "claude", "since": NINE, "until": None}) + "\n")
        self.e.transcript(COORD, [entry("r1", "2026-12-01T09:10:00Z", out=100000)])
        self.e.transcript(COORD, [entry("s1", "2026-12-01T09:11:00Z", out=1000)], sub="agent-1")
        self.main = os.path.join(self.e.project, COORD + ".jsonl")
        self.sub = os.path.join(self.e.project, COORD, "subagents", "agent-1.jsonl")
        self.path = self.state_path("runs", "p", "cost-cache.json")

    def cache(self):
        with open(self.path) as f:
            return json.load(f)

    def cost(self):
        return self.report()["run"]["cost"]

    def assert_matches_transcripts(self, *paths):
        files = self.cache()["files"]
        self.assertEqual(sorted(files), sorted(paths))
        for path in paths:
            st = os.stat(path)
            self.assertEqual(files[path][:2], [st.st_mtime, st.st_size])

    def test_written_once_and_read_back(self):
        self.priced_run()
        first = self.cost()
        self.assertGreater(first, 0)
        self.assert_matches_transcripts(self.main, self.sub)
        os.utime(self.path, (1, 1))
        self.assertEqual(self.cost(), first)
        self.assertEqual(os.stat(self.path).st_mtime, 1)

    def test_an_unchanged_transcript_is_not_parsed_again(self):
        self.priced_run()
        first = self.cost()
        data = self.cache()
        data["files"][self.main][2][0][2]["output"] *= 2  # only a reader of the cache sees this
        write(self.path, json.dumps(data))
        self.assertGreater(self.cost(), first)

    def test_a_changed_transcript_is_parsed_again(self):
        self.priced_run()
        first = self.cost()
        with open(self.main, "a") as f:
            f.write(entry("r2", "2026-12-01T09:20:00Z", out=100000) + "\n")
        self.assertGreater(self.cost(), first)
        self.assert_matches_transcripts(self.main, self.sub)

    def test_a_deleted_transcript_is_dropped(self):
        self.priced_run()
        self.cost()
        os.unlink(self.sub)
        self.cost()
        self.assert_matches_transcripts(self.main)

    def test_a_bad_cache_file_is_ignored_and_rewritten(self):
        self.priced_run()
        first = self.cost()
        good = self.cache()
        wrong_record = json.loads(json.dumps(good))
        del wrong_record["files"][self.main][2][0][2]["output"]
        wrong_time = json.loads(json.dumps(good))
        wrong_time["files"][self.main][2][0][1] = "yesterday"
        for bad in ("{not json", "[]", '{"v": 1, "files": []}', '{"v": 1, "files": {"x": 3}}',
                    json.dumps(dict(good, v=99)), json.dumps(wrong_record), json.dumps(wrong_time)):
            write(self.path, bad)
            self.assertEqual(self.cost(), first, bad)
            self.assertEqual(self.cache(), good, bad)

    def test_runs_leaves_a_current_cache_alone(self):
        self.priced_run()
        self.cost()
        write(self.state_path("runs", "p", "run.json"), json.dumps({"tasks_file": self.tasks, "repos": []}))
        os.utime(self.path, (1, 1))
        self.assertEqual(len(self.hsk("runs")["runs"]), 1)
        self.assertEqual(os.stat(self.path).st_mtime, 1)


class Speed(ReportCase):
    """A 30-task run with 90 attempts must report in under half a second once the cache is warm."""

    def big_run(self):
        lines, sessions, ledger_, events = [], [], [], []
        window = {"role": "coordinator", "session": COORD, "program": "claude", "since": NINE, "until": None}
        sessions.append(window)
        for n in range(1, 31):
            sid = "%08d-0000-0000-0000-000000000000" % n
            status = ("done", "running", "waiting", "blocked", "pending")[n % 5]
            lines.append("worker W%d · repo . · tier haiku · effort low · gate pr · status %s · session %s"
                         " · term t%d · started %s · pr %s · attempts haiku:low>sonnet:medium>opus:high"
                         % ((n - 1) // 3 + 1, status, sid, n, NINE, PR))
            self.e.transcript(sid, [entry("%d-%d" % (n, i), "2026-12-01T09:%02d:%02dZ" % (i // 60, i % 60))
                                    for i in range(300)])
            sessions.append({"role": "worker", "session": sid, "program": "claude", "task": "T%d" % n,
                             "since": NINE})
            ledger_ += [{"spec": "p", "role": "worker", "task": "T%d" % n, "attempt": i, "dollars": 0.1,
                         "result": "fail", "minutes": 3} for i in (1, 2, 3)]
            write(os.path.join(self.handoffs, ".T%d.watch.json" % n), json.dumps({"stage": "checks"}))
            write(os.path.join(self.handoffs, "T%d.md" % n), "# T%d handoff\nlast\n" % n)
            finding = {"severity": "blocker", "path": "a.py", "line": 1, "side": "new", "text": "x" * 200,
                       "quote": "q" * 80}
            write_review(self, "T%d" % n, 1, {"verdict": "fix", "summary": "s", "findings": [finding] * 10})
        self.tasksfile(lines)
        events = [{"time": TEN, "task": "T%d" % (i % 30 + 1), "event": "polled"} for i in range(200)]
        for path, records in ((self.state_path("runs", "p", "sessions.jsonl"), sessions),
                              (self.state_path("ledger.jsonl"), ledger_),
                              (self.state_path("runs", "p", "events.jsonl"), events)):
            write(path, "".join(json.dumps(x) + "\n" for x in records))

    def test_median_report_time(self):
        self.big_run()
        out = self.report()
        self.assertEqual((len(out["tasks"]), sum(len(t["attempts"]) for t in out["tasks"])), (30, 90))
        self.assertGreater(out["run"]["cost"], 0)
        self.assertEqual([t["review"]["blockers"] for t in out["tasks"]], [10] * 30)
        times = []
        for _ in range(5):
            began = time.perf_counter()
            self.report()
            times.append(time.perf_counter() - began)
        median = statistics.median(times)
        print("hsk report, 30 tasks, warm cache: median %.0f ms" % (median * 1000), file=sys.stderr)
        self.assertLess(median, 0.5)


class Events(test_driver.TickCase):
    """One line in events.jsonl per attempt start, hand-over, report, gate, escalation and so on."""

    rules = test_hsk_run.Run.rules
    add_rules = test_hsk_run.Run.add_rules
    state = test_hsk_run.Run.state
    report = test_hsk_run.Run.report  # the handoff and report marker a fake agent leaves
    handoff = test_hsk_run.Run.handoff
    submitted = staticmethod(test_hsk_run.Run.submitted)
    hsk = test_hsk_run.Run.hsk
    plan_tasks = test_hsk_run.Run.tasksfile  # briefs with a branch, for dispatch
    group = test_hsk_run.Run.group
    hand_over = test_hsk_run.Run.hand_over
    session = test_driver.IdleClock.session
    live = test_driver.IdleClock.live

    SOLO = "repo . · tier haiku · effort low · gate %s · status pending"

    def setUp(self):
        super().setUp()
        self.fake = self.hc_state
        self.n = 0
        self.rules([])

    def group(self, e1, e2):
        tasksfile, self.tasksfile = self.tasksfile, self.plan_tasks
        try:
            test_hsk_run.Run.group(self, e1, e2)
        finally:
            self.tasksfile = tasksfile

    def lines(self, name, task=None):
        """The new lines of event `name`, without their time. The tick's step records have a `step`."""
        return [{k: v for k, v in e.items() if k != "time"} for e in self.events()
                if e.get("event") == name and "step" not in e and task in (None, e.get("task"))]

    def line(self, name, by, task="T1", **fields):
        return dict({"event": name, "task": task, "by": by}, **fields)

    def start(self, gate="cmd:true", rules=(), transcript=False):
        """Dispatch T1, its agent reporting done at once; wait for the report."""
        self.plan_tasks([self.SOLO % gate])
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1}] + list(rules))
        session = self.hsk("dispatch", self.tasks, "T1")["session"]
        if transcript:
            self.e.transcript(session, ['{"type": "user"}'])
        self.hsk("wait", self.tasks, "T1")
        return session

    def test_dispatched_by_a_fresh_start(self):
        self.start()
        self.assertEqual(self.lines("dispatched"),
                         [self.line("dispatched", "dispatch", tier="haiku", effort="low", attempt=1)])

    def test_dispatched_by_a_warm_resume(self):
        _, out = self.hand_over(e2="medium", transcript=True)
        self.assertIn("resumed", out)
        self.assertEqual(self.lines("dispatched", "T2"),
                         [self.line("dispatched", "dispatch", "T2", tier="haiku", effort="medium", attempt=1)])
        self.assertEqual(self.lines("handover"), [])

    def test_dispatched_by_a_retry_on_the_same_agent_and_report_shows_each_start(self):
        self.start("cmd:false", [{"on": "send", "match": "gate: fail", "status": "working", "turn_add": 1}])
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "retry")
        self.assertEqual(self.lines("dispatched")[1:],
                         [self.line("dispatched", "dispatch", tier="haiku", effort="low", attempt=2)])
        times = [e["time"] for e in self.events() if e.get("event") == "dispatched"]
        [task] = self.hsk("report", self.tasks)["tasks"]
        self.assertEqual([a["started"] for a in task["attempts"]], times)

    def test_dispatched_by_a_retry_that_resumes_at_the_next_effort(self):
        self.start("cmd:false", [{"on": "run", "name": "^t1-", "status": "working"}], transcript=True)
        self.assertIn("resumed", self.hsk("settle", self.tasks, "T1"))
        self.assertEqual(self.lines("dispatched")[1:],
                         [self.line("dispatched", "dispatch", tier="haiku", effort="medium", attempt=2)])

    def test_handover(self):
        _, out = self.hand_over()
        self.assertTrue(out["handover"])
        self.assertEqual(self.lines("handover"), [self.line(
            "handover", "dispatch", "T2", tier="haiku", effort="low", attempt=1, cleared=False)])
        self.assertEqual(self.lines("dispatched", "T2"), [])

    def test_reported(self):
        self.tasksfile([RUNNING_HERE])
        self.hsk("finish", self.tasks, "T1", "--status", "blocked", stdin="# T1 handoff\nwhy\n")
        self.assertEqual(self.lines("reported"), [self.line("reported", "finish", status="blocked")])
        self.hsk("finish", self.tasks, "T1", "--status", "done", stdin="# T1 handoff\nok\n")
        self.assertEqual(self.lines("reported")[1:], [self.line("reported", "finish", status="done")])

    def test_gate_by_the_cmd_gate(self):
        self.start()
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "pass")
        self.assertEqual(self.lines("gate"), [self.line("gate", "settle", result="pass")])

    def test_gate_fail_comes_before_the_retry(self):
        self.start("cmd:false", [{"on": "send", "match": "gate: fail", "status": "working", "turn_add": 1}])
        self.hsk("settle", self.tasks, "T1")
        self.assertEqual(self.lines("gate"), [self.line("gate", "settle", result="fail")])
        names = [e.get("event") for e in self.events() if e.get("event") in ("gate", "dispatched")]
        self.assertEqual(names, ["dispatched", "gate", "dispatched"])

    def test_gate_by_gate_result(self):
        self.tasksfile([RUNNING_HERE])
        self.hsk("settle", self.tasks, "T1", "--gate-result", "pass")
        self.assertEqual(self.lines("gate"), [self.line("gate", "settle", result="pass")])

    def test_escalated(self):
        triage = os.path.join(self.handoffs, "T1-triage.md")
        self.start("cmd:false", [
            {"on": "run", "name": "^t1-", "once": True, "delay": 0.1, "status": "done", "turn_add": 1,
             "write": self.report(1)},
            {"on": "run", "name": "^triage-", "write": self.submitted(triage, "class: capability\nwrong\n"),
             "status": "done", "turn_add": 1},
            {"on": "run", "name": "^t1-", "status": "working"}], transcript=True)
        self.hsk("settle", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "escalated")
        self.assertEqual(self.lines("escalated"), [self.line(
            "escalated", "escalate", triage="capability", **{"from": "haiku", "to": "sonnet"})])
        self.assertEqual([(x["tier"], x["attempt"]) for x in self.lines("dispatched")],
                         [("haiku", 1), ("haiku", 2), ("sonnet", 3)])

    def test_answered_without_the_words(self):
        self.live(status="done")
        self.tasksfile([RUNNING_HERE.replace("status running", "status blocked")])
        self.hsk("answer", self.tasks, "T1", stdin="the secret words\n")
        self.assertEqual(self.lines("answered"), [self.line("answered", "answer")])
        self.assertNotIn("secret", json.dumps(self.events()))

    def merged_prs(self, commit=None):
        state = {"prs": {test_watch.URL % 1: test_watch.fake_gh.pr(
            test_watch.URL % 1, state="MERGED", mergedAt=test_watch.MERGED_AT,
            mergeCommit={"oid": test_watch.MERGE_SHA}, contexts=self.green())}}
        if commit is not None:
            state["commits"] = {test_watch.MERGE_SHA: commit}
        write(self.gh_state, json.dumps(state))

    def merged_line(self):
        return self.line("merged", "watch", pr=test_watch.URL % 1, sha=test_watch.MERGE_SHA)

    def test_merged(self):
        self.tasksfile([test_watch.waiting(1, "done")])
        self.merged_prs()
        self.assertEqual(self.watch("--once")["event"], "merged")
        self.assertEqual(self.lines("merged"), [self.merged_line()])

    def test_merged_once_the_merge_commit_checks_pass(self):
        self.tasksfile([test_watch.waiting(1) + " · after_merge main_ci"])
        self.merged_prs([])
        self.watch("--once")
        self.assertEqual(self.lines("merged"), [])
        self.merged_prs(self.green())
        self.assertEqual(self.watch("--once")["event"], "main_passed")
        self.assertEqual(self.lines("merged"), [self.merged_line()])

    def test_merged_when_the_checks_already_passed_at_the_merge(self):
        self.tasksfile([test_watch.waiting(1) + " · after_merge main_ci"])
        self.merged_prs(self.green())
        self.assertEqual(self.watch("--once")["event"], "main_passed")
        self.assertEqual(self.lines("merged"), [self.merged_line()])

    def test_verified(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · verify cmd:true · status done · pr %s"
                        " · merged 2026-12-11T10:00:00Z" % (test_watch.URL % 1)])
        self.assertEqual(self.tick()["step"], "verify")
        self.assertEqual(self.lines("verified"), [self.line("verified", "tick")])

    def test_paused_and_resumed_stay_one_line_each(self):
        self.tasksfile([RUNNING_HERE.replace("status running", "status pending")])
        self.hsk("pause", self.tasks)
        self.hsk("resume", self.tasks)
        self.assertEqual((len(self.lines("paused")), len(self.lines("resumed"))), (1, 1))


if __name__ == "__main__":
    unittest.main()
