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
        self.assertEqual(sorted(out), ["branch", "task", "text", "truncated", "v", "why"])
        self.assertIn("-one\n+two", out["text"])
        self.assertIn("Untracked files, not in this diff:\nnew.txt", out["text"])
        self.assertNotIn("p-briefs", out["text"])

    def test_diff_of_a_task_not_started_says_so(self):
        self.repo()
        self.tasksfile([LINE])
        self.assertEqual(self.hsk("diff", self.tasks, "T1")["why"], "not started yet")


def work(**fields):
    """A tasks-file line of a task in worker group W1."""
    fields = dict({"repo": ".", "tier": "haiku", "effort": "low", "gate": "pr", "status": "waiting",
                   "worker": "W1"}, **fields)
    return " · ".join("%s %s" % kv for kv in fields.items())


PR_URL = "https://github.com/o/r/pull/7"


class FileDiffs(unittest.TestCase):
    """hsk diff --files and --path, on a throwaway repo with group W1's branch p/T1 and no worktree."""

    rules = test_hsk_run.Run.rules
    tasksfile = test_hsk_run.Run.tasksfile
    hsk = test_hsk_run.Run.hsk
    refused = Actions.refused

    def setUp(self):
        test_hsk_run.Run.setUp(self)
        os.makedirs(self.spec_dir)
        self.e.env["HSK_WORKTREES"] = os.path.join(self.e.root, "worktrees")
        self.git("init", "-q", "-b", "main")
        self.base = self.commit({"app.txt": "one\n", "gone.txt": "bye\n",
                                 "old name.txt": "".join("line %d\n" % i for i in range(20))})
        self.git("switch", "-q", "-c", "p/T1")
        write(os.path.join(self.handoffs, ".T1.base"), self.base + "\n")

    def git(self, *args):
        cmd = ["git", "-C", self.spec_dir, "-c", "user.email=a@b", "-c", "user.name=a"] + list(args)
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files, remove=()):
        for name, text in files.items():
            path = os.path.join(self.spec_dir, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
        for name in remove:
            os.remove(os.path.join(self.spec_dir, name))
        self.git("add", "-A", "--", *(list(files) + list(remove)))
        self.git("commit", "-q", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def sidecar(self, n=1, **w):
        write(os.path.join(self.handoffs, ".T%d.watch.json" % n), json.dumps(w))

    def files(self, tid="T1"):
        return self.hsk("diff", self.tasks, tid, "--files")

    def names(self, tid="T1"):
        return sorted(f["path"] for f in self.files(tid)["files"])

    def patch(self, path, res, tid="T1"):
        return self.hsk("diff", self.tasks, tid, "--path", path, "--base", res["base"], "--head", res["head"])

    def mixed(self):
        """Every kind of change, committed on the group's branch, plus edits that are not committed."""
        self.tasksfile([work(pr=PR_URL)])
        renamed = "".join("line %d\n" % i for i in range(19)) + "changed\n"
        head = self.commit({"app.txt": "two\n", "a[1] b.txt": "x\ny\n", "new name.txt": renamed,
                            "blob.bin": b"\0\1\2"}, remove=["gone.txt", "old name.txt"])
        write(os.path.join(self.spec_dir, "app.txt"), "uncommitted\n")
        write(os.path.join(self.spec_dir, "untracked.txt"), "u\n")
        return head

    def test_files_lists_every_kind_of_change_and_no_uncommitted_one(self):
        head = self.mixed()
        res = self.files()
        self.assertEqual((res["v"], res["task"], res["branch"], res["pr"], res["base"], res["head"],
                          res["foreign_branch"], res["why"]),
                         (1, "T1", "p/T1", PR_URL, self.base, head, False, None))
        rows = {f["path"]: (f["status"], f["old_path"], f["added"], f["removed"], f["binary"])
                for f in res["files"]}
        self.assertEqual(rows, {"app.txt": ("modified", None, 1, 1, False),
                                "a[1] b.txt": ("added", None, 2, 0, False),
                                "gone.txt": ("deleted", None, 0, 1, False),
                                "new name.txt": ("renamed", "old name.txt", 1, 1, False),
                                "blob.bin": ("added", None, 0, 0, True)})

    def test_path_patches_one_file_and_shows_a_rename_as_one(self):
        self.mixed()
        res = self.files()
        out = self.patch("new name.txt", res)
        self.assertEqual((out["v"], out["task"], out["path"], out["truncated"], out["why"]),
                         (1, "T1", "new name.txt", False, None))
        self.assertIn("rename from old name.txt\nrename to new name.txt", out["text"])
        self.assertIn("-line 19\n+changed", out["text"])
        text = self.patch("app.txt", res)["text"]
        self.assertIn("-one\n+two", text)
        self.assertNotIn("uncommitted", text)
        self.assertEqual(text.count("diff --git"), 1)
        self.assertEqual(self.patch("a[1] b.txt", res)["text"].count("diff --git"), 1)
        self.assertIn("deleted file", self.patch("gone.txt", res)["text"])
        self.assertIn("Binary files", self.patch("blob.bin", res)["text"])
        self.assertEqual(self.patch("untracked.txt", res)["why"], "no changes")

    def test_a_group_pr_shows_earlier_and_later_tasks_commits(self):
        first = self.commit({"first.txt": "1\n"})
        self.commit({"second.txt": "2\n"})
        later = self.commit({"later.txt": "3\n"})
        self.tasksfile([work(status="done", head=first), work(status="done", head=first, pr=PR_URL),
                        work(status="running")])
        self.assertEqual(self.names("T2"), ["first.txt", "later.txt", "second.txt"])
        self.assertEqual(self.files("T2")["head"], later)

    def test_without_a_pr_it_starts_where_the_group_stood(self):
        first = self.commit({"first.txt": "1\n"})
        second = self.commit({"second.txt": "2\n"})
        self.tasksfile([work(status="done", head=first), work(status="running")])
        self.assertEqual(self.names("T2"), ["second.txt"])
        self.assertEqual(self.names("T1"), ["first.txt"])  # passed: its recorded head, not the branch
        res = self.files("T2")
        self.assertEqual((res["base"], res["head"], res["pr"]), (first, second, None))

    def test_what_the_base_branch_brought_in_is_not_the_prs_change(self):
        self.tasksfile([work(pr=PR_URL)])
        self.commit({"mine.txt": "m\n"})
        self.git("switch", "-q", "main")
        theirs = self.commit({"theirs.txt": "t\n"})
        self.git("update-ref", "refs/remotes/origin/main", theirs)
        self.git("switch", "-q", "p/T1")
        self.git("merge", "-q", "--no-edit", "main")
        self.assertEqual(self.names(), ["mine.txt", "theirs.txt"])  # no base_ref recorded
        self.sidecar(base_ref="nowhere")
        self.assertEqual(self.files()["base"], self.base)
        self.sidecar(base_ref="main", head_ref="p/T1")
        self.assertEqual(self.names(), ["mine.txt"])
        self.assertEqual(self.files()["base"], theirs)
        # Landed as a merge commit: the base branch holds the head, so the group's base counts again.
        self.git("update-ref", "refs/remotes/origin/main", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.files()["base"], self.base)

    def test_a_merged_pr_takes_the_recorded_head_sha_then_the_branch_then_the_head(self):
        by_sha = self.commit({"sha.txt": "1\n"})
        by_branch = self.commit({"branch.txt": "2\n"})
        self.tasksfile([work(status="done", pr=PR_URL, merged="2026-01-01T00:00:00Z", head=by_sha)])
        self.sidecar(head_sha=by_sha)
        self.assertEqual(self.files()["head"], by_sha)
        self.sidecar(head_sha="f" * 40)
        self.assertEqual(self.files()["head"], by_branch)
        self.git("switch", "-q", "main")
        self.git("branch", "-q", "-D", "p/T1")
        self.assertEqual(self.files()["head"], by_sha)

    def test_foreign_branch_is_a_pr_head_that_is_not_the_groups_branch(self):
        self.tasksfile([work(pr=PR_URL)])
        self.sidecar(head_ref="someone/else")
        self.assertTrue(self.files()["foreign_branch"])
        self.sidecar(head_ref="p/T1")
        self.assertFalse(self.files()["foreign_branch"])

    def test_a_removed_worktree_falls_back_to_the_main_repo(self):
        self.tasksfile([work(pr=PR_URL)])
        self.commit({"mine.txt": "m\n"})
        write(os.path.join(self.handoffs, ".T1.worktree"), os.path.join(self.e.root, "removed") + "\n")
        self.assertEqual(self.names(), ["mine.txt"])

    def test_a_repo_that_is_a_subfolder_still_patches_by_the_listed_path(self):
        self.commit({"sub/in.txt": "i\n", "out.txt": "o\n"})
        self.tasksfile([work(repo="sub", pr=PR_URL)])
        res = self.files()
        self.assertEqual(sorted(f["path"] for f in res["files"]), ["out.txt", "sub/in.txt"])
        self.assertIn("+i", self.patch("sub/in.txt", res)["text"])
        self.assertIn("+o", self.patch("out.txt", res)["text"])

    def test_the_kits_specs_and_plans_are_left_out(self):
        self.tasksfile([work(pr=PR_URL)])
        self.commit({"plans/p-note.md": "secret\n", "specs/p-spec.md": "secret\n", "mine.txt": "m\n"})
        res = self.files()
        self.assertEqual([f["path"] for f in res["files"]], ["mine.txt"])
        for path in ("plans/p-note.md", "specs/p-spec.md"):
            out = self.patch(path, res)
            self.assertEqual((out["text"], out["why"]), ("", "no changes"))

    def test_every_file_of_a_large_pr_is_listed_and_one_large_patch_is_cut(self):
        self.tasksfile([work(pr=PR_URL)])
        # A new file's patch has 6 lines before its first added one.
        self.commit({"a.txt": "x\n" * 4000, "b.txt": "x\n" * 4994, "c.txt": "x\n" * 4995})
        res = self.files()
        self.assertEqual([(f["path"], f["added"]) for f in res["files"]],
                         [("a.txt", 4000), ("b.txt", 4994), ("c.txt", 4995)])
        self.assertFalse(self.patch("a.txt", res)["truncated"])
        out = self.patch("b.txt", res)
        self.assertEqual((out["truncated"], len(out["text"].split("\n"))), (False, 5000))
        out = self.patch("c.txt", res)
        self.assertEqual((out["truncated"], len(out["text"].split("\n"))), (True, 5000))
        plain = self.hsk("diff", self.tasks, "T1")
        self.assertEqual(plain["why"], "not started yet")  # plain diff still goes by the task's attempts

    def test_why_there_is_nothing_to_show(self):
        self.tasksfile([work(pr=PR_URL)])
        res = self.files()
        self.assertEqual((res["files"], res["why"], res["base"], res["head"], res["branch"], res["pr"]),
                         ([], "no changes", self.base, self.base, "p/T1", PR_URL))
        gone = "its branch or base commit is gone"
        out = self.patch("app.txt", dict(res, head="f" * 40))
        self.assertEqual((out["text"], out["why"]), ("", gone))
        write(os.path.join(self.handoffs, ".T1.base"), "f" * 40 + "\n")
        self.assertEqual((self.files()["why"], self.files()["base"]), (gone, None))
        os.remove(os.path.join(self.handoffs, ".T1.base"))
        self.assertEqual(self.files()["why"], gone)
        self.tasksfile([work(status="running")])  # no PR, no recorded base
        self.assertEqual(self.files()["why"], "no recorded commit to go back to")
        self.tasksfile([work(repo="absent")])
        self.assertEqual((self.files()["why"], self.files()["files"]), ("not a git repo", []))
        self.assertEqual(self.patch("app.txt", res)["why"], "not a git repo")

    def test_options_that_do_not_go_together_are_refused(self):
        self.tasksfile([work(pr=PR_URL)])
        ends = ["--base", "a", "--head", "b"]
        for args in (["--files", "--path", "x"], ["--files", "--base", "a"], ["--files", "--head", "b"],
                     ["--path", "x"], ["--path", "x", "--base", "a"], ["--path", "x", "--head", "b"],
                     ["--path", "", "--files"], ends, ["--base", "a"]):
            self.assertIn("--", self.refused("diff", self.tasks, "T1", *args), args)


if __name__ == "__main__":
    unittest.main()
