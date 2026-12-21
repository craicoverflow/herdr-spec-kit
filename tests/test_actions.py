"""The control room's task actions and its diff: hsk stop T<n>, escalate and diff."""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_hsk_run  # noqa: E402  (the module, so its tests are not collected again here)
from test_hsk import write  # noqa: E402

LINE = "repo . · tier haiku · effort low · gate cmd:true · status pending"


class Actions(unittest.TestCase):
    setUp = test_hsk_run.Run.setUp
    rules = test_hsk_run.Run.rules
    state = test_hsk_run.Run.state
    tasksfile = test_hsk_run.Run.tasksfile
    handoff = test_hsk_run.Run.handoff
    report = test_hsk_run.Run.report
    task = test_hsk_run.Run.task
    hsk = test_hsk_run.Run.hsk

    def working(self):
        self.tasksfile([LINE])
        self.rules([{"on": "run", "name": "^t1-", "status": "working"}])
        self.hsk("dispatch", self.tasks, "T1")

    def refused(self, *args):
        code, _, err = self.e.hsk(*args)
        self.assertEqual(code, 1, err)
        return err

    def repo(self):
        os.makedirs(self.spec_dir, exist_ok=True)
        git = ["git", "-C", self.spec_dir, "-c", "user.email=a@b", "-c", "user.name=a"]
        subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
        write(os.path.join(self.spec_dir, "app.txt"), "one\n")
        subprocess.run(git + ["add", "app.txt"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "x"], check=True)
        self.e.env["HSK_WORKTREES"] = os.path.join(self.e.root, "worktrees")

    def test_stop_ends_one_tasks_agent_and_blocks_it(self):
        self.working()
        out = self.hsk("stop", self.tasks, "T1")
        self.assertEqual(out, {"ok": True, "task": "T1", "status": "blocked", "ended": ["f1"]})
        self.assertEqual(self.state()["removed"], ["f1"])
        t = self.task(1)
        self.assertEqual((t["status"], t.get("term")), ("blocked", None))
        self.assertFalse(os.path.exists(os.path.join(self.plans, ".p.pause")))
        self.assertIn("no agent to stop", self.refused("stop", self.tasks, "T1"))

    def test_a_wait_on_a_stopped_task_is_stale_not_a_failure(self):
        import time
        self.working()
        env = {k: v for k, v in self.e.env.items() if v is not None}
        wait = subprocess.Popen([sys.executable, os.path.join(test_hsk_run.SCRIPTS, "hsk.py"),
                                 "wait", self.tasks, "T1"], stdout=subprocess.PIPE, text=True, env=env)
        self.addCleanup(wait.kill)
        time.sleep(0.5)
        self.hsk("stop", self.tasks, "T1")
        self.assertEqual(json.loads(wait.communicate(timeout=30)[0]), {"event": "stale", "task": "T1"})

    def test_escalate_ends_the_agent_and_dispatches_one_tier_up(self):
        self.working()
        s = self.state()
        s["rules"] = [{"on": "run", "name": "^t1-", "status": "working"}]
        s["terminals"] = {"f1": {"name": "t1-t1", "argv": [], "cwd": None, "parent": "t0", "notify": False,
                                 "state": "live", "status": "working", "kind": None, "msg": None, "turn": 0}}
        with open(self.fake, "w") as f:
            json.dump(s, f)
        out = self.hsk("escalate", self.tasks, "T1")
        self.assertEqual((out["event"], out["attempt"], out["class"]), ("escalated", "sonnet:low", "asked"))
        self.assertIn("f1", self.state()["removed"])
        self.assertEqual(self.task(1)["status"], "running")
        argv = self.state()["terminals"][out["term"]]["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertIn("the person asked for it", argv[-1])

    def test_a_command_outside_herdr_finds_hc_and_claude_by_the_coordinators_path(self):
        """A timer or the Herdr app starts with a PATH that has neither."""
        self.working()
        before = self.e.env["PATH"]
        env = os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "env.json")
        with open(env) as f:
            self.assertEqual(json.load(f)["PATH"], before)
        bare = {"PATH": "/usr/bin:/bin", "HC_TERMINAL_ID": None, "CLAUDE_CODE_SESSION_ID": None}
        code, out, err = self.e.hsk("escalate", self.tasks, "T1", env=bare)
        self.assertEqual((code, out and out["event"]), (0, "escalated"), err)
        argv = self.state()["terminals"][out["term"]]["argv"]
        path = [a for a in argv if a.startswith("PATH=")][0]
        self.assertTrue(path.startswith("PATH=/usr/bin:/bin:"))
        self.assertIn(self.e.bin, path)
        self.assertEqual(self.task(1)["owner"], "tick")
        with open(env) as f:  # what runs outside Herdr never replaces it
            self.assertEqual(json.load(f)["PATH"], before)

    def test_escalate_refuses_a_task_that_never_started_or_is_at_the_top(self):
        self.tasksfile([LINE.replace("status pending", "status blocked")])
        self.assertIn("never started", self.refused("escalate", self.tasks, "T1"))
        self.tasksfile([LINE.replace("status pending", "status blocked · attempts opus:low")])
        self.assertIn("top tier", self.refused("escalate", self.tasks, "T1"))

    def test_diff_shows_commits_edits_and_new_files_of_the_task(self):
        self.repo()
        self.working()
        self.assertEqual(self.hsk("diff", self.tasks, "T1")["why"], "no changes yet")
        wt = [r["argv"] for r in self.state()["log"] if r["argv"][:1] == ["run"]][0]
        wt = wt[wt.index("--cwd") + 1]
        write(os.path.join(wt, "app.txt"), "two\n")
        write(os.path.join(wt, "new.txt"), "new\n")
        out = self.hsk("diff", self.tasks, "T1")
        self.assertEqual((out["branch"], out["why"], out["truncated"]), ("p/T1", None, False))
        self.assertIn("-one\n+two", out["text"])
        self.assertIn("Untracked files, not in this diff:\nnew.txt", out["text"])
        self.assertNotIn("p-briefs", out["text"])

    def test_diff_of_a_task_not_started_says_so(self):
        self.repo()
        self.tasksfile([LINE])
        self.assertEqual(self.hsk("diff", self.tasks, "T1")["why"], "not started yet")


if __name__ == "__main__":
    unittest.main()
