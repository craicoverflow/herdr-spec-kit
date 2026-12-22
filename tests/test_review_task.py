"""hsk review task and review close: an on-demand code review of one task."""

import json
import os
import signal
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_hsk_run  # noqa: E402  (the module, so its tests are not collected again here)
from test_hsk import write  # noqa: E402

HSK = os.path.join(test_hsk_run.SCRIPTS, "hsk.py")
CONFIG = '''[review]
argv = ["claude", "--model", "sonnet", "--effort", "medium"]
[review.models]
claude = ["opus:high"]
agy = ["gemini-x"]
'''
REVIEWER = "^rv-t"


def finding(**over):
    return dict({"severity": "blocker", "path": "app.txt", "line": 1, "side": "new", "text": "wrong"}, **over)


class ReviewTask(unittest.TestCase):
    """A repo with group W1's branch p/T1, one commit on it, and T1 done."""

    rules = test_hsk_run.Run.rules
    state = test_hsk_run.Run.state
    tasksfile = test_hsk_run.Run.tasksfile
    hsk = test_hsk_run.Run.hsk

    def setUp(self):
        test_hsk_run.Run.setUp(self)
        os.makedirs(self.spec_dir)
        self.e.env["HSK_WORKTREES"] = os.path.join(self.e.root, "worktrees")
        self.e.config(CONFIG)
        self.git("init", "-q", "-b", "main")
        base = self.commit({"app.txt": "one\ntwo\n", "old.txt": "".join("o%d\n" % i for i in range(20))})
        self.git("switch", "-q", "-c", "p/T1")
        os.remove(os.path.join(self.spec_dir, "old.txt"))
        self.head = self.commit({"app.txt": "new one\ntwo\n",
                                 "moved.txt": "".join("o%d\n" % i for i in range(19)) + "changed\n"},
                                remove=["old.txt"])
        self.base = base
        write(os.path.join(self.handoffs, ".T1.base"), base + "\n")
        self.task_line(status="done", head=self.head)
        self.runs_dir = os.path.join(self.e.state, "herdr-spec-kit", "runs", "p")
        self.reviews = os.path.join(self.runs_dir, "reviews")

    def git(self, *args):
        cmd = ["git", "-C", self.spec_dir, "-c", "user.email=a@b", "-c", "user.name=a"] + list(args)
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files, remove=()):
        for name, text in files.items():
            write(os.path.join(self.spec_dir, name), text)
        self.git("add", "-A", "--", *(list(files) + list(remove)))
        self.git("commit", "-q", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def task_line(self, **fields):
        fields = dict({"repo": ".", "tier": "haiku", "effort": "low", "gate": "pr", "worker": "W1"}, **fields)
        self.tasksfile([" · ".join("%s %s" % kv for kv in fields.items())])

    def record(self, n=1):
        with open(os.path.join(self.reviews, "T1-%d.json" % n)) as f:
            return json.load(f)

    def findings(self, n=1):
        return os.path.join(self.reviews, "T1-%d.findings.json" % n)

    def read_findings(self, n=1):
        with open(self.findings(n)) as f:
            return json.load(f)

    def submits(self, findings=(), n=1, text=None, **rule):
        """The rule of a reviewer that hands in as `hsk submit --findings` does."""
        if text is None:
            text = json.dumps({"verdict": "fix", "summary": "s", "findings": list(findings)})
        return dict({"on": "run", "name": REVIEWER, "status": "done", "turn_add": 1,
                     "write": test_hsk_run.Run.submitted(self.findings(n), text)}, **rule)

    def review(self, *args):
        return self.hsk("review", "task", self.tasks, "T1", *args)

    def refused(self, *args, code=1):
        got, _, err = self.e.hsk("review", "task", self.tasks, "T1", *args)
        self.assertEqual(got, code, err)
        return err

    def reviewer(self):
        """The hc run that started the latest reviewer."""
        return [r["argv"] for r in self.state()["log"] if r["argv"][:1] == ["run"]][-1]

    def command(self):
        run = self.reviewer()
        return run[run.index("--") + 1:]

    def ledger(self):
        with open(os.path.join(self.runs_dir, "sessions.jsonl")) as f:
            return [json.loads(x) for x in f]

    def gone(self):
        self.assertEqual(self.state()["terminals"], {})

    def test_the_default_reviewer_is_review_argv_as_written(self):
        self.rules([self.submits([finding()])])
        out = self.review()
        self.assertEqual(out, {"event": "review", "task": "T1", "kind": "notice",
                               "say": "T1 · review by claude sonnet: 1 blocker, 0 suggestions"})
        r = self.record()
        self.assertEqual((r["task"], r["n"], r["id"], r["label"], r["program"], r["base"], r["head"], r["state"],
                          r["term"], r["why"], r["closed"]),
                         ("T1", 1, None, "claude sonnet", "claude", self.base, self.head, "done", "f1", None, False))
        self.assertTrue(r["pid"] and r["started"] and r["ended"])
        argv = self.command()
        self.assertEqual([argv[argv.index(x) + 1] for x in ("--model", "--effort")], ["sonnet", "medium"])
        self.assertIn("HSK_ROLE=code-review", argv)
        prompt = argv[-1]
        for word in ("skills/review/code.md", "T1", self.base, self.head, "--files", "--path <path> --base",
                     "submit --findings --out " + self.findings(), "Read-only"):
            self.assertIn(word, prompt)
        run = self.reviewer()
        self.assertEqual(run[run.index("--cwd") + 1], self.spec_dir)
        self.assertIn("--no-notify", run)
        self.assertEqual([r["prog"] for r in self.state()["log"] if r["prog"] == "herdr-app"], [])
        rows = self.ledger()
        start = [x for x in rows if x.get("role") == "code-review"][0]
        self.assertEqual((start["task"], start["label"], start["model"]), ("T1", "claude sonnet", "sonnet"))
        self.assertIn("f1", [x.get("term") for x in rows if x.get("session") == start["session"]])
        self.assertFalse(os.path.exists(os.path.join(self.reviews, ".T1-1.findings.json.ok")))
        self.gone()

    def test_a_listed_claude_model_takes_any_effort_and_stays_read_only(self):
        self.rules([self.submits()])
        out = self.review("--with", "claude/opus:high")
        self.assertEqual(out["say"], "T1 · review by opus:high: 0 blockers, 0 suggestions")
        argv = self.command()
        self.assertEqual([argv[argv.index(x) + 1] for x in ("--model", "--effort")], ["opus", "high"])
        self.assertEqual(argv.count("--effort"), 1)
        deny = json.loads(argv[argv.index("--settings") + 1])["permissions"]["deny"]
        self.assertIn("Bash(git push *)", deny)
        self.assertEqual((self.record()["id"], self.record()["label"]), ("claude/opus:high", "opus:high"))

    def test_another_cli_gets_its_command_and_prompt_and_the_default_stays(self):
        with open(self.e.conf) as f:
            before = f.read()
        self.rules([self.submits(once=True), self.submits(n=2)])
        self.review("--with", "agy/gemini-x")
        argv = self.command()
        at = argv.index("agy")
        self.assertEqual(argv[at:at + 4], ["agy", "--model", "gemini-x", "--prompt-interactive"])
        self.assertEqual(len(argv), at + 5)
        self.assertIn("skills/review/code.md", argv[-1])
        self.assertNotIn("--settings", argv)
        self.hsk("review", "close", self.tasks, "T1", "1")
        self.review()
        self.assertIn("sonnet", self.command())
        with open(self.e.conf) as f:
            self.assertEqual(f.read(), before)

    def test_refusals(self):
        self.assertIn("claude/none", self.refused("--with", "claude/none"))
        self.task_line(status="running")
        self.assertIn("nothing to review", self.refused())
        self.task_line(status="done", head=self.base)
        self.assertIn("no changes", self.refused())
        self.assertFalse(os.path.exists(os.path.join(self.reviews, "T1-1.json")))
        self.assertEqual([r for r in self.state().get("log", []) if r["argv"][:1] == ["run"]], [])

    def test_a_running_task_with_a_pr_can_be_reviewed(self):
        self.task_line(status="running", pr="https://github.com/o/r/pull/7")
        self.rules([self.submits()])
        self.assertEqual(self.review()["event"], "review")

    def test_a_bad_model_list_blocks_only_the_runs_that_pick_from_it(self):
        self.e.config('[review]\nargv = ["claude"]\n[review.models]\nnope = ["m"]\n')
        self.assertIn("nope", self.refused("--with", "claude/opus:high", code=2))
        self.rules([self.submits()])
        self.assertEqual(self.review()["event"], "review")

    def test_a_running_or_unclosed_review_blocks_the_next(self):
        live = {"task": "T1", "n": 1, "state": "running", "pid": os.getpid(), "closed": False}
        write(os.path.join(self.reviews, "T1-1.json"), json.dumps(live))
        self.assertIn("running", self.refused())
        self.assertEqual(self.e.hsk("review", "close", self.tasks, "T1", "1")[0], 1)
        dead = subprocess.Popen([sys.executable, "-c", ""])
        dead.wait()
        write(os.path.join(self.reviews, "T1-1.json"), json.dumps(dict(live, pid=dead.pid)))
        self.rules([self.submits(n=2)])
        self.assertEqual(self.review()["event"], "review")
        self.assertIn("close", self.refused())
        self.assertEqual(self.hsk("review", "close", self.tasks, "T1", "2"),
                         {"ok": True, "task": "T1", "n": 2, "closed": True})
        self.assertTrue(self.record(2)["closed"])
        self.assertEqual(self.e.hsk("review", "close", self.tasks, "T1", "9")[0], 1)
        self.rules([self.submits(n=3)])
        self.review()
        self.assertEqual(self.record(3)["state"], "done")

    def failed(self, why, *args, n=1):
        out = self.review(*args)
        self.assertEqual(out, {"event": "failed", "task": "T1", "kind": "notice",
                               "say": "T1 · review by claude sonnet failed: " + why})
        r = self.record(n)
        self.assertEqual((r["state"], r["why"]), ("failed", why))
        self.assertTrue(r["ended"])
        self.gone()

    def test_a_timeout_ends_the_agent_and_a_new_review_may_start(self):
        self.rules([{"on": "run", "name": REVIEWER, "status": "working", "once": True}, self.submits(n=2)])
        self.failed("timed out after 1 second", "--timeout", "1")
        self.assertEqual(self.state()["removed"], ["f1"])
        self.assertEqual(self.review()["event"], "review")
        self.assertEqual(self.record(2)["state"], "done")

    def test_a_reviewer_that_exits_or_stops_without_findings_fails(self):
        self.rules([{"on": "run", "name": REVIEWER, "state": "finished"}])
        self.failed("the reviewer exited without a result")
        self.rules([{"on": "run", "name": REVIEWER, "status": "done", "turn_add": 1}])
        self.failed("the reviewer stopped without a result", n=2)

    def test_findings_that_did_not_pass_submit_fail(self):
        self.rules([self.submits(text="Verdict: approve\n")])
        out = self.review()
        self.assertEqual(out["event"], "failed")
        self.assertIn("not JSON", self.record()["why"])
        self.gone()

    def test_a_start_that_fails_is_recorded(self):
        os.remove(os.path.join(self.e.bin, "hc"))
        self.e.env["PATH"] = self.e.bin + os.pathsep + "/usr/bin" + os.pathsep + "/bin"
        self.assertEqual(self.review()["event"], "failed")
        self.assertIn("hc", self.record()["why"])

    def test_a_permission_dialog_is_waited_through(self):
        self.rules([{"on": "run", "name": REVIEWER, "status": "blocked",
                     "then": [dict(self.submits(), delay=0.5)]}])
        self.assertEqual(self.review()["event"], "review")
        self.assertEqual(self.record()["state"], "done")

    def test_a_dialog_nobody_answers_times_out(self):
        self.rules([{"on": "run", "name": REVIEWER, "status": "blocked"}])
        self.failed("timed out after 1 second", "--timeout", "1")

    def test_a_killed_command_ends_the_agent(self):
        self.rules([{"on": "run", "name": REVIEWER, "status": "working"}])
        env = {k: v for k, v in self.e.env.items() if v is not None}
        p = subprocess.Popen([sys.executable, HSK, "review", "task", self.tasks, "T1"], stdout=subprocess.PIPE,
                             text=True, env=env)
        self.addCleanup(p.kill)
        end = time.time() + 20
        while time.time() < end and not any(r["argv"][:1] == ["get"] and r["argv"][1] == "f1"
                                            for r in self.state().get("log", [])):
            time.sleep(0.05)
        p.send_signal(signal.SIGTERM)
        out = json.loads(p.communicate(timeout=30)[0])
        self.assertEqual((out["event"], self.record()["state"], self.record()["why"]),
                         ("failed", "failed", "the review was stopped"))
        self.gone()

    def test_a_timeout_is_told_in_minutes(self):
        sys.path.insert(0, test_hsk_run.SCRIPTS)
        import hsk
        self.assertEqual([hsk.span(s) for s in (1200, 60, 90, 1)],
                         ["20 minutes", "1 minute", "90 seconds", "1 second"])

    def test_each_finding_quotes_its_line_from_the_commit_it_is_on(self):
        rows = [finding(), finding(side="old"), finding(line=2), finding(line=3), finding(path="absent.txt"),
                finding(path=None), finding(line=None, quote="made up"),
                finding(path="moved.txt", side="old", line=20), finding(path="moved.txt", line=20),
                finding(path="a\u0000b")]
        self.rules([self.submits(rows)])
        self.review()
        self.assertEqual([f["quote"] for f in self.read_findings()["findings"]],
                         ["new one", "one", "two", None, None, None, None, "o19", "changed", None])

    def test_the_reviewer_starts_in_the_tasks_worktree(self):
        wt = os.path.join(self.e.root, "wt")
        self.git("switch", "-q", "main")
        self.git("worktree", "add", "-q", wt, "p/T1")
        write(os.path.join(self.handoffs, ".T1.worktree"), wt + "\n")
        self.rules([self.submits()])
        self.review()
        run = self.reviewer()
        self.assertEqual(os.path.realpath(run[run.index("--cwd") + 1]), os.path.realpath(wt))


if __name__ == "__main__":
    unittest.main()
