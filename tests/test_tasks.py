"""Tests for skills/run/scripts/tasks.py.

Run from the repo root: python3 -m unittest discover -s tests -v
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "skills", "run", "scripts", "tasks.py")

# The twelve task lines of a real run (plans/hc-peer-messaging-tasks.md), copied verbatim.
REAL_LINES = r"""- [x] [[hc-peer-messaging-plan#Task 1]] · T1 · repo . · tier sonnet · gate manual · status done · attempts sonnet>sonnet · tab tbd25fbc1d727c9bc0e96539c7694dfd6d · term t7f · started 2026-12-01T21:39:12Z
- [x] [[hc-peer-messaging-plan#Task 2]] · T2 · repo . · tier sonnet · gate cmd:grep -q 'review: ' skills/review/SKILL.md && grep -q 'Drafter' skills/review/SKILL.md · status done · attempts sonnet · tab tb27f1dc3ba50f92c8d992163779689211 · term t78 · started 2026-12-01T21:20:09Z
- [x] [[hc-peer-messaging-plan#Task 3]] · T3 · repo . · tier sonnet · gate cmd:grep -q 'blocked: ' skills/build/SKILL.md && grep -q 'gate: pass' skills/build/SKILL.md · status done · attempts sonnet · tab tbb8587cf22b985c15d01da886e1142fda · term t79 · started 2026-12-01T21:20:33Z
- [ ] [[hc-peer-messaging-plan#Task 4]] · T4 · repo . · tier haiku · gate cmd:! grep -q 'space <id>' skills/plan/SKILL.md && grep -q 'tab <id>' skills/plan/SKILL.md && grep -q 'started <ISO' skills/plan/SKILL.md · status done · attempts haiku>haiku · tab tb85ca97f0a48bf07bd3f1e730eb24b3e6 · term t7c · started 2026-12-01T21:35:20Z
- [x] [[hc-peer-messaging-plan#Task 5]] · T5 · needs T4 · repo . · tier opus · gate cmd:grep -q 'Coordinator: \$HC_TERMINAL_ID' skills/run/SKILL.md && grep -q 'tab.close' skills/run/SKILL.md · status done · attempts opus · tab tb6e9143738650a4c6bb68204aeccd15aa · term t7d · started 2026-12-01T21:35:47Z
- [x] [[hc-peer-messaging-plan#Task 6]] · T6 · needs T3, T5 · repo . · tier opus · gate cmd:grep -q 'reason' skills/run/SKILL.md && grep -q 'blocked: ' skills/run/SKILL.md · status done · attempts opus · tab tbee0dfbe8e40e747c2fadbbfde64d4b19 · term t7k · started 2026-12-01T21:40:44Z
- [x] [[hc-peer-messaging-plan#Task 7]] · T7 · needs T1, T2 · repo . · tier opus · gate cmd:grep -q 'Coordinator: \$HC_TERMINAL_ID' skills/spec/SKILL.md && grep -q '(Recommended)' skills/spec/SKILL.md && grep -q 'dispatch.md' skills/spec/SKILL.md · status done · attempts opus · tab tbf07a423536d4207b94b9e15723371082 · term t7m · started 2026-12-01T21:45:19Z
- [x] [[hc-peer-messaging-plan#Task 8]] · T8 · needs T1, T2, T7 · repo . · tier opus · gate cmd:grep -q 'Drafter: \$HC_TERMINAL_ID' skills/spec/SKILL.md && grep -q 'pane.split' skills/spec/SKILL.md && grep -q 'review: ' skills/spec/SKILL.md && grep -q 'done: ' skills/spec/SKILL.md · status done · attempts opus · tab tbabd6ed3fcc7029b51abc176d4b478309 · term t7n · started 2026-12-01T21:46:59Z
- [x] [[hc-peer-messaging-plan#Task 9]] · T9 · needs T7, T8 · repo . · tier sonnet · gate cmd:grep -q '\[review\]' config.example.toml && grep -q 'tab.new' README.md · status done · attempts sonnet · tab tb99c4e5da73bb1a07367ec8106a43e5d4 · term t7p · started 2026-12-01T21:47:53Z
- [ ] [[hc-peer-messaging-plan#Task 10]] · T10 · needs T5, T6, T7, T8, T9 · repo . · tier sonnet · gate cmd:sh -c 'test -z "$(grep -rnE "space\.(new|close)" skills README.md | grep -viE "never|red flag|forbid")" && ! grep -q "space <id>" skills/plan/SKILL.md' · status done · attempts sonnet · tab tb17eb428b5caa6a60b93dad489ec3372e · term t7q · started 2026-12-01T21:48:28Z
- [x] [[hc-peer-messaging-plan#Task 11]] · T11 · needs T10 · repo . · tier opus · gate manual · status done · attempts opus · tab tba317e4d35d6e58deedd0f47d218b31d5 · term t7r · started 2026-12-01T21:49:05Z
- [x] T12 · needs T11 · repo . · tier sonnet · gate cmd:grep -q 'Write tool' skills/spec/SKILL.md && grep -q 'Write tool' skills/build/SKILL.md && grep -q 'agent_timeout_minutes' config.example.toml · status done · attempts sonnet · tab tb1d96d4f8ef27f852a571bba63682738e · term t81 · started 2026-12-01T21:58:30Z
"""

T10_GATE = (
    """sh -c 'test -z "$(grep -rnE "space\\.(new|close)" skills README.md | """
    """grep -viE "never|red flag|forbid")" && ! grep -q "space <id>" skills/plan/SKILL.md'"""
)

GOOD_BRIEF = "# T{n}: Task\n\nDo it.\n\n## Gate\npr\n\n## Handoff\nWrite your handoff to x.\n"


def header(status="approved", prefix="x"):
    return (
        "---\ntype: tasks\ntitle: Test\nstatus: %s\ncreated: 2026-12-02\n"
        'spec: "[[%s-spec]]"\nplan: "[[%s-plan]]"\n---\n\n# Tasks: Test\n\n' % (status, prefix, prefix)
    )


def line(n, rest, checked=False, prefix="x", link="new"):
    box = "[x]" if checked else "[ ]"
    if link == "new":
        ln = "[[%s-briefs/T%d]] · " % (prefix, n)
    elif link == "old":
        ln = "[[%s-plan#Task %d]] · " % (prefix, n)
    else:
        ln = ""
    return "- %s %sT%d · %s\n" % (box, ln, n, rest)


class Fixture:
    """A spec folder in a temp dir with plans/<prefix>-tasks.md and briefs."""

    def __init__(self, test, body, status="approved", prefix="x", briefs=None, raw=None):
        self.root = tempfile.mkdtemp(prefix="tasks-test-")
        test.addCleanup(shutil.rmtree, self.root)
        self.worktrees = os.path.join(self.root, "worktrees")
        prev_wt = os.environ.get("HSK_WORKTREES")
        os.environ["HSK_WORKTREES"] = self.worktrees

        def restore_wt():
            if prev_wt is None:
                os.environ.pop("HSK_WORKTREES", None)
            else:
                os.environ["HSK_WORKTREES"] = prev_wt
        test.addCleanup(restore_wt)
        self.plans = os.path.join(self.root, "plans")
        os.makedirs(os.path.join(self.plans, prefix + "-briefs"))
        self.path = os.path.join(self.plans, prefix + "-tasks.md")
        self.prefix = prefix
        text = raw if raw is not None else header(status, prefix) + body
        with open(self.path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        for n in briefs or []:
            self.write_brief(n, GOOD_BRIEF.format(n=n))

    def write_brief(self, n, text):
        p = os.path.join(self.plans, self.prefix + "-briefs", "T%d.md" % n)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)

    def text(self):
        with open(self.path, encoding="utf-8", newline="") as f:
            return f.read()


def run(*args, env=None):
    p = subprocess.run(
        [sys.executable, SCRIPT] + list(args), capture_output=True, text=True, encoding="utf-8",
        env=env,
    )
    out = json.loads(p.stdout) if p.stdout.strip() else None
    return p.returncode, out, p.stderr


def setget(*args, env=None):
    """`set`, then the whole task from `get` (set prints only what changed)."""
    code, out, err = run("set", *args, env=env)
    if code != 0:
        return code, out, err
    code, task, err2 = run("get", args[0], args[1], env=env)
    return code, task, err + err2


class RealFixture(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture(
            self, None, prefix="hc-peer-messaging",
            raw=header(prefix="hc-peer-messaging") + REAL_LINES,
            briefs=range(1, 13),
        )

    def test_parses_twelve_tasks(self):
        for n in range(1, 13):
            code, task, err = run("get", self.fx.path, "T%d" % n)
            self.assertEqual(code, 0, err)
            self.assertEqual(task["id"], "T%d" % n)
            self.assertEqual(task["n"], n)

    def test_t12_has_no_link(self):
        _, task, _ = run("get", self.fx.path, "T12")
        self.assertIsNone(task["link"])
        self.assertEqual(task["needs"], [{"id": "T11", "kind": "pr-ready"}])

    def test_old_link_and_needs_with_spaces(self):
        _, task, _ = run("get", self.fx.path, "T6")
        self.assertEqual(task["link"], "[[hc-peer-messaging-plan#Task 6]]")
        self.assertEqual([x["id"] for x in task["needs"]], ["T3", "T5"])
        self.assertEqual(task["attempts"], ["opus"])

    def test_gate_commands_parsed_whole(self):
        _, task, _ = run("get", self.fx.path, "T10")
        self.assertEqual(task["gate"], {"kind": "cmd", "cmd": T10_GATE})
        _, task, _ = run("get", self.fx.path, "T9")
        self.assertEqual(
            task["gate"]["cmd"],
            r"grep -q '\[review\]' config.example.toml && grep -q 'tab.new' README.md",
        )

    def test_set_on_one_task_preserves_every_other_byte(self):
        before = self.fx.text().split("\n")
        code, task, err = setget(self.fx.path, "T3", "status=running")
        self.assertEqual(code, 0, err)
        self.assertFalse(task["checked"])
        after = self.fx.text().split("\n")
        self.assertEqual(len(before), len(after))
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        self.assertEqual(len(changed), 1)
        self.assertIn("· T3 ·", after[changed[0]])
        self.assertEqual(
            after[changed[0]], before[changed[0]].replace("- [x]", "- [ ]").replace(
                "status done", "status running"))

    def test_lint_reports_t4_t10_t12(self):
        code, out, _ = run("lint", self.fx.path)
        self.assertEqual(code, 2)
        self.assertFalse(out["ok"])
        joined = "\n".join(out["errors"])
        self.assertRegex(joined, r"T4: .*(box|tick)")
        self.assertRegex(joined, r"T10: .*(box|tick)")
        self.assertRegex(joined, r"T12: .*link")
        self.assertEqual(len(out["errors"]), 3, out["errors"])

    def test_next_complete(self):
        code, out, _ = run("next", self.fx.path)
        self.assertEqual(code, 0)
        self.assertEqual(out["state"], "complete")


class Next(unittest.TestCase):
    def nxt(self, body, *extra, status="approved"):
        fx = Fixture(self, body, status=status)
        return run("next", fx.path, *extra)

    def test_draft_exits_3(self):
        code, _, err = self.nxt(line(1, "repo . · tier haiku · gate pr · status pending"),
                                status="draft")
        self.assertEqual(code, 3)
        self.assertIn("approved", err)

    def test_ready_first_line_not_lowest_number(self):
        body = (
            line(1, "repo . · tier haiku · gate pr · status done", checked=True)
            + line(10, "needs T1 · repo . · tier haiku · gate pr · status pending")
            + line(2, "needs T1@pr-ready · repo . · tier haiku · gate pr · status pending")
            + line(3, "needs T2 · repo . · tier haiku · gate pr · status pending")
        )
        code, out, _ = self.nxt(body)
        self.assertEqual(code, 0)
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["task"]["id"], "T10")
        self.assertEqual(out["pending"], 3)

    def test_running_wins(self):
        body = (
            line(1, "repo . · tier haiku · gate pr · status pending")
            + line(4, "repo . · tier haiku · gate pr · status running · term t9")
            + line(3, "repo . · tier haiku · gate pr · status running · term t8")
            + line(5, "repo . · tier haiku · gate pr · status blocked")
        )
        _, out, _ = self.nxt(body)
        self.assertEqual(out["state"], "running")
        self.assertEqual(out["task"]["id"], "T4")
        self.assertEqual(out["running"], ["T4", "T3"])
        self.assertEqual(out["blocked"], ["T5"])

    def test_blocked_offers_nothing(self):
        body = (
            line(1, "repo . · tier haiku · gate pr · status pending")
            + line(2, "repo . · tier haiku · gate pr · status blocked")
        )
        _, out, _ = self.nxt(body)
        self.assertEqual(out["state"], "blocked")
        self.assertIsNone(out["task"])

    def test_wait(self):
        body = (
            line(1, "repo . · tier haiku · gate manual · status waiting")
            + line(2, "needs T1 · repo . · tier haiku · gate pr · status pending")
        )
        _, out, _ = self.nxt(body)
        self.assertEqual(out["state"], "wait")
        self.assertEqual(out["waiting"], ["T1"])
        self.assertEqual(out["merge_pending"], [])

    def test_complete(self):
        _, out, _ = self.nxt(line(1, "repo . · tier haiku · gate pr · status done", checked=True))
        self.assertEqual(out["state"], "complete")
        self.assertIsNone(out["task"])
        self.assertEqual(out["pending"], 0)

    def merged_body(self):
        return (
            line(1, "repo . · tier haiku · gate pr · status done · pr https://f/1", checked=True)
            + line(2, "repo . · tier haiku · gate pr · status running")
            + line(3, "needs T1@merged · repo . · tier haiku · gate pr · status pending")
            + line(4, "needs T1@merged, T2 · repo . · tier haiku · gate pr · status pending")
        )

    def test_merged_without_flag(self):
        body = self.merged_body().replace("status running", "status done")
        body = body.replace("- [ ] [[x-briefs/T2]]", "- [x] [[x-briefs/T2]]")
        _, out, _ = self.nxt(body)
        self.assertEqual(out["state"], "wait")
        self.assertEqual(
            out["merge_pending"],
            [{"id": "T3", "needs": "T1", "pr": "https://f/1"},
             {"id": "T4", "needs": "T1", "pr": "https://f/1"}],
        )

    def test_merge_pending_skips_task_with_other_unmet_needs(self):
        body = self.merged_body().replace("status running", "status waiting")
        _, out, _ = self.nxt(body)
        self.assertEqual(out["state"], "wait")
        self.assertEqual([m["id"] for m in out["merge_pending"]], ["T3"])

    def test_merged_with_flag(self):
        body = self.merged_body().replace("status running", "status waiting")
        _, out, _ = self.nxt(body, "--merged", "T1")
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["task"]["id"], "T3")

    def test_unknown_needs_exits_2(self):
        code, _, err = self.nxt(line(1, "needs T9 · repo . · tier haiku · gate pr · status pending"))
        self.assertEqual(code, 2)
        self.assertIn("T9", err)


class Set(unittest.TestCase):
    def setUp(self):
        body = (
            line(1, "repo . · tier haiku · gate pr · status pending · color blue")
            + line(2, "repo . · tier sonnet · gate pr · status running · attempts sonnet · tab tb1",
                   link="old")
        )
        self.fx = Fixture(self, body)

    def test_done_ticks_and_other_unticks(self):
        _, task, _ = setget(self.fx.path, "T1", "status=done")
        self.assertTrue(task["checked"])
        self.assertIn("- [x] [[x-briefs/T1]] · T1 ·", self.fx.text())
        _, task, _ = setget(self.fx.path, "T1", "status=blocked")
        self.assertFalse(task["checked"])
        self.assertIn("- [ ] [[x-briefs/T1]] · T1 ·", self.fx.text())

    def test_dispatch_record_order_and_started_now(self):
        code, task, err = setget(self.fx.path, "T1", "started=now", "term=t6w", "tab=tb9",
                              "attempts=+haiku", "status=running")
        self.assertEqual(code, 0, err)
        self.assertRegex(task["started"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertIsInstance(task["elapsed_seconds"], int)
        self.assertLess(task["elapsed_seconds"], 60)
        ln = [l for l in self.fx.text().split("\n") if "· T1 ·" in l][0]
        self.assertRegex(
            ln,
            r"^- \[ \] \[\[x-briefs/T1\]\] · T1 · repo \. · tier haiku · gate pr · status running"
            r" · color blue · attempts haiku · tab tb9 · term t6w · started \S+Z$",
        )

    def test_attempts_append_and_replace(self):
        _, task, _ = setget(self.fx.path, "T2", "attempts=+sonnet")
        self.assertEqual(task["attempts"], ["sonnet", "sonnet"])
        self.assertIn("attempts sonnet>sonnet", self.fx.text())
        _, task, _ = setget(self.fx.path, "T2", "attempts=opus")
        self.assertEqual(task["attempts"], ["opus"])

    def test_empty_value_removes_segment(self):
        _, task, _ = setget(self.fx.path, "T2", "tab=")
        self.assertIsNone(task["tab"])
        self.assertNotIn("tab tb1", self.fx.text())
        self.assertIn("[[x-plan#Task 2]] · T2 · repo . · tier sonnet · gate pr · status running"
                      " · attempts sonnet\n", self.fx.text())

    def test_owner_is_recorded_after_attempts_and_before_term(self):
        code, task, err = setget(self.fx.path, "T1", "owner=t5", "term=t6w",
                              "status=running", "attempts=+haiku")
        self.assertEqual(code, 0, err)
        self.assertEqual(task["owner"], "t5")
        self.assertIn("· attempts haiku · owner t5 · term t6w", self.fx.text())

    def test_refuses_plan_owned_keys(self):
        before = self.fx.text()
        for kv in ("tier=opus", "gate=manual", "repo=../b", "needs=T2", "tier="):
            code, _, _ = setget(self.fx.path, "T1", "status=done", kv)
            self.assertEqual(code, 1, kv)
        self.assertEqual(self.fx.text(), before)

    def test_refuses_bad_values(self):
        before = self.fx.text()
        for kv in ("status=finished", "attempts=+gpt", "attempts=haiku>big", "started=yesterday"):
            code, _, _ = setget(self.fx.path, "T1", kv)
            self.assertEqual(code, 1, kv)
        self.assertEqual(self.fx.text(), before)

    def test_unknown_task(self):
        code, _, err = setget(self.fx.path, "T7", "status=done")
        self.assertEqual(code, 1)
        self.assertIn("T7", err)
        code, _, _ = run("get", self.fx.path, "T7")
        self.assertEqual(code, 1)

    def test_unknown_segment_and_links_preserved(self):
        setget(self.fx.path, "T1", "status=running")
        setget(self.fx.path, "T2", "status=done", "pr=https://f/2")
        text = self.fx.text()
        self.assertIn("· status running · color blue\n", text)
        self.assertIn("- [x] [[x-plan#Task 2]] · T2 ·", text)
        self.assertIn("· pr https://f/2\n", text)

    def test_crlf_preserved(self):
        raw = header().replace("\n", "\r\n") + line(
            1, "repo . · tier haiku · gate pr · status pending").replace("\n", "\r\n")
        fx = Fixture(self, None, raw=raw)
        setget(fx.path, "T1", "status=done")
        self.assertEqual(fx.text(), raw.replace("- [ ]", "- [x]").replace("pending", "done"))


class Lint(unittest.TestCase):
    CLEAN = (
        line(1, "repo ../app · tier haiku · gate cmd:pnpm test -- a.test.ts · status pending")
        + line(2, "needs T1 · repo . · tier sonnet · gate manual · status pending")
        + line(3, "needs T1@merged, T2 · repo . · tier opus · gate pr · status done", checked=True)
    )

    def lint(self, body, briefs=(1, 2, 3), keep_sizing=False):
        fx = Fixture(self, body, status="draft", briefs=briefs)
        code, out, _ = run("lint", fx.path)
        if not keep_sizing:
            # Most lint tests are not about the sizing card, whose absence only warns.
            out["warnings"] = [w for w in out["warnings"] if "'## Sizing' card" not in w]
        return code, out, fx

    def test_clean(self):
        code, out, _ = self.lint(self.CLEAN)
        self.assertEqual((code, out["ok"], out["errors"]), (0, True, []))

    def test_task_object_carries_doc_paths(self):
        fx = Fixture(self, self.CLEAN, status="draft", briefs=(1,))
        _, task, _ = run("get", fx.path, "T1")
        self.assertEqual(task["tasks"], fx.path)
        self.assertIsNone(task["spec"])
        self.assertIsNone(task["plan"])
        specs = os.path.join(os.path.dirname(os.path.dirname(fx.path)), "specs")
        os.makedirs(specs)
        spec = os.path.join(specs, "x-spec.md")
        with open(spec, "w") as f:
            f.write("s\n")
        _, task, _ = run("get", fx.path, "T1")
        self.assertEqual(task["spec"], spec)

    def test_missing_effort_warns_on_every_tier_but_passes(self):
        code, out, _ = self.lint(self.CLEAN)
        self.assertEqual(code, 0)
        self.assertEqual(len(out["warnings"]), 3)
        self.assertTrue(all("no effort segment; the task will run with no --effort flag" in w
                            for w in out["warnings"]))
        self.assertTrue(any(w.startswith("T1: ") for w in out["warnings"]))

    def test_haiku_with_effort_is_accepted(self):
        body = line(1, "repo . · tier haiku · effort medium · gate pr · status pending")
        code, out, fx = self.lint(body, briefs=(1,))
        self.assertEqual((code, out), (0, {"ok": True, "errors": [], "warnings": []}))
        _, task, _ = run("get", fx.path, "T1")
        self.assertEqual(task["effort"], "medium")

    def test_group_with_mixed_tiers_warns(self):
        body = (line(1, "worker W1 · repo . · tier haiku · effort medium · gate cmd:true · status pending")
                + line(2, "needs T1 · worker W1 · repo . · tier sonnet · effort medium · gate pr · status pending"))
        code, out, _ = self.lint(body, briefs=(1, 2))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["warnings"], ["W1: tasks mix tiers (T1 haiku, T2 sonnet); the group runs on its highest tier"])

    def test_group_with_one_tier_does_not_warn(self):
        body = (line(1, "worker W1 · repo . · tier sonnet · effort low · gate cmd:true · status pending")
                + line(2, "needs T1 · worker W1 · repo . · tier sonnet · effort high · gate pr · status pending"))
        code, out, _ = self.lint(body, briefs=(1, 2))
        self.assertEqual((code, out["warnings"]), (0, []))

    def test_haiku_low_warns(self):
        body = line(1, "repo . · tier haiku · effort low · gate pr · status pending")
        code, out, _ = self.lint(body, briefs=(1,))
        self.assertEqual(code, 0)
        self.assertEqual(out["warnings"], ["T1: Haiku at low may skip checks"])

    def test_haiku_attempt_with_effort_lints_clean(self):
        body = line(1, "repo . · tier haiku · effort medium · gate pr · status running"
                       " · attempts haiku:high>sonnet:medium")
        code, out, _ = self.lint(body, briefs=(1,))
        self.assertEqual((code, out["errors"]), (0, []))

    def test_effort_segment_valid_and_exposed(self):
        body = line(1, "repo . · tier opus · effort low · gate pr · status pending")
        code, out, fx = self.lint(body, briefs=(1,))
        self.assertEqual((code, out), (0, {"ok": True, "errors": [], "warnings": []}))
        _, task, _ = run("get", fx.path, "T1")
        self.assertEqual(task["effort"], "low")

    def test_bad_effort_fails(self):
        body = (line(1, "repo . · tier opus · effort huge · gate pr · status pending")
                + line(2, "repo . · tier haiku · effort huge · gate pr · status pending"))
        code, out, _ = self.lint(body, briefs=(1, 2))
        self.assertEqual(code, 2)
        self.assertEqual(len(out["errors"]), 2)

    def test_attempts_may_record_effort(self):
        body = line(1, "repo . · tier opus · gate pr · status running · attempts opus:low>opus:medium")
        code, out, fx = self.lint(body, briefs=(1,))
        self.assertEqual(code, 0, out)
        _, task, _ = run("get", fx.path, "T1")
        self.assertEqual(task["attempts"], ["opus:low", "opus:medium"])
        code, _, err = setget(fx.path, "T1", "attempts=+opus:high")
        self.assertEqual(code, 0, err)
        self.assertIn("attempts opus:low>opus:medium>opus:high", fx.text())
        code, _, _ = setget(fx.path, "T1", "attempts=+opus:turbo")
        self.assertEqual(code, 1)

    def test_brief_naming_spec_fails(self):
        fx = Fixture(self, self.CLEAN, briefs=(1, 2, 3))
        fx.write_brief(2, GOOD_BRIEF.format(n=2) + "Read specs/x-spec.md first.\n")
        code, out, _ = run("lint", fx.path)
        self.assertEqual(code, 2)
        self.assertEqual(len(out["errors"]), 1)
        self.assertTrue(out["errors"][0].startswith("T2: "))

    def test_brief_naming_plan_fails(self):
        fx = Fixture(self, self.CLEAN, briefs=(1, 2, 3))
        fx.write_brief(1, GOOD_BRIEF.format(n=1) + "See plans/x-plan.md.\n")
        code, out, _ = run("lint", fx.path)
        self.assertEqual(code, 2)
        self.assertTrue(out["errors"][0].startswith("T1: "))

    def test_missing_brief_fails(self):
        code, out, _ = self.lint(self.CLEAN, briefs=(1, 3))
        self.assertEqual(code, 2)
        self.assertRegex(out["errors"][0], r"^T2: .*brief")

    def test_brief_without_handoff_fails(self):
        fx = Fixture(self, self.CLEAN, briefs=(1, 2, 3))
        fx.write_brief(3, "# T3\n\nNo handoff here.\n")
        code, out, _ = run("lint", fx.path)
        self.assertEqual(code, 2)
        self.assertRegex(out["errors"][0], r"^T3: .*Handoff")

    def test_cycle_fails(self):
        body = (
            line(1, "needs T2 · repo . · tier haiku · gate pr · status pending")
            + line(2, "needs T1 · repo . · tier haiku · gate pr · status pending")
        )
        code, out, _ = self.lint(body, briefs=(1, 2))
        self.assertEqual(code, 2)
        self.assertTrue(any("cycle" in e for e in out["errors"]), out["errors"])

    def test_missing_fields_and_bad_values(self):
        body = (
            line(1, "repo . · tier gpt · gate pr · status pending")
            + line(2, "tier haiku · gate · status later")
            + line(3, "repo . · tier haiku · gate cmd:echo a · b · status pending")
        )
        code, out, _ = self.lint(body)
        self.assertEqual(code, 2)
        joined = "\n".join(out["errors"])
        self.assertIn("T1: ", joined)
        self.assertRegex(joined, r"T2: .*repo")
        self.assertRegex(joined, r"T2: .*gate")
        self.assertRegex(joined, r"T2: .*status")
        self.assertRegex(joined, r"T3: .*·")

    def test_checked_but_not_done(self):
        code, out, _ = self.lint(
            line(1, "repo . · tier haiku · gate pr · status pending", checked=True), briefs=(1,))
        self.assertEqual(code, 2)
        self.assertRegex(out["errors"][0], r"^T1: ")

    def test_duplicate_id(self):
        body = line(1, "repo . · tier haiku · gate pr · status pending") * 2
        code, out, _ = self.lint(body, briefs=(1,))
        self.assertEqual(code, 2)
        self.assertTrue(any("duplicate" in e for e in out["errors"]), out["errors"])


class Recovery(unittest.TestCase):
    """A dispatch that never started (trust dialog) is undone; a reset task has no stale fields."""

    def setUp(self):
        body = line(1, "repo . · tier sonnet · gate pr · status running · attempts haiku>sonnet"
                       " · tab tb1 · term t6 · started 2026-12-02T08:23:56Z")
        self.fx = Fixture(self, body)

    def test_attempts_minus_drops_last(self):
        code, task, err = setget(self.fx.path, "T1", "status=blocked", "attempts=-",
                              "tab=", "term=", "started=")
        self.assertEqual(code, 0, err)
        self.assertEqual(task["attempts"], ["haiku"])
        self.assertIsNone(task["tab"])
        self.assertTrue(self.fx.text().endswith(
            "T1 · repo . · tier sonnet · gate pr · status blocked · attempts haiku\n"))

    def test_attempts_minus_on_last_entry_removes_segment(self):
        setget(self.fx.path, "T1", "attempts=haiku")
        _, task, _ = setget(self.fx.path, "T1", "attempts=-")
        self.assertEqual(task["attempts"], [])
        self.assertNotIn("attempts", self.fx.text())

    def test_pending_clears_owner(self):
        setget(self.fx.path, "T1", "owner=t5")
        _, task, _ = setget(self.fx.path, "T1", "status=pending")
        self.assertIsNone(task["owner"])
        self.assertNotIn("owner", self.fx.text())

    def test_pending_clears_tab_term_started(self):
        _, task, _ = setget(self.fx.path, "T1", "status=pending")
        self.assertEqual((task["tab"], task["term"], task["started"]), (None, None, None))
        self.assertEqual(task["attempts"], ["haiku", "sonnet"])
        self.assertTrue(self.fx.text().endswith(
            "status pending · attempts haiku>sonnet\n"))

    def test_running_creates_handoffs_folder(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · status pending"))
        folder = os.path.join(fx.plans, "x-handoffs")
        self.assertFalse(os.path.isdir(folder))
        setget(fx.path, "T1", "status=running")
        self.assertTrue(os.path.isdir(folder))


class Repos(unittest.TestCase):
    def test_lists_repos_with_trust(self):
        body = (
            line(1, "repo ./app · tier haiku · gate pr · status pending")
            + line(2, "repo /opt/web · tier haiku · gate pr · status pending")
            + line(3, "repo app · tier haiku · gate pr · status pending")
        )
        fx = Fixture(self, body)
        app = os.path.join(fx.root, "app")
        cfg = os.path.join(fx.root, "cfg")
        os.makedirs(cfg)
        with open(os.path.join(cfg, ".claude.json"), "w") as f:
            json.dump({"projects": {app: {"hasTrustDialogAccepted": True},
                                    "/opt/web": {"hasTrustDialogAccepted": False}}}, f)
        env = dict(os.environ, CLAUDE_CONFIG_DIR=cfg)
        code, out, err = run("repos", fx.path, env=env)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, {"repos": [
            {"repo_abs": app, "tasks": ["T1", "T3"], "trusted": True, "ask_rules": []},
            {"repo_abs": "/opt/web", "tasks": ["T2"], "trusted": False, "ask_rules": []},
        ]})

    def test_no_claude_config(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · status pending"))
        env = dict(os.environ, CLAUDE_CONFIG_DIR=os.path.join(fx.root, "missing"))
        code, out, _ = run("repos", fx.path, env=env)
        self.assertEqual(code, 0)
        self.assertFalse(out["repos"][0]["trusted"])


class RepoAbs(unittest.TestCase):
    def test_forms(self):
        body = (
            line(1, "repo . · tier haiku · gate pr · status pending")
            + line(2, "repo ../app · tier haiku · gate pr · status pending")
            + line(3, "repo /opt/code/app · tier haiku · gate pr · status pending")
            + line(4, "repo ~/x · tier haiku · gate pr · status pending")
        )
        fx = Fixture(self, body)
        got = {n: run("get", fx.path, "T%d" % n)[1] for n in (1, 2, 3, 4)}
        root = os.path.realpath(fx.root)
        self.assertEqual(os.path.realpath(got[1]["repo_abs"]), root)
        self.assertEqual(os.path.realpath(got[2]["repo_abs"]),
                         os.path.join(os.path.dirname(root), "app"))
        self.assertEqual(got[3]["repo_abs"], "/opt/code/app")
        self.assertEqual(got[4]["repo_abs"], os.path.join(os.path.expanduser("~"), "x"))
        self.assertEqual(got[2]["repo"], "../app")
        self.assertEqual(
            os.path.realpath(got[2]["brief"]), os.path.join(root, "plans", "x-briefs", "T2.md"))
        self.assertEqual(
            os.path.realpath(got[2]["handoff"]),
            os.path.join(root, "plans", "x-handoffs", "T2.md"))
        self.assertFalse(got[2]["handoff_exists"])


class WorkerTests(unittest.TestCase):
    def run_cli(self, *args, env=None):
        r = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, text=True,
                           env=env)
        return r.returncode, (json.loads(r.stdout) if r.stdout.startswith("{") else None)

    def grouped(self, second="gate pr", extra="", first="gate cmd:true"):
        body = line(1, "worker W1 · repo ../app · tier haiku · %s · status pending" % first)
        body += line(2, "needs T1 · worker W1 · repo ../app · tier sonnet · %s · status pending" % second)
        return Fixture(self, body + extra, briefs=[1, 2, 3])

    def test_group_shares_branch_tier_and_agent(self):
        f = self.grouped()
        _, out = self.run_cli("lint", f.path)
        self.assertEqual(out["errors"], [])
        self.run_cli("set", f.path, "T1", "status=running", "attempts=+sonnet", "term=t7")
        self.run_cli("set", f.path, "T1", "status=done")
        _, out = self.run_cli("next", f.path)
        task = out["task"]
        self.assertEqual((task["id"], task["group"]), ("T2", ["T1", "T2"]))
        self.assertEqual((task["branch"], task["worker_term"]), ("x/T1", "t7"))
        self.assertEqual((task["worker_tier"], task["last_in_group"]), ("sonnet", True))

    def test_escalation_raises_the_group_tier(self):
        f = self.grouped()
        self.run_cli("set", f.path, "T1", "attempts=+opus")
        _, out = self.run_cli("get", f.path, "T2")
        self.assertEqual(out["worker_tier"], "opus")

    def test_worker_effort_is_the_group_max(self):
        f = self.grouped()
        self.run_cli("set", f.path, "T1", "attempts=+sonnet:high")
        _, out = self.run_cli("get", f.path, "T2")
        self.assertEqual(out["worker_effort"], "high")

    def test_haiku_attempt_with_effort_is_accepted(self):
        f = self.grouped()
        code, _ = self.run_cli("set", f.path, "T1", "attempts=+haiku:high")
        self.assertEqual(code, 0)
        _, out = self.run_cli("get", f.path, "T1")
        self.assertEqual(out["attempts"], ["haiku:high"])

    def test_next_task_follows_the_escalated_agent(self):
        f = self.grouped()
        self.run_cli("set", f.path, "T1", "term=t7", "owner=t1")
        self.run_cli("set", f.path, "T1", "term=t9", "owner=t2", "status=done")
        out = self.run_cli("get", f.path, "T2")[1]
        self.assertEqual((out["worker_term"], out["worker_owner"]), ("t9", "t2"))

    def test_lint_rejects_bad_groups(self):
        cases = [
            (self.grouped(first="gate pr"), "only the last task"),
            (self.grouped(extra=line(3, "needs T2 · worker W1 · repo ../web · tier haiku · gate pr · status pending"),
                          second="gate cmd:true"), "one repo"),
            (self.grouped(extra=line(3, "repo ../app · tier haiku · gate pr · status pending")
                          + line(4, "needs T2 · worker W1 · repo ../app · tier haiku · gate pr · status pending"),
                          second="gate cmd:true"), "consecutive"),
        ]
        for f, message in cases:
            code, out = self.run_cli("lint", f.path)
            self.assertEqual(code, 2)
            self.assertTrue(any(message in e for e in out["errors"]), (message, out["errors"]))

    def test_accepted_only_after_done_and_still_satisfies_needs(self):
        f = self.grouped()
        code, _ = self.run_cli("set", f.path, "T1", "status=accepted")
        self.assertEqual(code, 1)
        self.run_cli("set", f.path, "T1", "status=done")
        _, out = self.run_cli("set", f.path, "T1", "status=accepted")
        self.assertTrue(out["checked"])
        _, out = self.run_cli("next", f.path)
        self.assertEqual((out["task"]["id"], out["unaccepted"]), ("T2", []))


class GroupOrderTests(unittest.TestCase):
    run_cli = WorkerTests.run_cli

    def errors(self, body):
        f = Fixture(self, body, briefs=[1, 2, 3])
        return self.run_cli("lint", f.path)[1]["errors"], f

    def task(self, n, needs="", worker="W1", status="pending"):
        rest = ("needs %s · " % needs if needs else "") + ("worker %s · " % worker if worker else "")
        return line(n, rest + "repo app · tier haiku · gate cmd:true · status " + status,
                    checked=status == "done")

    def test_lint_requires_each_member_to_need_the_one_before(self):
        errors, _ = self.errors(self.task(1) + self.task(2))
        self.assertTrue(any("must need T1" in e for e in errors), errors)

    def test_lint_rejects_needing_a_later_task(self):
        errors, _ = self.errors(self.task(1, needs="T2", worker="") + self.task(2, worker=""))
        self.assertEqual(errors, [])
        errors, _ = self.errors(self.task(1, needs="T2") + self.task(2, needs="T1"))
        self.assertTrue(any("does not run before it" in e for e in errors), errors)

    def test_lint_rejects_other_bad_needs_and_ids(self):
        errors, _ = self.errors(self.task(1, worker="") + self.task(2)
                                + self.task(3, needs="T2, T1@merged"))
        self.assertTrue(any("only the first" in e for e in errors), errors)
        errors, _ = self.errors(self.task(1, worker="w-1"))
        self.assertTrue(any("bad worker" in e for e in errors), errors)

    def test_next_never_runs_a_member_before_an_earlier_one(self):
        _, f = self.errors(self.task(1, needs="T3@merged", worker="") + self.task(2, needs="T1")
                           + self.task(3))
        self.assertIsNone(self.run_cli("next", f.path)[1]["task"])

    def test_next_finishes_a_started_group_first(self):
        _, f = self.errors(self.task(1, worker="") + self.task(2, status="done")
                           + self.task(3, needs="T2"))
        self.assertEqual(self.run_cli("next", f.path)[1]["task"]["id"], "T3")


class GitAndGateTests(unittest.TestCase):
    run_cli = WorkerTests.run_cli

    def setUp(self):
        body = line(1, "repo app · tier haiku · gate cmd:echo out; test -f ok · status pending")
        self.f = Fixture(self, body, briefs=[1])
        self.repo = os.path.join(self.f.root, "app")
        self.wt = None
        os.mkdir(self.repo)
        self.init()
        self.commit("base")

    @property
    def active(self):
        return self.wt or self.repo

    def init(self):
        self.main_git("init", "-q", "-b", "main")
        for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"),
                           ("commit.gpgsign", "false")):
            self.main_git("config", key, value)

    def main_git(self, *args):
        return subprocess.run(["git", "-C", self.repo] + list(args), check=True,
                              capture_output=True, text=True).stdout.strip()

    def git(self, *args):
        return subprocess.run(["git", "-C", self.active] + list(args), check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                 "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", message)

    def branch(self, f=None, tid="T1", *extra):
        code, out = self.run_cli("branch", (f or self.f).path, tid, *extra)
        if code == 0 and out.get("worktree"):
            self.wt = out["worktree"]
        return code, out

    def test_branch_then_restore(self):
        code, out = self.branch()
        expected = os.path.join(self.f.worktrees, "app", "x-T1")
        self.assertEqual((code, out["branch"], out["worktree"], out["created"]),
                         (0, "x/T1", expected, True))
        self.assertEqual(self.main_git("branch", "--show-current"), "main")
        self.assertEqual(self.git("branch", "--show-current"), "x/T1")
        self.assertEqual(self.run_cli("get", self.f.path, "T1")[1]["worktree"], expected)
        code, r = self.run_cli("restore", self.f.path, "T1")
        self.assertEqual((code, r["restored"]), (0, expected))
        self.assertFalse(os.path.exists(expected))
        self.assertIsNone(self.run_cli("get", self.f.path, "T1")[1]["worktree"])
        self.assertEqual(self.main_git("branch", "--show-current"), "main")

    def test_untracked_files_do_not_block(self):
        with open(os.path.join(self.repo, "coverage"), "w") as h:
            h.write("x")
        code, out = self.branch()
        self.assertEqual(code, 0)
        with open(os.path.join(out["worktree"], "scratch"), "w") as h:
            h.write("x")
        self.assertEqual(self.run_cli("restore", self.f.path, "T1")[0], 0)

    def test_branch_leaves_dirty_main_repo_untouched_and_restore_refuses_dirty_worktree(self):
        path = os.path.join(self.repo, "a")
        with open(path, "w") as h:
            h.write("clean")
        self.main_git("add", "a")
        self.commit("a")
        with open(path, "w") as h:
            h.write("changed-in-main")
        code, out = self.branch()
        self.assertEqual(code, 0)
        with open(path) as h:
            self.assertEqual(h.read(), "changed-in-main")
        self.assertEqual(self.read("a"), "clean")
        self.write("a", "dirty-in-worktree")
        self.assertEqual(self.run_cli("restore", self.f.path, "T1")[0], 4)
        self.assertTrue(os.path.isdir(out["worktree"]))
        self.git("checkout", "--", "a")
        self.assertEqual(self.run_cli("restore", self.f.path, "T1")[0], 0)
        self.assertFalse(os.path.exists(out["worktree"]))

    def test_spec_folder_that_is_the_repo(self):
        f = Fixture(self, line(1, "repo . · tier haiku · gate pr · status pending"), briefs=[1])
        self.repo = f.root
        self.wt = None
        self.init()
        self.main_git("add", "plans")
        self.commit("plans")
        self.run_cli("set", f.path, "T1", "attempts=+haiku")
        code, out = self.branch(f)
        self.assertEqual(code, 0)
        self.assertNotEqual(os.path.realpath(out["worktree"]), os.path.realpath(f.root))
        self.assertEqual(self.main_git("branch", "--show-current"), "main")
        self.assertEqual(self.run_cli("restore", f.path, "T1")[0], 0)

    def test_branch_again_reuses_worktree_and_keeps_detached_main_head(self):
        self.main_git("switch", "-q", "--detach")
        sha = self.main_git("rev-parse", "HEAD")
        _, first = self.branch()
        _, second = self.branch()
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["worktree"], second["worktree"])
        self.assertEqual(self.run_cli("restore", self.f.path, "T1")[1]["restored"], first["worktree"])
        self.assertEqual(self.main_git("rev-parse", "HEAD"), sha)

    def write(self, name, text="x"):
        path = os.path.join(self.active, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.active, name)) as f:
            return f.read()

    def reset(self, tid="T1", f=None):
        code, out = self.run_cli("reset", (f or self.f).path, tid)
        return code, out

    def start(self):
        self.wt = None
        self.write("app", "base")
        self.main_git("add", "app")
        self.commit("app")
        base = self.main_git("rev-parse", "HEAD")
        self.branch()
        return base

    def test_reset_keeps_commits_and_changes_on_a_backup(self):
        base = self.start()
        self.commit("T1: bad")
        bad = self.git("rev-parse", "HEAD")
        self.write("app", "dirty")
        self.write("staged")
        self.git("add", "staged")
        self.write("scratch")
        code, out = self.reset()
        self.assertEqual((code, out["to"], out["backup"], out["uncommitted"], out["untracked"]),
                         (0, base, "x/T1-failed-1", True, ["scratch"]))
        self.assertEqual(self.git("rev-parse", "HEAD"), base)
        self.assertEqual(self.read("app"), "base")
        self.assertEqual(self.read("scratch"), "x")
        self.assertEqual(self.git("show", "x/T1-failed-1:app"), "dirty")
        self.assertEqual(self.git("show", "x/T1-failed-1:staged"), "x")
        self.git("merge-base", "--is-ancestor", bad, "x/T1-failed-1")
        self.assertEqual(self.git("stash", "list"), "")

    def test_reset_with_only_uncommitted_changes(self):
        self.start()
        self.write("app", "dirty")
        out = self.reset()[1]
        self.assertEqual((out["backup"], self.read("app")), ("x/T1-failed-1", "base"))

    def assert_refused(self, why, f=None, tid="T1"):
        before = (self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"),
                  self.git("branch", "--list"))
        code, out = self.reset(tid, f)
        self.assertEqual((code, out["reset"]), (0, False))
        self.assertIn(why, out["reason"])
        self.assertEqual(before, (self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"),
                                  self.git("branch", "--list")))

    def test_reset_refuses_pushed_commits_on_any_remote(self):
        self.start()
        self.commit("T1: pushed")
        bare = os.path.join(self.f.root, "up.git")
        subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
        self.git("remote", "add", "upstream", bare)
        self.git("push", "-q", "upstream", "x/T1")
        self.assert_refused("pushed")
        # As in a single-branch clone: pushed, with no tracking ref.
        self.git("update-ref", "-d", "refs/remotes/upstream/x/T1")
        self.assert_refused("pushed to upstream")
        self.git("remote", "set-url", "upstream", bare + "-gone")
        self.assert_refused("cannot ask")

    def test_reset_refuses_a_merge_in_progress(self):
        self.start()
        self.git("branch", "other")
        self.commit("T1: work")
        self.git("switch", "-q", "other")
        self.write("o")
        self.git("add", "o")
        self.commit("o")
        self.git("switch", "-q", "x/T1")
        self.git("merge", "-q", "--no-commit", "--no-ff", "other")
        self.assert_refused("in progress")

    def test_reset_refuses_a_commit_that_is_no_longer_in_the_branch(self):
        self.start()
        with open(os.path.join(os.path.dirname(self.f.path), "x-handoffs", ".T1.base"), "w") as f:
            f.write("0" * 40)
        self.assert_refused("does not exist")

    def in_repo(self, ignored=False, commit_plans=False):
        f = Fixture(self, line(1, "repo . · tier haiku · gate pr · status pending"), briefs=[1])
        self.repo = f.root
        self.wt = None
        self.init()
        if ignored:
            self.write(".gitignore", "plans/\n")
            self.main_git("add", ".gitignore")
        self.write("app", "base")
        self.main_git("add", "app")
        if commit_plans:
            self.main_git("add", "plans")
        self.commit("base")
        self.branch(f)
        return f

    def test_reset_never_rewrites_committed_plans(self):
        f = self.in_repo()
        self.write("plans/x-tasks.md", "worker copy\n")
        self.git("add", "-A")
        self.commit("T1: committed everything")
        self.assert_refused("specs or plans", f)
        self.assertTrue(os.path.exists(f.path))

    def test_reset_with_gitignored_plans(self):
        f = self.in_repo(ignored=True)
        self.write("app", "dirty")
        code, out = self.reset(f=f)
        self.assertEqual((code, out["reset"], self.read("app")), (0, True, "base"))
        self.assertTrue(os.path.exists(f.path))

    def test_backup_never_holds_the_tasks_file_edits(self):
        f = self.in_repo(commit_plans=True)
        self.run_cli("set", f.path, "T1", "attempts=+haiku")
        self.write("plans/x-tasks.md", self.read("plans/x-tasks.md") + "\n")
        self.write("app", "dirty")
        self.write("new")
        self.git("add", "-N", "new")
        out = self.reset(f=f)[1]
        self.assertTrue(out["reset"], out)
        self.assertEqual(self.git("diff", "--name-only", "HEAD", out["backup"]).split(), ["app", "new"])
        with open(f.path) as h:
            self.assertIn("attempts haiku", h.read())

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "needs a non-root user")
    def test_failed_reset_puts_everything_back(self):
        self.wt = None
        self.write("a", "base")
        self.write("app", "base")
        self.write("locked/f", "base")
        self.main_git("add", "-A")
        self.commit("base files")
        self.branch()
        self.write("a", "committed")
        self.write("locked/f", "committed")
        self.git("add", "-A")
        self.commit("T1: change")
        head = self.git("rev-parse", "HEAD")
        self.write("app", "dirty")
        locked = os.path.join(self.wt, "locked")
        os.chmod(locked, 0o555)  # passes every check, then git cannot replace locked/f
        self.addCleanup(os.chmod, locked, 0o755)
        code, _ = self.reset()
        self.assertEqual(code, 4)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual((self.read("a"), self.read("app"), self.read("locked/f")),
                         ("committed", "dirty", "committed"))
        self.assertEqual(self.git("diff", "--name-only", "HEAD").split(), ["app"])

    def test_reset_refuses_to_overwrite_a_file_that_stopped_being_tracked(self):
        self.wt = None
        self.write("config", "base")
        self.main_git("add", "config")
        self.commit("config")
        self.branch()
        self.git("rm", "-q", "--cached", "config")
        self.commit("T1: untrack")
        self.write("config", "local")
        self.assert_refused("no longer tracked")
        self.assertEqual(self.read("config"), "local")

    def test_reset_works_with_relative_diffs_in_a_subfolder(self):
        body = line(1, "repo app/sub · tier haiku · gate pr · status pending")
        f = Fixture(self, body)
        self.repo = os.path.join(f.root, "app")
        self.wt = None
        os.mkdir(self.repo)
        self.init()
        self.main_git("config", "diff.relative", "true")
        self.write("sub/a", "base")
        self.main_git("add", "-A")
        self.commit("base")
        _, out = self.branch(f)
        self.assertTrue(out["worktree"].endswith(os.path.join("app", "x-T1", "sub")))
        self.write("a", "dirty")
        self.assertTrue(self.reset(f=f)[1]["reset"])
        self.assertEqual(self.read("a"), "base")

    def test_legacy_prev_file_still_restores_in_place_branch(self):
        self.main_git("switch", "-q", "-c", "x/T1")
        handoffs = os.path.join(os.path.dirname(self.f.path), "x-handoffs")
        os.makedirs(handoffs, exist_ok=True)
        with open(os.path.join(handoffs, ".T1.prev"), "w") as h:
            h.write("main\n")
        self.assertEqual(self.run_cli("restore", self.f.path, "T1")[1]["restored"], "main")
        self.assertEqual(self.main_git("branch", "--show-current"), "main")

    def test_reset_needs_the_commit_of_every_passed_task(self):
        body = (line(1, "worker W1 · repo app · tier haiku · gate cmd:true · status done", checked=True)
                + line(2, "needs T1 · worker W1 · repo app · tier haiku · gate pr · status pending"))
        f = Fixture(self, body)
        self.repo = os.path.join(f.root, "app")
        self.wt = None
        os.mkdir(self.repo)
        self.init()
        self.commit("base")
        self.branch(f, "T2")
        self.assert_refused("no recorded commit", f, "T2")

    def test_first_attempt_records_a_fresh_base_and_later_attempts_keep_it(self):
        self.start()
        self.commit("mine")
        mine = self.git("rev-parse", "HEAD")
        self.branch()  # attempts still empty: fresh run updates base to mine
        self.run_cli("set", self.f.path, "T1", "attempts=+haiku")
        self.commit("attempt-1")
        self.branch()  # attempts non-empty: keeps base at mine
        self.assertEqual(self.reset()[1]["to"], mine)
        self.assertEqual(self.run_cli("restore", self.f.path, "T1")[1]["restored"], self.wt)

    def test_done_records_the_commit(self):
        self.branch()
        self.commit("T1: work")
        sha = self.git("rev-parse", "HEAD")
        out = self.run_cli("set", self.f.path, "T1", "status=done")[1]
        self.assertEqual(out["changed"]["head"], sha)

    def test_gate_timeout_and_missing_repo(self):
        f = Fixture(self, line(1, "repo . · tier haiku · gate cmd:sleep 30 · status pending"))
        code, out = self.run_cli("gate", f.path, "T1", "--timeout", "1")
        self.assertEqual((code, out["exit"]), (5, 124))
        f = Fixture(self, line(1, "repo nope · tier haiku · gate cmd:true · status pending"))
        self.assertEqual(self.run_cli("gate", f.path, "T1")[0], 1)

    def test_gate_runs_in_worktree_and_logs_output(self):
        self.branch()
        code, out = self.run_cli("gate", self.f.path, "T1")
        self.assertEqual((code, out["passed"]), (5, False))
        with open(out["log"]) as f:
            self.assertEqual(f.read(), "out\n")
        with open(out["tail"]) as f:
            self.assertIn("out", f.read())
        # Putting `ok` only in the main repo does not pass the worktree gate; putting it in the worktree does.
        open(os.path.join(self.repo, "ok"), "w").close()
        self.assertEqual(self.run_cli("gate", self.f.path, "T1")[0], 5)
        open(os.path.join(self.wt, "ok"), "w").close()
        code, out = self.run_cli("gate", self.f.path, "T1")
        self.assertEqual((code, out["passed"]), (0, True))

    def test_merged_cleanup_removes_worktree_via_set_and_next(self):
        body = (line(1, "worker W1 · repo app · tier haiku · gate cmd:true · status done", checked=True)
                + line(2, "needs T1 · worker W1 · repo app · tier haiku · gate pr · status done · "
                       "pr https://github.com/o/r/pull/1", checked=True))
        f = Fixture(self, body, briefs=[1, 2])
        self.repo = os.path.join(f.root, "app")
        self.wt = None
        os.mkdir(self.repo)
        self.init()
        self.commit("base")
        _, b = self.branch(f, "T1")
        wt = b["worktree"]
        self.write("dirty_untracked")
        self.assertTrue(os.path.isdir(wt))
        self.run_cli("set", f.path, "T2", "merged=now")
        self.assertFalse(os.path.exists(wt))
        # Also via `tasks next --merged T2`.
        _, b2 = self.branch(f, "T1")
        self.assertTrue(os.path.isdir(b2["worktree"]))
        f2 = Fixture(self, line(1, "repo app · tier haiku · gate pr · status done · pr https://github.com/o/r/pull/2",
                                checked=True)
                     + line(2, "needs T1@merged · repo app · tier haiku · gate cmd:true · status pending"),
                     briefs=[1, 2])
        repo2 = os.path.join(f2.root, "app")
        os.mkdir(repo2)
        self.repo = repo2
        self.wt = None
        self.init()
        self.commit("base")
        _, b3 = self.branch(f2, "T1")
        self.assertTrue(os.path.isdir(b3["worktree"]))
        self.run_cli("next", f2.path, "--merged", "T1")
        self.assertFalse(os.path.exists(b3["worktree"]))

    def test_herdr_config_worktrees_directory_and_repo_basename_collision(self):
        custom_wt = os.path.join(self.f.root, "custom-herdr-wt")
        herdr_cfg = os.path.join(self.f.root, "herdr.toml")
        with open(herdr_cfg, "w") as h:
            h.write('[worktrees]\ndirectory = "%s"\n' % custom_wt)
        env = dict(os.environ, HERDR_CONFIG_PATH=herdr_cfg)
        env.pop("HSK_WORKTREES", None)
        code, out = self.run_cli("branch", self.f.path, "T1", env=env)
        self.assertEqual((code, out["worktree"]), (0, os.path.join(custom_wt, "app", "x-T1")))
        # Second independent repo also named `app` gets a disambiguated parent directory.
        other_root = os.path.join(self.f.root, "org2")
        os.makedirs(os.path.join(other_root, "plans"))
        other_repo = os.path.join(other_root, "app")
        os.mkdir(other_repo)
        subprocess.run(["git", "-C", other_repo, "init", "-q", "-b", "main"], check=True)
        subprocess.run(["git", "-C", other_repo, "-c", "user.name=t", "-c", "user.email=t@e",
                        "commit", "-q", "--allow-empty", "-m", "base"], check=True)
        other_tasks = os.path.join(other_root, "plans", "x-tasks.md")
        with open(other_tasks, "w") as h:
            h.write(header() + line(1, "repo app · tier haiku · gate pr · status pending"))
        code2, out2 = self.run_cli("branch", other_tasks, "T1", env=env)
        self.assertEqual(code2, 0)
        self.assertNotEqual(out2["worktree"], out["worktree"])
        self.assertTrue(out2["worktree"].startswith(os.path.join(custom_wt, "app-")))
        self.assertTrue(os.path.isdir(out["worktree"]) and os.path.isdir(out2["worktree"]))

    def test_repos_lists_ask_rules(self):
        os.mkdir(os.path.join(self.repo, ".claude"))
        with open(os.path.join(self.repo, ".claude", "settings.json"), "w") as f:
            json.dump({"permissions": {"ask": ["Bash(rm -rf*)"]}}, f)
        env = dict(os.environ, CLAUDE_CONFIG_DIR=self.f.root)
        _, out = self.run_cli("repos", self.f.path, env=env)
        self.assertEqual(out["repos"][0]["ask_rules"], ["Bash(rm -rf*)"])


class GateRule(unittest.TestCase):
    """The `pr` gate rule lookup: session beats folder beats machine default; none when nothing exists."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="gate-home-")
        self.addCleanup(shutil.rmtree, self.home)
        self.cfg = os.path.join(self.home, ".config")
        self.gates = os.path.join(self.cfg, "herdr-spec-kit", "gates")
        self.env = dict(os.environ, HOME=self.home, XDG_CONFIG_HOME=self.cfg)
        self.repo = os.path.join(self.home, "code", "example.com", "org", "app")
        os.makedirs(self.repo)

    def tasks(self, header_extra="", repo=None):
        raw = header().replace("status: approved\n", "status: approved\n" + header_extra)
        raw += line(1, "repo %s · tier sonnet · gate pr · status pending" % (repo or self.repo))
        return Fixture(self, "", raw=raw, briefs=[1])

    def rule(self, *parts):
        p = os.path.join(self.gates, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write("example rule {pr}\n")
        return p

    def resolve(self, fx, *extra):
        code, out, err = run("gate-rule", fx.path, "T1", *extra, env=self.env)
        self.assertEqual(code, 0, err)
        return out

    def test_none_when_no_file_exists(self):
        self.assertEqual(self.resolve(self.tasks()), {"source": "none", "path": None})

    def test_machine_default(self):
        p = self.rule("pr.md")
        self.assertEqual(self.resolve(self.tasks()), {"source": "machine", "path": p})

    def test_folder_beats_machine(self):
        self.rule("pr.md")
        p = self.rule("folders", "code", "example.com", "org", "app", "pr.md")
        self.assertEqual(self.resolve(self.tasks()), {"source": "folder", "path": p})

    def test_folder_rule_on_a_parent_folder_applies(self):
        p = self.rule("folders", "code", "example.com", "org", "pr.md")
        self.assertEqual(self.resolve(self.tasks()), {"source": "folder", "path": p})

    def test_nearest_folder_wins(self):
        self.rule("folders", "code", "example.com", "org", "pr.md")
        p = self.rule("folders", "code", "example.com", "org", "app", "pr.md")
        self.assertEqual(self.resolve(self.tasks())["path"], p)

    def test_other_repo_does_not_match_folder_rule(self):
        self.rule("folders", "code", "example.com", "org", "app", "pr.md")
        other = os.path.join(self.home, "code", "example.com", "org", "other")
        os.makedirs(other)
        self.assertEqual(self.resolve(self.tasks(repo=other))["source"], "none")

    def test_header_override_beats_folder_and_machine(self):
        self.rule("pr.md")
        self.rule("folders", "code", "example.com", "org", "app", "pr.md")
        mine = os.path.join(self.home, "mine.md")
        open(mine, "w").write("x")
        out = self.resolve(self.tasks("gate_override: %s\n" % mine))
        self.assertEqual(out, {"source": "session", "path": mine})

    def test_header_override_relative_to_tasks_file(self):
        fx = self.tasks("gate_override: gate.md\n")
        mine = os.path.join(fx.plans, "gate.md")
        open(mine, "w").write("x")
        self.assertEqual(self.resolve(fx), {"source": "session", "path": mine})

    def test_flag_beats_header(self):
        a, b = (os.path.join(self.home, n) for n in ("a.md", "b.md"))
        for p in (a, b):
            open(p, "w").write("x")
        out = self.resolve(self.tasks("gate_override: %s\n" % a), "--gate-file", b)
        self.assertEqual(out, {"source": "session", "path": b})

    def test_missing_session_file_does_not_fall_back(self):
        self.rule("pr.md")
        out = self.resolve(self.tasks("gate_override: nope.md\n"))
        self.assertEqual((out["source"], out["path"]), ("session", None))
        self.assertTrue(out["missing"].endswith("nope.md"))

    APP = ("folders", "code", "example.com", "org", "app")

    def test_toml_none_when_no_file_exists(self):
        self.rule("pr.md")
        self.assertEqual(self.resolve(self.tasks(), "--toml"), {"source": "none", "path": None})

    def test_toml_machine_then_folder_then_session(self):
        fx_plain = self.tasks()
        machine = self.rule("pr.toml")
        self.assertEqual(self.resolve(fx_plain, "--toml"), {"source": "machine", "path": machine})
        self.rule("folders", "code", "example.com", "org", "pr.toml")
        folder = self.rule(*self.APP, "pr.toml")
        self.assertEqual(self.resolve(fx_plain, "--toml"), {"source": "folder", "path": folder})
        mine = os.path.join(self.home, "mine.toml")
        open(mine, "w").write("")
        fx = self.tasks("gate_override: %s\n" % mine)
        self.assertEqual(self.resolve(fx, "--toml"), {"source": "session", "path": mine})
        flag = os.path.join(self.home, "flag.toml")
        open(flag, "w").write("")
        self.assertEqual(self.resolve(fx, "--toml", "--gate-file", flag), {"source": "session", "path": flag})

    def test_toml_ignores_md_session_and_md_ignores_toml_session(self):
        md = self.rule(*self.APP, "pr.md")
        toml = self.rule(*self.APP, "pr.toml")
        mine = os.path.join(self.home, "mine.md")
        open(mine, "w").write("x")
        fx = self.tasks("gate_override: %s\n" % mine)
        self.assertEqual(self.resolve(fx, "--toml"), {"source": "folder", "path": toml})
        self.assertEqual(self.resolve(self.tasks(), "--gate-file", os.path.join(self.home, "x.toml")),
                         {"source": "folder", "path": md})

    def test_toml_missing_session_file_does_not_fall_back(self):
        self.rule("pr.toml")
        self.rule(*self.APP, "pr.toml")
        out = self.resolve(self.tasks("gate_override: nope.toml\n"), "--toml")
        self.assertEqual((out["source"], out["path"]), ("session", None))
        self.assertTrue(out["missing"].endswith("nope.toml"))

    def test_toml_gate_override_does_not_hide_folder_pr_md(self):
        p = self.rule(*self.APP, "pr.md")
        fx = self.tasks("gate_override: policy.toml\n")
        self.assertEqual(self.resolve(fx), {"source": "folder", "path": p})


class Verify(unittest.TestCase):
    def test_next_waits_on_verify_pending(self):
        body = (
            line(1, "worker W1 · repo . · tier haiku · gate pr · verify cmd:true · status done", checked=True)
            + line(2, "worker W1 · repo . · tier haiku · gate pr · status done · pr https://x/2", checked=True)
            + line(3, "repo . · tier haiku · gate pr · verify cmd:true · status done", checked=True)
        )
        fx = Fixture(self, body)
        _, out, _ = run("next", fx.path)
        self.assertEqual(out["state"], "wait")
        self.assertEqual(out["verify_pending"], [{"id": "T1", "pr": "https://x/2"}, {"id": "T3", "pr": None}])
        for tid in ("T1", "T3"):
            setget(fx.path, tid, "verified=now")
        _, out, _ = run("next", fx.path)
        self.assertEqual((out["state"], out["verify_pending"]), ("complete", []))

    def test_pending_task_not_listed_and_get_shows_keys(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · verify cmd:true · status pending"))
        _, out, _ = run("next", fx.path)
        self.assertEqual(out["verify_pending"], [])
        setget(fx.path, "T1", "verified=now")
        _, t, _ = run("get", fx.path, "T1")
        self.assertEqual(t["verify"], "cmd:true")
        self.assertRegex(t["verified"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def lint(self, rest):
        fx = Fixture(self, line(1, rest), status="draft", briefs=[1])
        code, out, _ = run("lint", fx.path)
        return code, out

    def test_lint_grammar(self):
        base = "repo . · tier haiku · gate pr · "
        self.assertEqual(self.lint(base + "verify cmd:true · carry · status pending")[0], 0)
        self.assertEqual(self.lint(base + "clear · status pending")[0], 0)
        for bad in ("clear yes", "carry · clear"):
            self.assertEqual(self.lint(base + bad + " · status pending")[0], 2, bad)
        for bad in ("verify pr", "verify manual", "verify cmd:"):
            self.assertEqual(self.lint(base + bad + " · status pending")[0], 2, bad)
        code, out = self.lint(base + "verify cmd:a · b · status pending")
        self.assertEqual(code, 2)
        for ok in ("code on", "code off"):
            self.assertEqual(self.lint(base + ok + " · status pending")[0], 0, ok)
        for bad in ("code", "code yes", "code true"):
            self.assertEqual(self.lint(base + bad + " · status pending")[0], 2, bad)

    def test_verify_pass_fail_and_missing(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · verify cmd:echo hi · status done", checked=True)
                     + line(2, "repo . · tier haiku · gate pr · verify cmd:echo bad; false · status done", checked=True)
                     + line(3, "repo . · tier haiku · gate pr · status done", checked=True))
        code, out, _ = run("verify", fx.path, "T1")
        self.assertEqual((code, out["passed"]), (0, True))
        self.assertIsNotNone(out["verified"])
        self.assertIn("verified 20", fx.text())
        code, out, _ = run("verify", fx.path, "T2")
        self.assertEqual((code, out["passed"]), (5, False))
        with open(os.path.join(fx.plans, "x-handoffs", "T2-verify.log")) as f:
            self.assertEqual(f.read(), "bad\n")
        _, t, _ = run("get", fx.path, "T2")
        self.assertIsNone(t["verified"])
        self.assertEqual(run("verify", fx.path, "T3")[0], 1)
        self.assertEqual(run("verify", fx.path, "T9")[0], 1)

    def test_verify_timeout(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · verify cmd:sleep 30 · status done", checked=True))
        code, out, _ = run("verify", fx.path, "T1", "--timeout", "1")
        self.assertEqual((code, out["exit"]), (5, 124))


class VerifyCheck(unittest.TestCase):
    SCRIPT = ('#!/bin/sh\n'
              'echo "noise secret-ish"\n'
              'echo "STEP 1 access: pass ok"\n'
              'echo "STEP 2 phase: pass $HSK_VERIFY_PHASE"\n'
              'echo "STEP x bad: pass"\n'
              'echo "STEP 3 label: unknown $2" >&2\n'
              'echo "$@" >> "$(dirname "$0")/ran"\n'
              'exit ${1}\n')

    def setup_card(self, exit_code="0", status="approved", script=None, sha=None, deny=(),
                   mode=0o755, args=None):
        script = self.SCRIPT if script is None else script
        args = "%s 'a b;$x'" % exit_code if args is None else args
        task = "repo . · tier haiku · gate pr · status done · pr https://x/1 · verify check:c " + args
        self.fx = Fixture(self, line(1, task, checked=True))
        self.kb = os.path.join(self.fx.root, "kb")
        self.checks = os.path.join(self.kb, "checks")
        os.makedirs(self.checks)
        path = os.path.join(self.checks, "c.sh")
        with open(path, "w") as f:
            f.write(script)
        os.chmod(path, mode)
        sha = hashlib.sha256(script.encode()).hexdigest() if sha is None else sha
        with open(os.path.join(self.checks, "c.md"), "w") as f:
            f.write("---\ntype: check\nstatus: %s\nparams: [code, value]\nrun: c.sh\n"
                    "merge_advice: ask\nsha256: %s\n---\n1. step\n" % (status, sha))
        self.env = dict(os.environ, HOME=self.fx.root,
                        HSK_CONFIG_JSON=json.dumps({"kb": {"dir": self.kb, "deny": list(deny)}}))
        self.before = self.fx.text()

    def verify(self, *extra):
        return run("verify", self.fx.path, "T1", *extra, env=self.env)

    def history(self):
        try:
            with open(os.path.join(self.kb, "history.jsonl")) as f:
                return [json.loads(l) for l in f]
        except FileNotFoundError:
            return []

    def ran(self):
        return os.path.exists(os.path.join(self.checks, "ran"))

    def assert_refused(self, why, **kw):
        self.setup_card(**kw)
        for phase in ("after", "before"):
            code, out, _ = self.verify("--phase", phase)
            self.assertEqual((code, sorted(out), out["result"], out["passed"]),
                             (5, ["passed", "result", "why"], "refused", False))
            self.assertIn(why, out["why"])
        self.assertEqual((self.ran(), self.history(), self.fx.text()), (False, [], self.before))

    def test_refuses_an_unapproved_card(self):
        self.assert_refused("draft", status="draft")

    def test_refuses_a_retired_card(self):
        self.assert_refused("retired", status="retired")

    def test_refuses_a_changed_script(self):
        self.assert_refused("sha256", sha="0" * 64)

    def test_refuses_a_card_without_a_sha256(self):
        self.assert_refused("sha256", sha="")

    def test_refuses_a_deny_hit(self):
        self.assert_refused("deny pattern", deny=["noise"])

    def test_refuses_a_missing_card(self):
        self.setup_card()
        os.remove(os.path.join(self.checks, "c.md"))
        code, out, _ = self.verify()
        self.assertEqual((code, out["result"]), (5, "refused"))
        self.assertIn("missing", out["why"])

    def test_refuses_a_wrong_arg_count_and_a_script_that_cannot_run(self):
        self.assert_refused("takes 2 args", args="0")
        self.assert_refused("not executable", mode=0o644)

    def test_bad_deny_regex_is_a_usage_error(self):
        self.setup_card(deny=["("])
        code, _, err = self.verify()
        self.assertEqual((code, self.ran()), (1, False))
        self.assertIn("kb.deny", err)

    def test_after_pass_records_verified_history_and_steps_only(self):
        self.setup_card()
        code, out, _ = self.verify()
        self.assertEqual((code, out["result"], out["passed"], out["exit"], out["timed_out"]),
                         (0, "pass", True, 0, False))
        self.assertEqual(out["steps"], ["STEP 1 access: pass ok", "STEP 2 phase: pass after",
                                        "STEP 3 label: unknown a b;$x"])
        self.assertNotIn("noise", json.dumps(out))
        self.assertTrue(out["log"].endswith("T1-verify.log"))
        self.assertRegex(out["verified"], r"^\d{4}-")
        self.assertIn("verified 20", self.fx.text())
        row, = self.history()
        date = row.pop("date")
        self.assertRegex(date, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(row, {"card": "c", "task": "T1", "tasks_file": self.fx.path,
                               "pr": "https://x/1", "phase": "after", "result": "pass", "exit": 0})

    def test_after_fail_and_unknown_do_not_verify(self):
        for exit_code, result in (("1", "fail"), ("75", "unknown")):
            self.setup_card(exit_code)
            code, out, _ = self.verify()
            self.assertEqual((code, out["result"], out["passed"]), (5, result, False))
            self.assertEqual(len(out["steps"]), 3)
            self.assertNotIn("verified", out)
            self.assertEqual(self.fx.text(), self.before)
            self.assertEqual([r["result"] for r in self.history()], [result])

    def test_before_never_changes_the_task(self):
        for exit_code, want, result in (("0", 0, "pass"), ("1", 5, "fail"), ("75", 5, "unknown")):
            self.setup_card(exit_code)
            code, out, _ = self.verify("--phase", "before")
            self.assertEqual((code, out["result"]), (want, result))
            self.assertEqual(out["steps"][1], "STEP 2 phase: pass before")
            self.assertNotIn("verified", out)
            self.assertTrue(out["log"].endswith("T1-verify-before.log"))
            self.assertEqual(self.fx.text(), self.before)
            self.assertEqual([(r["phase"], r["exit"]) for r in self.history()],
                             [("before", int(exit_code))])

    def test_timeout_is_unknown(self):
        self.setup_card(script="#!/bin/sh\nsleep 30\n")
        code, out, _ = self.verify("--timeout", "1")
        self.assertEqual((code, out["result"], out["timed_out"]), (5, "unknown", True))
        self.assertEqual(self.history()[0]["result"], "unknown")

    def test_history_appends(self):
        self.setup_card("1")
        self.verify("--phase", "before")
        self.verify()
        self.assertEqual([r["phase"] for r in self.history()], ["before", "after"])

    def test_cmd_has_no_before_phase(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · verify cmd:true · status done",
                                checked=True))
        code, _, err = run("verify", fx.path, "T1", "--phase", "before")
        self.assertEqual(code, 1)
        self.assertIn("before", err)
        self.assertNotIn("verified", fx.text())


class VerifyOutcomes(unittest.TestCase):
    """`verify` records pass, fail or unknown. Unknown blocks like a failure."""

    BASE = "repo . · tier haiku · gate pr · "

    def verify(self, command, *args):
        body = (
            line(1, self.BASE + "verify cmd:%s · pr https://x/1 · status done · merged 2026-12-11T10:00:00Z"
                 % command, checked=True)
            + line(2, "needs T1@verified · " + self.BASE + "status pending")
        )
        fx = Fixture(self, body)
        code, out, err = run("verify", fx.path, "T1", *args)
        return fx, code, out, err

    def assert_blocked(self, fx):
        _, task, _ = run("get", fx.path, "T1")
        self.assertIsNone(task["verified"])
        _, out, _ = run("next", fx.path)
        self.assertEqual((out["state"], out["task"]), ("wait", None))

    def test_exit_75_is_unknown(self):
        fx, code, out, err = self.verify("exit 75")
        self.assertEqual((code, out["result"], out["timed_out"]), (5, "unknown", False))
        self.assertEqual((out["passed"], out["exit"]), (False, 75))
        self.assertEqual(err.strip(), "tasks.py: verify unknown for T1 (exit 75: cannot evaluate); log: " + out["log"])
        self.assert_blocked(fx)

    def test_runner_timeout_is_unknown(self):
        fx, code, out, err = self.verify("sleep 30", "--timeout", "1")
        self.assertEqual((code, out["result"], out["timed_out"]), (5, "unknown", True))
        self.assertEqual((out["passed"], out["exit"]), (False, 124))
        self.assertEqual(err.strip(), "tasks.py: verify unknown for T1 (timed out after 1s); log: " + out["log"])
        self.assert_blocked(fx)

    def test_other_non_zero_exits_fail(self):
        for status in (1, 124):
            fx, code, out, err = self.verify("exit %d" % status)
            self.assertEqual((code, out["result"], out["timed_out"]), (5, "fail", False), status)
            self.assertEqual((out["passed"], out["exit"]), (False, status))
            self.assertEqual(err.strip(),
                             "tasks.py: verify failed for T1 (exit %d); log: %s" % (status, out["log"]))
            self.assert_blocked(fx)

    def test_exit_0_passes(self):
        fx, code, out, err = self.verify("true")
        self.assertEqual((code, out["result"], out["timed_out"], err), (0, "pass", False, ""))
        self.assertIsNotNone(out["verified"])
        _, out, _ = run("next", fx.path)
        self.assertEqual((out["state"], out["task"]["id"]), ("ready", "T2"))

    def test_gate_treats_exit_75_as_any_failure(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate cmd:exit 75 · status running"))
        code, out, _ = run("gate", fx.path, "T1")
        self.assertEqual((code, out["passed"], out["exit"]), (5, False, 75))
        self.assertEqual(sorted(out), ["exit", "log", "passed", "tail"])


class TasksLock(unittest.TestCase):
    """Writes take plans/.<prefix>.tasks.lock and re-read the file, so concurrent writers both land."""

    def popen(self, *args):
        return subprocess.Popen([sys.executable, SCRIPT] + list(args), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def test_set_during_verify_keeps_both(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · verify cmd:echo go; sleep 1 · status done", checked=True)
                     + line(2, "repo . · tier haiku · gate pr · status pending"))
        v = self.popen("verify", fx.path, "T1")
        # Wait until verify has read the file and started its command, so `set` lands mid-run.
        log = os.path.join(fx.plans, "x-handoffs", "T1-verify.log")
        deadline = time.time() + 10
        while time.time() < deadline:
            if os.path.isfile(log) and os.path.getsize(log) > 0:
                break
            time.sleep(0.05)
        code, _, err = run("set", fx.path, "T1", "pr=https://x/pull/1", "attempts=+haiku")
        self.assertEqual(code, 0, err)
        self.assertEqual(v.wait(30), 0, v.stderr.read())
        v.stdout.close()
        v.stderr.close()
        _, t, _ = run("get", fx.path, "T1")
        self.assertEqual(t["pr"], "https://x/pull/1")
        self.assertEqual(t["attempts"], ["haiku"])
        self.assertIsNotNone(t["verified"])
        self.assertTrue(fx.text().endswith("status pending\n"))

    def test_different_tasks_at_once(self):
        body = "".join(line(n, "repo . · tier haiku · gate pr · status pending") for n in range(1, 9))
        fx = Fixture(self, body)
        procs = [self.popen("set", fx.path, "T%d" % n, "pr=https://x/pull/%d" % n) for n in range(1, 9)]
        for p in procs:
            self.assertEqual(p.wait(30), 0, p.stderr.read())
            p.stdout.close()
            p.stderr.close()
        for n in range(1, 9):
            _, t, _ = run("get", fx.path, "T%d" % n)
            self.assertEqual(t["pr"], "https://x/pull/%d" % n)

    def test_lock_file_beside_tasks_file(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · status pending"), prefix="demo")
        lock = os.path.join(fx.plans, ".demo.tasks.lock")
        self.assertFalse(os.path.exists(lock))
        self.assertEqual(run("set", fx.path, "T1", "pr=https://x/pull/1")[0], 0)
        self.assertTrue(os.path.isfile(lock))

    def test_tf_and_t_see_merged_line(self):
        sys.path.insert(0, os.path.dirname(SCRIPT))
        try:
            import tasks
        finally:
            sys.path.pop(0)
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · status pending"))
        tf = tasks.TasksFile(fx.path)
        t = tf.task("T1")
        self.assertEqual(run("set", fx.path, "T1", "pr=https://x/pull/1")[0], 0)
        with open(fx.path, encoding="utf-8", newline="") as f:
            text = f.read()
        with open(fx.path, "w", encoding="utf-8", newline="") as f:
            f.write("<!-- note -->\n" + text)
        tf.update("T1", lambda ln: ln.put("verified", "2026-12-11T00:00:00Z"))
        self.assertEqual(t.get("pr"), "https://x/pull/1")
        self.assertEqual(t.get("verified"), "2026-12-11T00:00:00Z")
        self.assertEqual(tf.raw[t.index], t.render())
        self.assertTrue(fx.text().startswith("<!-- note -->\n---"))


class Cost(unittest.TestCase):
    SESSION = "11111111-2222-3333-4444-555555555555"

    def setUp(self):
        body = line(1, "repo . · tier sonnet · gate pr · status running · attempts sonnet:medium"
                       " · started 2026-12-06T10:00:00Z · session " + self.SESSION)
        self.fx = Fixture(self, body, prefix="demo")
        specs = os.path.join(self.fx.root, "specs")
        os.makedirs(specs)
        with open(os.path.join(specs, "demo-spec.md"), "w") as f:
            f.write("---\ntype: spec\ntags:\n  - gitops\n  - argocd\n---\n# x\n")
        self.cfg = os.path.join(self.fx.root, "claude")
        self.state = os.path.join(self.fx.root, "state")
        os.makedirs(os.path.join(self.cfg, "projects", "-some-slug"))
        self.conf = os.path.join(self.fx.root, "config.toml")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC", "CLAUDE_CODE_USE", "HSK"))}
        self.env.update(CLAUDE_CONFIG_DIR=self.cfg, XDG_STATE_HOME=self.state, HSK_CONFIG=self.conf)
        self.ledger = os.path.join(self.state, "herdr-spec-kit", "ledger.jsonl")

    def entry(self, rid, ts, out, model="claude-sonnet-5-5", inp=10, read=1000, w5=100, w1=200):
        e = {"type": "assistant", "timestamp": ts, "message": {"model": model, "usage": {
            "input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": read,
            "cache_creation_input_tokens": w5 + w1,
            "cache_creation": {"ephemeral_5m_input_tokens": w5, "ephemeral_1h_input_tokens": w1}}}}
        if rid:
            e["requestId"] = rid
        return json.dumps(e)

    def transcript(self, lines):
        with open(os.path.join(self.cfg, "projects", "-some-slug", self.SESSION + ".jsonl"), "w") as f:
            f.write("\n".join(lines) + "\n")

    def cost(self):
        p = subprocess.run([sys.executable, SCRIPT, "cost", self.fx.path, "T1", "--result", "pass"],
                           capture_output=True, text=True, env=self.env)
        lines = self.ledger_lines() if os.path.exists(self.ledger) else []
        return p.returncode, (json.loads(lines[-1]) if lines else None), p.stdout

    def ledger_lines(self):
        with open(self.ledger) as f:
            return f.read().splitlines()

    def test_149_entries_59_requests(self):
        lines = []
        for i in range(59):
            parts = 3 if i < 31 else 2   # 31*3 + 28*2 = 149
            for k in range(parts):
                lines.append(self.entry("req%d" % i, "2026-12-06T10:%02d:00Z" % (i % 60), 5 * (k + 1)))
        self.assertEqual(len(lines), 149)
        lines.append(json.dumps({"type": "user", "timestamp": "2026-12-06T10:00:00Z"}))
        lines.append(self.entry(None, "2026-12-06T10:00:00Z", 99))
        self.transcript(lines)
        code, out, stdout = self.cost()
        self.assertEqual(code, 0)
        self.assertEqual(out["requests"], 59)
        total_out = 31 * 15 + 28 * 10
        self.assertEqual((out["input"], out["cache_write_5m"], out["cache_write_1h"], out["cache_read"], out["output"]),
                         (590, 5900, 11800, 59000, total_out))
        per = (10 * 2 + 100 * 2 * 1.25 + 200 * 2 * 2 + 1000 * 2 * 0.05) / 1e6
        want = 59 * per + total_out * 10 / 1e6
        self.assertAlmostEqual(out["dollars"], want, places=4)
        self.assertEqual(out["tags"], ["gitops", "argocd"])
        self.assertEqual((out["spec"], out["task"], out["attempt"], out["tier"], out["effort"], out["result"]),
                         ("demo", "T1", 1, "sonnet", "medium", "pass"))
        self.assertIsNone(out["kind"])
        self.assertIsNone(out["triage"])
        ledger = self.ledger_lines()
        self.assertEqual(len(ledger), 1)
        self.assertEqual(json.loads(ledger[0]), out)
        self.assertEqual(json.loads(stdout), {"task": "T1", "attempt": 1, "result": "pass", "requests": 59,
                                              "dollars": out["dollars"]})
        self.assertEqual((out["role"], out["run"], out["session"]), ("worker", "demo", self.SESSION))

    def test_entries_before_started_left_out(self):
        self.transcript([self.entry("old", "2026-12-06T09:59:59Z", 5), self.entry("new", "2026-12-06T10:00:00Z", 7)])
        _, out, _ = self.cost()
        self.assertEqual((out["requests"], out["output"]), (1, 7))

    def test_missing_transcript(self):
        code, out, _ = self.cost()
        self.assertEqual(code, 0)
        self.assertEqual(out["note"], "no transcript")
        self.assertIsNone(out["dollars"])
        self.assertIsNone(out["requests"])
        self.assertEqual(len(self.ledger_lines()), 1)

    def test_unknown_model_gives_null_dollars(self):
        self.transcript([self.entry("a", "2026-12-06T10:05:00Z", 5, model="claude-mystery-9")])
        _, out, _ = self.cost()
        self.assertIsNone(out["dollars"])
        self.assertIn("claude-mystery-9", out["note"])
        self.assertEqual(out["requests"], 1)

    def test_cache_read_rate_per_model(self):
        sys.path.insert(0, os.path.dirname(SCRIPT))
        import tasks
        self.assertEqual(tasks.price_of("claude-haiku-5-5", 10), (0.10, 0.50, 0.1))
        self.assertEqual(tasks.price_of("claude-sonnet-5-5", 10)[2], 0.05)
        self.assertEqual(tasks.price_of("claude-sonnet-5", 10)[2], 0.1)
        self.assertEqual(tasks.price_of("claude-opus-5-5-20261201", 10)[2], 0.05)
        self.assertEqual(tasks.price_of("claude-fable-5-2", 10)[2], 0.025)
        self.assertEqual(tasks.price_of("claude-fable-5", 10)[2], 0.1)
        self.assertEqual(tasks.price_of("claude-sonnet-5-6", 10), (2.0, 10.0, 0.05))
        self.assertEqual(tasks.price_of("claude-opus-5-6-20261220", 10), (4.0, 20.0, 0.05))
        self.assertEqual(tasks.price_of("claude-opus-5", 10), (5.0, 25.0, 0.1))

    def test_haiku_over_100k_uses_higher_rate(self):
        self.transcript([
            self.entry("small", "2026-12-06T10:05:00Z", 1000, model="claude-haiku-5-5", inp=0, read=1000, w5=0, w1=0),
            self.entry("big", "2026-12-06T10:06:00Z", 1000, model="claude-haiku-5-5", inp=0, read=150000, w5=0, w1=0)])
        _, out, _ = self.cost()
        small = (1000 * 0.10 * 0.1 + 1000 * 0.50) / 1e6  # Haiku 5.5 reads: $0.01, $0.05 over 100k
        big = (150000 * 0.50 * 0.1 + 1000 * 2.50) / 1e6
        self.assertAlmostEqual(out["dollars"], small + big, places=6)

    def test_follows_clear_to_the_derived_transcript(self):
        self.transcript([self.entry("a", "2026-12-06T10:05:00Z", 5)])
        folder = os.path.join(self.cfg, "projects", "-some-slug")
        new = "99999999-0000-0000-0000-000000000000"
        other = "88888888-0000-0000-0000-000000000000"
        derived = {"type": "derived-from", "v": 1, "sessionId": new,
                   "sessions": [{"type": "claude_code_session", "id": self.SESSION, "via": "clear"}]}
        with open(os.path.join(folder, new + ".jsonl"), "w") as f:
            f.write(json.dumps(derived) + "\n" + self.entry("b", "2026-12-06T10:10:00Z", 7) + "\n"
                    + self.entry("a", "2026-12-06T10:05:00Z", 3) + "\n")
        with open(os.path.join(folder, other + ".jsonl"), "w") as f:   # an unrelated session
            f.write(self.entry("c", "2026-12-06T10:11:00Z", 100) + "\n")
        _, out, _ = self.cost()
        self.assertEqual((out["requests"], out["output"]), (2, 12))

    def test_advisor_iterations_priced_at_advisor_rates(self):
        e = json.loads(self.entry("a", "2026-12-06T10:05:00Z", 100, model="claude-haiku-5-5", inp=0, read=0, w5=0, w1=0))
        e["message"]["usage"]["iterations"] = [
            {"type": "message", "input_tokens": 0, "output_tokens": 100},
            {"type": "advisor_message", "model": "claude-opus-5-5", "input_tokens": 40000, "output_tokens": 800}]
        self.transcript([json.dumps(e)])
        _, out, _ = self.cost()
        want = 100 * 0.50 / 1e6 + (40000 * 4 + 800 * 20) / 1e6
        self.assertAlmostEqual(out["dollars"], want, places=6)
        self.assertEqual(out["output"], 100)

    def test_advisor_unknown_model_gives_null_dollars(self):
        e = json.loads(self.entry("a", "2026-12-06T10:05:00Z", 5))
        e["message"]["usage"]["iterations"] = [{"type": "advisor_message", "model": "claude-x-1", "input_tokens": 1, "output_tokens": 1}]
        self.transcript([json.dumps(e)])
        _, out, _ = self.cost()
        self.assertIsNone(out["dollars"])
        self.assertIn("claude-x-1", out["note"])

    def test_session_can_be_set(self):
        code, task, _ = setget(self.fx.path, "T1", "session=aaaa")
        self.assertEqual((code, task["session"]), (0, "aaaa"))
        self.assertIn("session aaaa", self.fx.text())

    def test_triage_accepts_four_classes_only_and_clears(self):
        for c in ("brief", "environment", "flaky", "capability"):
            code, task, _ = setget(self.fx.path, "T1", "triage=" + c)
            self.assertEqual((code, task["triage"]), (0, c))
            self.assertIn("triage " + c, self.fx.text())
        code, _, err = setget(self.fx.path, "T1", "triage=bogus")
        self.assertEqual(code, 1)
        for c in ("brief", "environment", "flaky", "capability"):
            self.assertIn(c, err)
        code, task, _ = setget(self.fx.path, "T1", "triage=")
        self.assertEqual(code, 0)
        self.assertNotIn("triage", self.fx.text())

    def test_subagent_transcripts_are_counted(self):
        self.transcript([self.entry("a", "2026-12-06T10:05:00Z", 5)])
        sub = os.path.join(self.cfg, "projects", "-some-slug", self.SESSION, "subagents")
        os.makedirs(sub)
        with open(os.path.join(sub, "agent-x.jsonl"), "w") as f:
            f.write(self.entry("s1", "2026-12-06T10:06:00Z", 11) + "\n" + self.entry("a", "2026-12-06T10:05:00Z", 1) + "\n")
        _, out, _ = self.cost()
        self.assertEqual((out["requests"], out["output"]), (2, 16))

    def test_billing_comes_from_the_login_then_the_config(self):
        _, out, _ = self.cost()
        self.assertEqual(out["billing"], "subscription")  # no API key, helper or cloud provider
        self.env["ANTHROPIC_API_KEY"] = "sk-test"
        _, out, _ = self.cost()
        self.assertEqual(out["billing"], "api")
        with open(self.conf, "w") as f:
            f.write('[ledger]\nbilling = "subscription"\n')
        _, out, _ = self.cost()
        self.assertEqual(out["billing"], "subscription")

    def test_tier_up_from_haiku_records_the_opus_advisor(self):
        run("set", self.fx.path, "T1", "attempts=haiku:medium>haiku:high>sonnet:high")
        _, out, _ = self.cost()
        self.assertEqual(out["advisor"], "opus")
        self.assertEqual(run("get", self.fx.path, "T1")[1]["attempt_advisor"], "opus")
        run("set", self.fx.path, "T1", "attempts=sonnet:medium>sonnet:high")
        _, out, _ = self.cost()
        self.assertIsNone(out["advisor"])

    def test_cost_carries_triage_class(self):
        _, out, _ = self.cost()
        self.assertIsNone(out["triage"])
        setget(self.fx.path, "T1", "triage=flaky")
        _, out, _ = self.cost()
        self.assertEqual(out["triage"], "flaky")


class PlanMerge(unittest.TestCase):
    """`lint --plan` makes every PR task say who may merge it."""

    MSG = "plan: T%d: PR task has no merge (ask the person: auto, ask or never)"

    def lint(self, extras, *flags):
        body = "".join(line(i + 1, "repo . · tier haiku · effort medium · gate pr · %sstatus pending" % x)
                       for i, x in enumerate(extras))
        fx = Fixture(self, body, status="draft", briefs=range(1, len(extras) + 1))
        return [e for e in run("lint", fx.path, *flags)[1]["errors"] if "has no merge" in e]

    def test_a_solo_task_needs_merge(self):
        self.assertEqual(self.lint(["", "merge never · ", "merge ask · ", "merge auto · "], "--plan"), [self.MSG % 1])

    def test_only_the_last_of_a_group_needs_merge(self):
        self.assertEqual(self.lint(["worker a · ", "worker a · "], "--plan"), [self.MSG % 2])
        self.assertEqual(self.lint(["worker a · ", "worker a · merge never · "], "--plan"), [])

    def test_plain_lint_does_not_require_it(self):
        self.assertEqual(self.lint(["", "worker a · ", "worker a · "]), [])


class PlanReviewGate(unittest.TestCase):
    CARD = "D%d S0 V0 R%d N0 C0 → haiku:medium · advisor none\ncontext: 20k\n"

    def gate(self, n=1, d=0, r=0, gate="cmd:true", override=False, repos=(".",), effort="medium"):
        body = "".join(line(i, "repo %s · tier haiku · effort %s · gate %s · merge never · status pending"
                            % (repos[(i - 1) % len(repos)], effort, gate)) for i in range(1, n + 1))
        fx = Fixture(self, body, status="draft", briefs=range(1, n + 1), prefix="p")
        for i in range(1, n + 1):
            text = GOOD_BRIEF.format(n=i) + "\n## Sizing\n\n" + self.CARD % (d, r)
            fx.write_brief(i, text + ("override: because\n" if override else ""))
        with open(os.path.join(fx.plans, "p-plan.md"), "w") as f:
            f.write("# Plan\n\n## Coverage\n| Criterion | Task |\n|---|---|\n"
                    + "".join("| c%d | T%d |\n" % (i, i) for i in range(1, n + 1)))
        return run("lint", fx.path, "--plan")[1]

    def test_simple_plan_needs_no_review(self):
        out = self.gate(n=2)
        self.assertEqual((out["errors"], out["warnings"], out["review_required"]), ([], [], False))

    def test_review_is_required(self):
        for kw, why in (({"n": 3}, "3 tasks"), ({"gate": "manual"}, "manual gate"),
                        ({"override": True}, "override"), ({"effort": "low"}, "lint errors or warnings")):
            out = self.gate(**kw)
            self.assertTrue(out["review_required"], kw)
            self.assertIn(why, out["review_reason"], kw)

    def test_design_and_risk_limits(self):
        sys.path.insert(0, os.path.dirname(SCRIPT))
        import tasks
        for factor in ("D", "R"):
            fx = Fixture(self, line(1, "repo . · tier opus · effort medium · gate cmd:true · status pending"))
            card = {"D": 0, "R": 0, "override": False}
            tf = tasks.TasksFile(fx.path)
            self.assertFalse(tasks.plan_review_gate(tf, {"T1": dict(card, **{factor: 1})}, [], [])[0])
            self.assertEqual(tasks.plan_review_gate(tf, {"T1": dict(card, **{factor: 2})}, [], []),
                             (True, "T1 has %s=2" % factor))

    def test_plain_lint_says_nothing_about_review(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · effort medium · gate pr · status pending"))
        self.assertNotIn("review_required", run("lint", fx.path)[1])


class ContextCeiling(unittest.TestCase):
    """`lint --plan` compares each brief's `context: <n>k` estimate with [workers] carry_max_pct."""

    CARD = "\n## Sizing\n\nD0 S0 V0 R0 N0 C0 → haiku:medium · advisor none\n"

    def lint(self, *tasks, config=None, status="draft", plan=True):
        """tasks: (estimate line or None, worker or None, tier, flag or None), one per task."""
        body = ""
        for i, (_, worker, tier, flag) in enumerate(tasks, 1):
            same = i > 1 and worker and tasks[i - 2][1] == worker
            body += line(i, "%s%srepo . · tier %s · effort medium%s · gate cmd:true · merge never · status pending"
                         % ("needs T%d · " % (i - 1) if same else "", "worker %s · " % worker if worker else "",
                            tier, " · " + flag if flag else ""))
        fx = Fixture(self, body, status=status, briefs=range(1, len(tasks) + 1), prefix="p")
        for i, (estimate, _, tier, _) in enumerate(tasks, 1):
            # Only Haiku is what these factors map to; an override line makes a plan review required.
            card = self.CARD.replace("haiku", tier) + ("" if tier == "haiku" else "override: test\n") + (estimate + "\n" if estimate else "")
            fx.write_brief(i, GOOD_BRIEF.format(n=i) + card)
        with open(os.path.join(fx.plans, "p-plan.md"), "w") as f:
            f.write("# Plan\n\n## Coverage\n| Criterion | Task |\n|---|---|\n"
                    + "".join("| c%d | T%d |\n" % (i, i) for i in range(1, len(tasks) + 1)))
        path = os.path.join(fx.root, "config.toml")
        if config is not None:
            with open(path, "w") as f:
                f.write(config)
        env = dict(os.environ, HSK_CONFIG=path)
        env.pop("HSK_CONFIG_JSON", None)
        code, out, err = run("lint", fx.path, *(["--plan"] if plan else []), env=env)
        self.assertEqual((code, out["errors"]), (0, []), err)
        return out

    def over(self, *tasks, **kw):
        return [w for w in self.lint(*tasks, **kw)["warnings"] if "context" in w]

    def task(self, k, worker=None, tier="sonnet", flag=None):
        return ("context: %dk" % k, worker, tier, flag)

    def test_a_task_over_the_ceiling_warns(self):
        self.assertEqual(self.over(self.task(160)), [
            "T1: estimated context 171k is over the 160k ceiling (40% of 400k) on its own; suggest a split"])

    def test_at_the_ceiling_is_not_over(self):
        self.assertEqual(self.over(self.task(149)), [])
        self.assertEqual(len(self.over(self.task(150))), 1)

    def test_the_line_takes_any_case_and_spaces(self):
        self.assertEqual(len(self.over(("  Context:  160K  ", None, "sonnet", None))), 1)

    def test_a_group_sum_warns_at_the_task_that_passes_it(self):
        group = [self.task(80, "W1"), self.task(60, "W1"), self.task(5, "W1"), self.task(30, "W1")]
        self.assertEqual(self.over(*group), [
            "W1: estimated context reaches 186k at T4, over the 160k ceiling (40% of 400k); "
            "start a new group at T4 or add clear to it"])

    def test_clear_on_that_task_silences_it(self):
        self.assertEqual(self.over(self.task(100, "W1"), self.task(60, "W1", flag="clear")), [])

    def test_at_the_ceiling_the_next_task_starts_clean_unless_carry(self):
        self.assertEqual(self.over(self.task(149, "W1"), self.task(20, "W1")), [])
        out = self.over(self.task(149, "W1"), self.task(20, "W1", flag="carry"))
        self.assertEqual(len(out), 1)
        self.assertIn("reaches 180k at T2", out[0])

    def test_a_task_over_on_its_own_inside_a_group_warns_about_the_task(self):
        out = self.over(self.task(10, "W1"), self.task(160, "W1"))
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0].startswith("T2: "), out)

    def test_separate_tasks_do_not_add_up(self):
        self.assertEqual(self.over(self.task(100), self.task(100)), [])

    def test_haiku_is_also_held_to_carry_max_tokens(self):
        self.assertEqual(self.over(self.task(60, tier="haiku")), [
            "T1: estimated context 71k is over the 65k ceiling ([workers] carry_max_tokens on Haiku) on its own; "
            "suggest a split"])
        self.assertEqual(self.over(self.task(60)), [])
        # One agent runs a group, on its highest tier.
        self.assertEqual(self.over(self.task(40, "W1", "haiku"), self.task(40, "W1")), [])

    @unittest.skipIf(sys.version_info < (3, 11), "reading the config needs tomllib")
    def test_a_configured_carry_max_pct_moves_the_ceiling(self):
        config = "[workers]\ncarry_max_pct = 20\n"
        self.assertEqual(self.over(self.task(70), config=config), [
            "T1: estimated context 81k is over the 80k ceiling (20% of 400k) on its own; suggest a split"])

    def test_a_bad_config_warns_once_and_does_not_crash(self):
        out = self.over(self.task(500), self.task(500), config="[workers]\ncarry_max_pct = 0\n")
        self.assertEqual(len(out), 1, out)
        self.assertIn("context estimates were not checked", out[0])

    def test_a_warning_does_not_require_a_plan_review(self):
        out = self.lint(self.task(200, tier="haiku"))
        self.assertTrue(out["warnings"])
        self.assertFalse(out["review_required"])

    def test_a_missing_or_bad_line_warns_only_on_a_draft(self):
        for estimate in (None, "context: about 70k", "context: 70"):
            tasks = [(estimate, None, "sonnet", None)]
            out = self.over(*tasks)
            self.assertEqual(len(out), 1, estimate)
            self.assertIn("T1: ", out[0])
            self.assertIn("context: <n>k", out[0])
            self.assertEqual(self.over(*tasks, status="approved"), [], estimate)

    def test_plain_lint_says_nothing(self):
        self.assertEqual(self.over(self.task(500), (None, None, "sonnet", None), plan=False), [])


class Approval(unittest.TestCase):
    CARD = "\n## Sizing\n\nD0 S0 V0 R0 N0 C0 → haiku:medium · advisor none%s\n"

    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.state)
        self.config = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.config)

    def show(self, *tails, policy=None):
        base = "repo . · tier haiku · effort medium · gate cmd:true · status pending"
        fx = Fixture(self, "\n".join(line(n, base + tail) for n, tail in enumerate(tails, 1)))
        env = dict(os.environ, XDG_STATE_HOME=self.state, XDG_CONFIG_HOME=os.path.join(self.config, ".config"))
        env.pop("HERDR_SPEC_KIT_GATE_DIR", None)
        if policy:
            d = os.path.join(self.config, ".config", "herdr-spec-kit", "gates")
            os.makedirs(d)
            with open(os.path.join(d, "pr.toml"), "w") as f:
                f.write('[merge]\npolicy = "%s"\n' % policy)
        p = subprocess.run([sys.executable, SCRIPT, "approval", fx.path], capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.splitlines()[1:]

    def test_policy_per_task_without_cost_data(self):
        out = self.show(" · worker W1", " · worker W1 · merge auto", " · merge ask", "")
        self.assertEqual(out, [
            "- T1: no PR of its own (ships with T2) · no cost data yet", "- T2: merge auto · no cost data yet",
            "- T3: merge ask · no cost data yet", "- T4: merge never · no cost data yet"])

    def test_pr_toml_tightens_and_the_ledger_median_prices(self):
        os.makedirs(os.path.join(self.state, "herdr-spec-kit"))
        with open(os.path.join(self.state, "herdr-spec-kit", "ledger.jsonl"), "w") as f:
            for d in (0.1, 0.2, 0.3, 0.4, 0.5):
                f.write(json.dumps({"tier": "haiku", "effort": "medium", "dollars": d}) + "\n")
        out = self.show(" · merge auto", policy="ask")
        self.assertEqual(out, ["- T1: merge ask (the line says auto; tightened by pr.toml) · $0.30 (ledger median, n=5)",
                               "Projected: $0.30, at list price, if each passes first time."])


class Sizing(unittest.TestCase):
    def check(self, factors, tier, effort, advisor="none", override=None, tail="",
              line_tier=None, line_effort=None, line_advisor=None, card=True):
        d, sc, v, r, n, c = factors
        text = GOOD_BRIEF.format(n=1)
        if card:
            text += "\n## Sizing\n\nD%d S%d V%d R%d N%d C%d \u2192 %s:%s \u00b7 advisor %s%s\n" % (
                d, sc, v, r, n, c, tier, effort, advisor, tail)
            if override:
                text += "override: %s\n" % override
        lt, le, la = line_tier or tier, line_effort or effort, line_advisor or advisor
        seg = "" if la == "none" and line_advisor is None else " \u00b7 advisor " + la
        fx = Fixture(self, line(1, "repo . \u00b7 tier %s \u00b7 effort %s%s \u00b7 gate cmd:true \u00b7 status pending" % (lt, le, seg)),
                     status="draft")
        fx.write_brief(1, text)
        code, out, _ = run("lint", fx.path)
        return code, out

    def test_an_old_card_with_a_budget_still_parses(self):
        self.assertEqual(self.check((0, 0, 0, 0, 0, 0), "haiku", "medium", tail=" · budget $0.02")[0], 0)

    def ok(self, *a, **k):
        code, out = self.check(*a, **k)
        self.assertEqual((code, out["errors"]), (0, []))
        return out

    def bad(self, *a, **k):
        code, out = self.check(*a, **k)
        self.assertEqual(code, 2, out)
        return out["errors"]

    def test_tier_haiku(self):
        self.ok((0, 0, 1, 0, 0, 0), "haiku", "medium")
        self.bad((0, 0, 2, 0, 0, 0), "haiku", "high")

    def test_tier_opus(self):
        self.ok((2, 1, 0, 0, 0, 0), "opus", "medium")
        self.ok((2, 0, 0, 1, 0, 0), "opus", "medium")

    def test_tier_sonnet_default_and_mismatch(self):
        self.ok((1, 1, 0, 0, 0, 0), "sonnet", "medium", "opus")
        self.assertTrue(self.bad((1, 1, 0, 0, 0, 0), "opus", "medium", "opus"))

    def test_effort_plus_one_each(self):
        self.ok((0, 1, 2, 0, 0, 0), "sonnet", "high")
        self.ok((0, 1, 0, 2, 0, 0), "sonnet", "high", "none")
        self.ok((0, 1, 0, 0, 2, 0), "sonnet", "high")
        self.assertTrue(self.bad((0, 1, 0, 0, 0, 0), "sonnet", "high"))

    def test_effort_capped_at_high_without_override(self):
        self.ok((0, 1, 2, 2, 0, 0), "sonnet", "high", "opus")
        errs = self.bad((0, 1, 2, 2, 0, 0), "sonnet", "xhigh", "opus")
        self.assertTrue(any("override" in e for e in errs))
        self.ok((0, 1, 2, 2, 0, 0), "sonnet", "xhigh", "opus", override="long agentic run")

    def test_narrow_open_design_at_least_high(self):
        self.ok((2, 0, 0, 0, 0, 0), "sonnet", "high", "opus")
        self.assertTrue(self.bad((2, 0, 0, 0, 0, 0), "sonnet", "medium", "opus"))

    def test_sonnet_low_exemption(self):
        self.ok((0, 0, 0, 0, 1, 0), "sonnet", "low")
        self.ok((0, 0, 0, 0, 1, 0), "sonnet", "medium")
        self.assertTrue(self.bad((0, 0, 0, 0, 1, 1), "sonnet", "low"))
        self.assertTrue(self.bad((0, 0, 0, 0, 2, 0), "sonnet", "low"))

    def test_advisor_rules(self):
        self.ok((1, 0, 0, 0, 0, 0), "sonnet", "medium", "opus")
        self.ok((0, 1, 1, 2, 0, 0), "sonnet", "high", "opus")
        self.ok((0, 1, 0, 2, 0, 0), "sonnet", "high", "none")
        self.ok((0, 0, 0, 2, 0, 0), "haiku", "high", "sonnet")
        self.assertTrue(self.bad((0, 1, 0, 0, 0, 0), "sonnet", "medium", "opus"))

    def test_card_and_line_mismatch_is_error_even_with_override(self):
        errs = self.bad((0, 1, 0, 0, 0, 0), "sonnet", "medium", override="because", line_effort="high")
        self.assertTrue(any("differs from the sizing card" in e for e in errs))
        errs = self.bad((1, 0, 0, 0, 0, 0), "sonnet", "medium", "opus", line_advisor="none")
        self.assertTrue(any("differs from the sizing card" in e for e in errs))

    def test_off_mapping_needs_override(self):
        errs = self.bad((0, 1, 0, 0, 0, 0), "opus", "high")
        self.assertTrue(any("differs from the mapping" in e for e in errs))
        self.ok((0, 1, 0, 0, 0, 0), "opus", "high", override="profile gitops: opus for Argo CD")

    def test_no_card_warns_only(self):
        code, out = self.check((0, 0, 0, 0, 0, 0), "haiku", "medium", card=False)
        self.assertEqual((code, out["errors"]), (0, []))
        self.assertTrue(any("Sizing" in w for w in out["warnings"]))

    def test_unparsable_card_is_error(self):
        fx = Fixture(self, line(1, "repo . \u00b7 tier haiku \u00b7 effort medium \u00b7 gate cmd:true \u00b7 status pending"), status="draft")
        fx.write_brief(1, GOOD_BRIEF.format(n=1) + "\n## Sizing\n\nD9 nonsense\n")
        code, out, _ = run("lint", fx.path)
        self.assertEqual(code, 2)
        self.assertTrue(any("cannot be parsed" in e for e in out["errors"]))

    def test_kind_and_advisor_segments_parse_and_cost_records_them(self):
        body = line(1, "repo . \u00b7 tier sonnet \u00b7 effort medium \u00b7 advisor opus \u00b7 kind refactor \u00b7 gate cmd:true \u00b7 status running \u00b7 attempts sonnet:medium")
        fx = Fixture(self, body, status="approved")
        fx.write_brief(1, GOOD_BRIEF.format(n=1) + "\n## Sizing\n\nD1 S0 V0 R0 N0 C0 \u2192 sonnet:medium \u00b7 advisor opus\n")
        code, task, _ = run("get", fx.path, "T1")
        self.assertEqual((code, task["advisor"], task["kind"]), (0, "opus", "refactor"))
        state = os.path.join(fx.root, "state")
        env = dict(os.environ, CLAUDE_CONFIG_DIR=os.path.join(fx.root, "claude"), XDG_STATE_HOME=state)
        p = subprocess.run([sys.executable, SCRIPT, "cost", fx.path, "T1", "--result", "pass"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(env["XDG_STATE_HOME"], "herdr-spec-kit", "ledger.jsonl")) as f:
            out = json.loads(f.read().splitlines()[-1])
        self.assertEqual((out["kind"], out["advisor"]), ("refactor", "opus"))


class VerifiedEdge(unittest.TestCase):
    """`needs T<n>@verified`: met only once the predecessor has merged and passed its verify."""

    BASE = "repo . · tier haiku · gate pr · "
    PR = "https://x/1"

    def fixture(self, first="status done · merged 2026-12-11T10:00:00Z", kind="verified"):
        body = (
            line(1, self.BASE + "verify cmd:test -f flag · pr %s · %s" % (self.PR, first), checked=True)
            + line(2, "needs T1@%s · " % kind + self.BASE + "status pending")
        )
        return Fixture(self, body)

    def next(self, fx, *args):
        code, out, err = run("next", fx.path, *args)
        self.assertEqual(code, 0, err)
        return out

    def board(self, fx):
        p = subprocess.run([sys.executable, SCRIPT, "board", fx.path], capture_output=True,
                           text=True, encoding="utf-8")
        return [x for x in p.stdout.splitlines() if x.startswith("T2 ")][0]

    def test_waits_for_verify_to_pass(self):
        fx = self.fixture()
        code, _, _ = run("verify", fx.path, "T1")
        self.assertEqual(code, 5)
        out = self.next(fx)
        self.assertEqual((out["state"], out["task"], out["merge_pending"]), ("wait", None, []))
        open(os.path.join(fx.root, "flag"), "w").close()
        code, _, err = run("verify", fx.path, "T1")
        self.assertEqual(code, 0, err)
        setget(fx.path, "T1", "verified=now")
        out = self.next(fx)
        self.assertEqual((out["state"], out["task"]["id"]), ("ready", "T2"))

    def test_merged_flag_does_not_count_as_verified(self):
        fx = self.fixture(first="status done")
        out = self.next(fx, "--merged", "T1")
        self.assertEqual(out["state"], "wait")
        self.assertEqual([x["id"] for x in out["verify_pending"]], ["T1"])
        self.assertEqual(out["merge_pending"], [])

    def test_verified_without_merge_does_not_meet_the_edge(self):
        fx = self.fixture(first="status done · verified 2026-12-11T10:00:00Z")
        self.assertEqual(self.next(fx)["state"], "wait")

    def test_unmerged_predecessor_is_watched_pending_and_on_the_board(self):
        fx = self.fixture(first="status done")
        out = self.next(fx)
        self.assertEqual(out["merge_watch"], [{"id": "T1", "pr": self.PR, "why": "needs"}])
        self.assertEqual(out["merge_pending"], [{"id": "T2", "needs": "T1", "pr": self.PR}])
        self.assertTrue(self.board(fx).endswith("PR " + self.PR))
        setget(fx.path, "T1", "merged=now")
        self.assertTrue(self.board(fx).endswith("PR " + self.PR))
        setget(fx.path, "T1", "verified=now")
        self.assertNotIn(self.PR, self.board(fx))

    def test_merged_edge_does_not_wait_for_verify(self):
        out = self.next(self.fixture(kind="merged"))
        self.assertEqual((out["state"], out["task"]["id"]), ("ready", "T2"))


class VerifiedLint(unittest.TestCase):
    BASE = "repo . · tier haiku · status pending · gate "

    def lint(self, *rests):
        body = "".join(line(n, rest) for n, rest in enumerate(rests, 1))
        fx = Fixture(self, body, status="draft", briefs=range(1, len(rests) + 1))
        code, out, _ = run("lint", fx.path)
        return code, out["errors"]

    def test_second_member_cannot_need_the_one_before_as_verified(self):
        code, errors = self.lint(
            "worker W1 · " + self.BASE + "cmd:true · verify cmd:true",
            "needs T1@verified · worker W1 · " + self.BASE + "pr")
        self.assertEqual(code, 2)
        self.assertIn("T2: only the first task of W1 may need @verified", errors)
        self.assertIn("T2: must need T1, the task before it in W1", errors)

    def test_later_member_cannot_need_an_outside_task_as_verified(self):
        code, errors = self.lint(
            self.BASE + "pr · verify cmd:true",
            "worker W1 · " + self.BASE + "cmd:true",
            "needs T2, T1@verified · worker W1 · " + self.BASE + "pr")
        self.assertEqual(code, 2)
        self.assertEqual(errors, ["T3: only the first task of W1 may need @verified"])

    def test_first_member_may_need_verified(self):
        code, errors = self.lint(
            self.BASE + "pr · verify cmd:true",
            "needs T1@verified · worker W1 · " + self.BASE + "cmd:true",
            "needs T2 · worker W1 · " + self.BASE + "pr")
        self.assertEqual((code, errors), (0, []))

    def test_predecessor_needs_a_verify(self):
        code, errors = self.lint(self.BASE + "pr", "needs T1@verified · " + self.BASE + "pr")
        self.assertEqual(code, 2)
        self.assertEqual(errors, ["T2: needs T1@verified, but T1 has no verify"])


class VerifyCheckLint(unittest.TestCase):
    BASE = "repo . · tier haiku · status pending · gate pr · "

    def lint(self, verify, status="draft", card="approved", params="[a, b, c]", extra=()):
        fx = Fixture(self, "".join(line(n, rest) for n, rest in
                                   enumerate((self.BASE + verify,) + tuple(extra), 1)),
                     status=status, briefs=range(1, len(extra) + 2))
        kb = os.path.join(fx.root, "kb")
        os.makedirs(os.path.join(kb, "checks"))
        with open(os.path.join(kb, "checks", "c.md"), "w") as f:
            f.write("---\ntype: check\nstatus: %s\nparams: %s\nrun: c.sh\n---\n" % (card, params))
        # A script that would leave a mark if lint ran it.
        self.mark = os.path.join(fx.root, "ran")
        with open(os.path.join(kb, "checks", "c.sh"), "w") as f:
            f.write("touch %s\n" % self.mark)
        env = dict(os.environ, HOME=fx.root,
                   HSK_CONFIG_JSON=json.dumps({"kb": {"dir": kb}}))
        code, out, err = run("lint", fx.path, "--plan", env=env)
        self.assertIsNotNone(out, err)
        errors = [e for e in out["errors"] if not e.startswith("plan: ")]
        warnings = [w for w in out["warnings"] if "card c " in w]
        self.assertFalse(os.path.exists(self.mark))
        return code, errors, warnings

    def assert_one_error(self, text, verify, **kw):
        _, errors, _ = self.lint(verify, **kw)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(text, errors[0])

    def test_right_arg_count(self):
        _, errors, warnings = self.lint("verify check:c one 'two words' \"3\"")
        self.assertEqual((errors, warnings), ([], []))

    def test_no_params(self):
        self.assertEqual(self.lint("verify check:c", params="[]")[1], [])

    def test_wrong_arg_count(self):
        self.assert_one_error("takes 3 args, got 2", "verify check:c a b")
        self.assert_one_error("takes 3 args, got 4", "verify check:c a b c d")

    def test_missing_card(self):
        self.assert_one_error("card nope is missing", "verify check:nope a")

    def test_card_name_stays_in_the_folder(self):
        self.assert_one_error("bad card name", "verify check:../checks/c a b c")

    def test_bad_quote(self):
        self.assert_one_error("bad verify args", "verify check:c a b 'c")

    def test_separator_in_args(self):
        self.assert_one_error("cannot contain ' · '", "verify check:c a b c · d")

    def test_second_verify_segment(self):
        for verify in ("verify check:c a b c · verify cmd:true",
                       "verify cmd:true · verify cmd:true"):
            self.assert_one_error("more than one verify", verify)

    def test_other_forms(self):
        for verify in ("verify true", "verify check:", "verify check: c a b c", "verify cmd:",
                       "verify"):
            self.assert_one_error("cmd:<command> or check:<card>", verify)

    def test_unapproved_card_warns_on_a_draft_tasks_file_and_errors_once_approved(self):
        for card in ("draft", "retired"):
            code, errors, warnings = self.lint("verify check:c a b c", card=card)
            self.assertEqual((errors, len(warnings)), ([], 1), card)
            self.assertIn("card c is %s" % card, warnings[0])
            code, errors, warnings = self.lint("verify check:c a b c", card=card,
                                               status="approved")
            self.assertEqual((code, len(errors), warnings), (2, 1, []), card)
            self.assertIn("card c is %s" % card, errors[0])

    def test_verified_edge_accepts_a_check(self):
        _, errors, _ = self.lint("verify check:c a b c",
                                 extra=("needs T1@verified · " + self.BASE[:-3],))
        self.assertEqual(errors, [])


class MergeKeys(unittest.TestCase):
    BASE = "repo . · tier haiku · gate pr · "

    def fixture(self):
        body = (
            line(1, self.BASE + "status done · pr https://x/1", checked=True)
            + line(2, "needs T1@merged · " + self.BASE + "status pending")
        )
        return Fixture(self, body)

    def test_set_merged(self):
        fx = self.fixture()
        code, out, err = run("set", fx.path, "T1", "merged=now")
        self.assertEqual(code, 0, err)
        self.assertRegex(out["changed"]["merged"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        code, task, err = setget(fx.path, "T1", "merged=2026-12-11T10:00:00Z")
        self.assertEqual(code, 0, err)
        self.assertEqual(task["merged"], "2026-12-11T10:00:00Z")
        code, _, err = run("set", fx.path, "T1", "merged=yesterday")
        self.assertEqual(code, 1)
        self.assertIn("merged must be now or", err)
        _, task, _ = setget(fx.path, "T1", "merged=")
        self.assertIsNone(task["merged"])

    def test_set_merge_sha(self):
        fx = self.fixture()
        for oid in ("abc1234", "a" * 40):
            code, task, err = setget(fx.path, "T1", "merge_sha=" + oid)
            self.assertEqual((code, task["merge_sha"]), (0, oid), err)
        for bad in ("abc12", "g" * 7, "a" * 41):
            code, _, err = run("set", fx.path, "T1", "merge_sha=" + bad)
            self.assertEqual(code, 1, bad)
            self.assertIn("merge_sha", err)
        _, task, _ = setget(fx.path, "T1", "merge_sha=")
        self.assertIsNone(task["merge_sha"])
        # Runner keys are appended in RUNNER_KEYS order: merged before merge_sha.
        run("set", fx.path, "T1", "merge_sha=abc1234", "merged=now")
        ln = [x for x in fx.text().splitlines() if "· T1 ·" in x][0]
        self.assertLess(ln.index("· merged "), ln.index("· merge_sha "))

    def test_next_reads_recorded_merged(self):
        fx = self.fixture()
        _, out, _ = run("next", fx.path)
        self.assertEqual(out["state"], "wait")
        self.assertEqual(out["merge_pending"], [{"id": "T2", "needs": "T1", "pr": "https://x/1"}])
        run("set", fx.path, "T1", "merged=now")
        _, out, _ = run("next", fx.path)
        self.assertEqual((out["state"], out["task"]["id"], out["merge_pending"]), ("ready", "T2", []))

    def test_next_merged_flag_persists(self):
        fx = self.fixture()
        code, out, err = run("next", fx.path, "--merged", "T1")
        self.assertEqual(code, 0, err)
        self.assertEqual((out["state"], out["task"]["id"]), ("ready", "T2"))
        _, task, _ = run("get", fx.path, "T1")
        self.assertRegex(task["merged"] or "", r"^\d{4}-")
        # An existing merged time is kept.
        run("set", fx.path, "T1", "merged=2026-12-11T10:00:00Z")
        run("next", fx.path, "--merged", "T1")
        _, task, _ = run("get", fx.path, "T1")
        self.assertEqual(task["merged"], "2026-12-11T10:00:00Z")

    def test_obj_fields(self):
        fx = Fixture(self, line(1, self.BASE + "merge auto · after_merge main_ci · status pending"))
        _, task, _ = run("get", fx.path, "T1")
        self.assertEqual((task["merge"], task["after_merge"], task["merged"], task["merge_sha"]),
                         ("auto", "main_ci", None, None))

    def test_board_drops_pr_wait_once_merged(self):
        fx = self.fixture()
        env = dict(os.environ, XDG_STATE_HOME=os.path.join(fx.root, "state"),
                   CLAUDE_CONFIG_DIR=os.path.join(fx.root, "c"))

        def t2_line():
            p = subprocess.run([sys.executable, SCRIPT, "board", fx.path],
                               capture_output=True, text=True, env=env)
            return [x for x in p.stdout.splitlines() if x.startswith("T2")][0]

        self.assertIn("PR https://x/1", t2_line())
        run("set", fx.path, "T1", "merged=now")
        self.assertNotIn("PR", t2_line())

    def test_lint(self):
        def lint(seg):
            fx = Fixture(self, line(1, self.BASE + seg + " · status pending"), status="draft", briefs=(1,))
            code, out, _ = run("lint", fx.path)
            return code, out["errors"]

        for ok in ("merge never", "merge ask", "merge auto", "after_merge none", "after_merge main_ci",
                   "merge auto · after_merge main_ci"):
            self.assertEqual(lint(ok), (0, []), ok)
        for bad, msg in (("merge sometimes", "bad merge"), ("after_merge later", "bad after_merge"),
                         ("merge", "bad merge")):
            code, errors = lint(bad)
            self.assertEqual(code, 2, bad)
            self.assertTrue(any(msg in e for e in errors), errors)


class MergePolicy(unittest.TestCase):
    """Merge authority comes from the task line; pr.toml's [merge] policy only tightens it. `next` waits
    while an unmerged PR has a merge or post-merge step ahead."""

    BASE = "repo . · tier haiku · gate pr · "
    PR = "https://x/1"

    def setUp(self):
        self.cfg = tempfile.mkdtemp(prefix="merge-cfg-")
        self.addCleanup(shutil.rmtree, self.cfg)
        self.env = dict(os.environ, XDG_CONFIG_HOME=self.cfg)

    def toml(self, text):
        gates = os.path.join(self.cfg, "herdr-spec-kit", "gates")
        os.makedirs(gates, exist_ok=True)
        with open(os.path.join(gates, "pr.toml"), "w") as f:
            f.write(text)

    def effective(self, seg):
        fx = Fixture(self, line(1, self.BASE + seg + "status pending"))
        code, task, err = run("get", fx.path, "T1", env=self.env)
        self.assertEqual(code, 0, err)
        return task["effective_merge"], task["effective_after_merge"]

    def test_effective_merge_function(self):
        sys.path.insert(0, os.path.dirname(SCRIPT))
        import tasks
        self.assertEqual(tasks.effective_merge(None, "auto"), "never")
        self.assertEqual(tasks.effective_merge("auto"), "auto")
        self.assertEqual(tasks.effective_merge("auto", "ask"), "ask")
        self.assertEqual(tasks.effective_merge("auto", "never"), "never")
        self.assertEqual(tasks.effective_merge("ask", "auto"), "ask")

    def test_omitted_line_is_never_even_when_pr_toml_says_auto(self):
        self.toml('[merge]\npolicy = "auto"\n')
        self.assertEqual(self.effective("")[0], "never")

    def test_auto_line_without_pr_toml_is_auto(self):
        self.assertEqual(self.effective("merge auto · "), ("auto", "none"))

    def test_pr_toml_clamps_an_auto_line(self):
        for policy in ("ask", "never"):
            self.toml('[merge]\npolicy = "%s"\n' % policy)
            self.assertEqual(self.effective("merge auto · ")[0], policy)

    def test_after_merge_main_ci_from_either_side(self):
        self.assertEqual(self.effective("after_merge main_ci · ")[1], "main_ci")
        self.toml('[merge]\nafter_merge = "main_ci"\n')
        self.assertEqual(self.effective("after_merge none · ")[1], "main_ci")

    def next_state(self, fx):
        code, out, err = run("next", fx.path, env=self.env)
        self.assertEqual(code, 0, err)
        return out

    def assert_waits_until_merged(self, body, why, toml=None):
        if toml:
            self.toml(toml)
        fx = Fixture(self, body)
        out = self.next_state(fx)
        self.assertEqual(out["state"], "wait", out)
        self.assertEqual(out["merge_watch"], [{"id": "T1", "pr": self.PR, "why": why}])
        run("set", fx.path, "T1", "merged=now")
        out = self.next_state(fx)
        if out["state"] == "ready":  # a needs T1@merged dependent is free now
            run("set", fx.path, out["task"]["id"], "status=done")
            out = self.next_state(fx)
        self.assertEqual((out["state"], out["merge_watch"]), ("complete", []))

    def done(self, seg=""):
        return line(1, self.BASE + seg + "status done · pr " + self.PR, checked=True)

    def test_next_waits_for_merge_ask_or_auto(self):
        self.assert_waits_until_merged(self.done("merge ask · "), "merge")
        self.assert_waits_until_merged(self.done("merge auto · "), "merge")

    def test_next_completes_with_merge_never_and_nothing_else(self):
        fx = Fixture(self, self.done("merge auto · "))
        self.toml('[merge]\npolicy = "never"\n')
        out = self.next_state(fx)
        self.assertEqual((out["state"], out["merge_watch"]), ("complete", []))

    def test_next_waits_for_a_needs_merged_dependent(self):
        body = self.done() + line(2, "needs T1@merged · " + self.BASE + "status pending")
        self.assert_waits_until_merged(body, "needs")

    def test_next_waits_for_after_merge_main_ci(self):
        self.assert_waits_until_merged(self.done("after_merge main_ci · "), "after_merge")
        self.assert_waits_until_merged(self.done(), "after_merge", toml='[merge]\nafter_merge = "main_ci"\n')

    def test_next_waits_for_a_verify_segment(self):
        fx = Fixture(self, line(1, self.BASE + "verify cmd:true · status done · pr " + self.PR, checked=True))
        out = self.next_state(fx)
        self.assertEqual((out["state"], out["merge_watch"]), ("wait", [{"id": "T1", "pr": self.PR, "why": "verify"}]))
        run("set", fx.path, "T1", "merged=now", "verified=now")
        self.assertEqual(self.next_state(fx)["state"], "complete")

    def test_next_waits_for_main_ci_after_a_kit_merge(self):
        fx = Fixture(self, self.done())
        run("set", fx.path, "T1", "merge_sha=abc1234")
        out = self.next_state(fx)
        self.assertEqual((out["state"], out["merge_watch"]), ("wait", [{"id": "T1", "pr": self.PR, "why": "main_ci"}]))
        run("set", fx.path, "T1", "merged=now")
        self.assertEqual(self.next_state(fx)["state"], "complete")


class CardMergeCap(unittest.TestCase):
    """The check card and the trial only ever lower the merge policy of a `verify check:` task."""

    BASE = "repo . · tier haiku · gate pr · status pending · "

    def fixture(self, seg, advice="auto"):
        fx = Fixture(self, line(1, self.BASE + seg))
        kb = os.path.join(fx.root, "kb")
        os.makedirs(os.path.join(kb, "checks"))
        if advice is not None:
            with open(os.path.join(kb, "checks", "c.md"), "w") as f:
                f.write("---\ntype: check\nstatus: approved\nparams: []\nrun: c.sh\n"
                        "merge_advice: %s\n---\n" % advice)
        self.env = dict(os.environ, HOME=fx.root, XDG_CONFIG_HOME=os.path.join(fx.root, "cfg"),
                        HSK_CONFIG_JSON=json.dumps({"kb": {"dir": kb}}))
        return fx

    def get(self, seg, advice="auto"):
        fx = self.fixture(seg, advice)
        code, task, err = run("get", fx.path, "T1", env=self.env)
        self.assertEqual(code, 0, err)
        return task["effective_merge"], task.get("effective_merge_reason")

    def test_trial_is_a_runner_key(self):
        fx = self.fixture("verify check:c")
        for value in ("pass", "fail", "unknown"):
            code, _, err = run("set", fx.path, "T1", "trial=" + value, env=self.env)
            self.assertEqual(code, 0, err)
            self.assertIn("· trial %s" % value, fx.text())
        before = fx.text()
        self.assertNotEqual(run("set", fx.path, "T1", "trial=maybe", env=self.env)[0], 0)
        self.assertEqual(fx.text(), before)

    def test_lint_rejects_another_trial_value(self):
        for value, bad in (("maybe", True), ("unknown", False)):
            fx = self.fixture("verify check:c · trial " + value)
            _, out, err = run("lint", fx.path, env=self.env)
            self.assertIsNotNone(out, err)
            self.assertEqual(any("bad trial" in e for e in out["errors"]), bad, out["errors"])

    def test_card_advice_caps_an_auto_line(self):
        for advice in ("ask", "never"):
            self.assertEqual(self.get("merge auto · verify check:c", advice),
                             (advice, "check card c says %s" % advice))

    def test_card_never_raises_the_line(self):
        self.assertEqual(self.get("merge ask · verify check:c", "auto"), ("ask", None))
        self.assertEqual(self.get("merge never · verify check:c", "ask"), ("never", None))
        self.assertEqual(self.get("verify check:c", "auto"), ("never", None))

    def test_missing_card_caps_at_ask(self):
        self.assertEqual(self.get("merge auto · verify check:c", None),
                         ("ask", "check card c is missing"))

    def test_bad_advice_and_bad_name_cap_at_ask(self):
        self.assertEqual(self.get("merge auto · verify check:c", "sometimes"),
                         ("ask", "check card c has no valid merge_advice"))
        for spec in ("../checks/c", "c 'open"):
            merge, reason = self.get("merge auto · verify check:" + spec)
            self.assertEqual(merge, "ask", spec)
            self.assertIn("cannot read the check card", reason)

    def test_trial_caps(self):
        for trial, merge, reason in (
                ("pass", "ask", "check passes before the change, proves nothing"),
                ("unknown", "ask", "cannot evaluate"),
                ("maybe", "ask", "cannot evaluate"),
                ("fail", "auto", None)):
            self.assertEqual(self.get("merge auto · verify check:c · trial " + trial),
                             (merge, reason), trial)

    def test_strictest_of_card_and_trial_wins(self):
        self.assertEqual(self.get("merge auto · verify check:c · trial pass", "never"),
                         ("never", "check card c says never"))

    def test_pr_toml_still_tightens(self):
        fx = self.fixture("merge auto · verify check:c", "ask")
        gates = os.path.join(self.env["XDG_CONFIG_HOME"], "herdr-spec-kit", "gates")
        os.makedirs(gates)
        with open(os.path.join(gates, "pr.toml"), "w") as f:
            f.write('[merge]\npolicy = "never"\n')
        _, task, err = run("get", fx.path, "T1", env=self.env)
        self.assertEqual((task["effective_merge"], task.get("effective_merge_reason")),
                         ("never", None), err)

    def test_no_check_no_cap(self):
        self.assertEqual(self.get("merge auto · verify cmd:true · trial pass", None), ("auto", None))


class Board(unittest.TestCase):
    SESSION ="99999999-2222-3333-4444-555555555555"

    def setUp(self):
        body = (
            line(1, "repo . · tier haiku · gate pr · status done · pr https://x/1", checked=True)
            + line(2, "needs T1 · repo . · tier sonnet · effort high · gate pr · status running · session " + self.SESSION)
            + line(3, "needs T2 · repo . · tier opus · gate pr · status pending")
            + line(4, "repo . · tier haiku · gate pr · status blocked")
            + line(5, "needs T1@merged · repo . · tier haiku · gate pr · status pending")
            + line(6, "repo . · tier haiku · gate pr · verify cmd:true · status done · pr https://x/6", checked=True)
        )
        self.fx = Fixture(self, body, prefix="demo")
        self.state = os.path.join(self.fx.root, "state")
        self.env = dict(os.environ, XDG_STATE_HOME=self.state, CLAUDE_CONFIG_DIR=os.path.join(self.fx.root, "c"))

    def board(self, *extra):
        p = subprocess.run([sys.executable, SCRIPT, "board", self.fx.path] + list(extra),
                           capture_output=True, text=True, env=self.env)
        return p.returncode, p.stdout.splitlines()

    def test_fields(self):
        base = os.path.join(self.state, "herdr-spec-kit")
        os.makedirs(os.path.join(base, "sessions"))
        with open(os.path.join(base, "ledger.jsonl"), "w") as f:
            f.write(json.dumps({"spec": "demo", "task": "T1", "dollars": 0.5}) + "\n")
            f.write(json.dumps({"spec": "demo", "task": "T2", "dollars": 0.25}) + "\n")
            f.write(json.dumps({"spec": "demo", "task": "T2", "dollars": None}) + "\n")
            f.write(json.dumps({"spec": "other", "task": "T4", "dollars": 9}) + "\n")
        with open(os.path.join(base, "sessions", self.SESSION + ".json"), "w") as f:
            json.dump({"cost": 1.0, "context_pct": 41.6}, f)
        code, lines = self.board()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            "demo  run total $-",
            "T1  done  haiku  $0.50  ctx -%",
            "T2  running  sonnet:high  $1.00  ctx 42%",
            "T3  pending  opus  $-  ctx -%  T2",
            "T4  blocked  haiku  $-  ctx -%  person",
            "T5  pending  haiku  $-  ctx -%  PR https://x/1",
            "T6  done  haiku  $-  ctx -%  PR https://x/6",
        ])

    def test_ledger_exceeds_session(self):
        base = os.path.join(self.state, "herdr-spec-kit")
        os.makedirs(os.path.join(base, "sessions"))
        with open(os.path.join(base, "ledger.jsonl"), "w") as f:
            f.write(json.dumps({"spec": "demo", "task": "T2", "dollars": 2.0}) + "\n")
        with open(os.path.join(base, "sessions", self.SESSION + ".json"), "w") as f:
            json.dump({"cost": 0.5, "context_pct": 10}, f)
        self.assertIn("T2  running  sonnet:high  $2.00  ctx 10%", self.board()[1][2])

    def test_missing_files(self):
        code, lines = self.board()
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 7)
        self.assertEqual(lines[2], "T2  running  sonnet:high  $-  ctx -%")

    def test_waiting_task_shows_session_cost_and_watch_summary(self):
        s2, s3 = "88888888-2222-3333-4444-555555555555", "77777777-2222-3333-4444-555555555555"
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · status waiting · pr https://x/pull/42 · session " + s2)
                     + line(2, "repo . · tier haiku · gate pr · status waiting · pr https://x/pull/43 · session " + s3)
                     + line(3, "repo . · tier haiku · gate pr · status waiting · pr https://x/pull/44"), prefix="demo")
        base = os.path.join(self.state, "herdr-spec-kit")
        os.makedirs(os.path.join(base, "sessions"))
        for s, c in ((s2, 0.4), (s3, 0.7)):
            with open(os.path.join(base, "sessions", s + ".json"), "w") as f:
                json.dump({"cost": c, "context_pct": 20}, f)
        with open(os.path.join(base, "ledger.jsonl"), "w") as f:
            f.write(json.dumps({"spec": "demo", "task": "T2", "dollars": 0.25}) + "\n")
        hand = os.path.join(fx.plans, "demo-handoffs")
        os.makedirs(hand)
        with open(os.path.join(hand, ".T1.watch.json"), "w") as f:
            json.dump({"stage": "checks", "summary": "PR #42: checks 4/6, review required, polled 1m ago"}, f)
        with open(os.path.join(hand, ".T3.watch.json"), "w") as f:
            f.write("{not json")
        p = subprocess.run([sys.executable, SCRIPT, "board", fx.path], capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.splitlines()[1:], [
            "T1  waiting  haiku  $0.40  ctx 20%  PR #42: checks 4/6, review required, polled 1m ago",
            "T2  waiting  haiku  $0.25  ctx -%  PR https://x/pull/43",
            "T3  waiting  haiku  $-  ctx -%  PR https://x/pull/44",
        ])

    def test_run_header(self):
        base = os.path.join(self.state, "herdr-spec-kit", "runs", "demo")
        os.makedirs(base)
        with open(os.path.join(base, "sessions.jsonl"), "w") as f:
            f.write(json.dumps({"run": "demo", "role": "planner", "session": "p1", "program": "claude"}) + "\n")
            f.write(json.dumps({"run": "demo", "role": "plan-review", "session": None, "program": "agent"}) + "\n")
        self.assertEqual(self.board()[1][0], "demo  run total $0.00  1 roles  + 1 unpriced")

    def test_watch_arguments_parse(self):
        p = subprocess.run([sys.executable, SCRIPT, "board", self.fx.path, "--interval", "x"],
                           capture_output=True, text=True, env=self.env)
        self.assertNotEqual(p.returncode, 0)


class Stats(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="stats-test-")
        self.addCleanup(shutil.rmtree, self.dir)
        self.env = dict(os.environ, XDG_STATE_HOME=self.dir)
        self.ledger = os.path.join(self.dir, "herdr-spec-kit", "ledger.jsonl")

    def write(self, rows, extra=""):
        os.makedirs(os.path.dirname(self.ledger), exist_ok=True)
        with open(self.ledger, "w") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows) + extra)

    def stats(self, *args):
        p = subprocess.run([sys.executable, SCRIPT, "stats"] + list(args), capture_output=True, text=True, env=self.env)
        return p.returncode, p.stdout.splitlines()

    def row(self, kind, tier, effort, attempt=1, result="pass", dollars=0.1, requests=10):
        return {"kind": kind, "tier": tier, "effort": effort, "attempt": attempt, "result": result,
                "dollars": dollars, "requests": requests}

    def test_missing_ledger(self):
        self.assertEqual(self.stats(), (0, ["no ledger"]))

    def test_lines_and_numbers(self):
        rows = [self.row("docs", "sonnet", "medium", dollars=0.10, requests=4),
                self.row("docs", "sonnet", "medium", result="fail", dollars=0.30, requests=8),
                self.row("docs", "sonnet", "medium", attempt=2, dollars=None, requests=12),
                self.row("docs", "sonnet", "medium", dollars=0.20, requests=None),
                self.row(None, "haiku", None, attempt=2)]
        self.write(rows, "\nnot json\n")
        code, lines = self.stats()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            "docs  sonnet:medium  n=4  first-try pass=67%  median $0.2000  p75 requests=12",
            "none  haiku  n=1  first-try pass=-  median $0.1000  p75 requests=10"])

    def test_at_most_30_lines(self):
        self.write([self.row("k%d" % i, "sonnet", "low") for i in range(40)])
        _, lines = self.stats()
        self.assertEqual(len(lines), 30)

    def test_kind_filter(self):
        self.write([self.row("a", "sonnet", "low"), self.row("b", "sonnet", "low"), self.row(None, "opus", "high")])
        _, lines = self.stats("--kind", "b")
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("b  sonnet:low  n=1"))
        _, lines = self.stats("--kind", "none")
        self.assertTrue(lines[0].startswith("none  opus:high"))



class Reorder(unittest.TestCase):
    """tasks.py reorder: a task's place and needs, refused once its group started, and the person's yes."""

    YES = ("--yes", "--request", "do the docs first")
    TABLE = "| ID | Title | Needs | Worker | Repo | Size | Tier | Gate |"

    def fixture(self, *rests, status="approved", base=None):
        """T1.. from their extra segments; no status segment means pending. base: {n: branch it starts from}."""
        body, heads = "", {}
        for n, rest in enumerate(rests, 1):
            worker = re.search(r"worker (W\d+)", rest)
            heads[n] = heads.setdefault(worker.group(1), n) if worker else n
            done = "status done" in rest
            body += line(n, (rest + " · " if rest else "") + "repo . · tier haiku · effort medium"
                         + ("" if "gate " in rest else " · gate pr · merge ask")
                         + ("" if "status " in rest else " · status pending"), checked=done)
        fx = Fixture(self, body, status=status)
        for n in heads:
            if isinstance(n, int):
                fx.write_brief(n, AddAndAmend.BRIEF.format(n=n, branch="x/T%d" % heads[n],
                                                             card=AddAndAmend.HAIKU_CARD)
                               .replace("from `main`", "from `%s`" % (base or {}).get(n, "main")))
        self.env = dict(os.environ, XDG_STATE_HOME=os.path.join(fx.root, "state"))
        return fx

    def reorder(self, fx, *args):
        return run("reorder", fx.path, *args, env=self.env)

    def order(self, fx):
        return re.findall(r"^- \[.\] .*? · (T\d+) · ", fx.text(), re.M)

    def events(self, fx):
        path = os.path.join(fx.root, "state", "herdr-spec-kit", "runs", "x", "events.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(l) for l in f]

    def refused(self, fx, code, message, *args):
        before = fx.text()
        got, _, err = self.reorder(fx, *args)
        self.assertEqual(got, code, err)
        self.assertIn(message, err)
        self.assertEqual(fx.text(), before)
        self.assertEqual(self.events(fx), [])
        return err

    def test_a_moved_task_is_the_next_one_and_the_change_is_logged(self):
        fx = self.fixture("", "", "")
        self.assertEqual(run("next", fx.path)[1]["task"]["id"], "T1")
        code, out, err = self.reorder(fx, "T3", "--before", "T1", *self.YES)
        self.assertEqual(code, 0, err)
        self.assertEqual((out["before"], out["after"]), (["T1", "T2", "T3"], ["T3", "T1", "T2"]))
        self.assertEqual(out["say"], "Order: T1, T2, T3 -> T3, T1, T2.")
        self.assertEqual(self.order(fx), ["T3", "T1", "T2"])
        self.assertEqual(run("next", fx.path)[1]["task"]["id"], "T3")
        (e,) = self.events(fx)
        self.assertEqual((e["event"], e["task"], e["why"], e["request"]),
                         ("reordered", "T3", out["say"], "do the docs first"))

    def test_an_approved_file_needs_the_yes_and_the_words(self):
        fx = self.fixture("", "")
        for flags in ((), ("--yes",), ("--request", "swap them"), ("--yes", "--request", " ")):
            err = self.refused(fx, 4, "needs the person's yes", "T2", "--before", "T1", *flags)
            self.assertIn("Order: T1, T2 -> T2, T1.", err)
            self.assertEqual(len(err.splitlines()), 1)

    def test_a_draft_needs_no_yes_and_logs_nothing(self):
        fx = self.fixture("", "", status="draft")
        code, _, err = self.reorder(fx, "T1", "--after", "T2")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.order(fx), self.events(fx)), (["T2", "T1"], []))

    def test_order_and_needs_change_in_one_write(self):
        fx = self.fixture("", "needs T1", "needs T2")
        code, out, err = self.reorder(fx, "T3", "--before", "T2", "--needs", "T1@merged", *self.YES)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["needs"], {"before": "T2", "after": "T1@merged"})
        self.assertIn("T3 needs: T2 -> T1@merged.", out["say"])
        self.assertEqual(self.order(fx), ["T1", "T3", "T2"])
        code, _, err = self.reorder(fx, "T3", "--needs", "none", *self.YES)
        self.assertEqual(code, 0, err)
        self.assertEqual(run("get", fx.path, "T3")[1]["needs"], [])
        code, _, err = self.reorder(fx, "T3", "--needs", "T1", *self.YES)
        self.assertEqual(code, 0, err)
        self.assertIn("· T3 · needs T1 · repo", fx.text())
        self.assertEqual(run("lint", fx.path, "--plan")[0], 0)

    def test_cycles_and_needs_on_a_later_task_are_refused(self):
        fx = self.fixture("", "needs T1", "")
        self.refused(fx, 2, "needs cycle", "T1", "--needs", "T2", *self.YES)
        self.refused(fx, 2, "T2: needs T3, which comes after it", "T2", "--needs", "T3", *self.YES)
        self.refused(fx, 2, "T2: needs T1, which comes after it", "T2", "--before", "T1", *self.YES)
        self.refused(fx, 2, "T2: needs T1, which comes after it", "T1", "--after", "T2", *self.YES)
        self.refused(fx, 2, "needs T9, which is not a task", "T2", "--needs", "T9", *self.YES)

    def test_a_started_task_is_refused(self):
        for state, why in (("status running", "is running"), ("status waiting · pr u", "is waiting"),
                           ("status blocked", "is blocked"), ("status done", "is done"),
                           ("status pending · pr u", "has a PR"), ("status pending · merge_sha abcdef1", "is merged"),
                           ("status pending · attempts haiku", "already been attempted")):
            with self.subTest(state=state):
                fx = self.fixture("", state, "")
                self.refused(fx, 4, why, "T2", "--after", "T3", *self.YES)
                self.refused(fx, 4, why, "T2", "--needs", "T1", *self.YES)
        # Nothing runs before a started task; after it is fine.
        fx = self.fixture("status done", "", "")
        self.refused(fx, 4, "nothing can run before it", "T3", "--before", "T1", *self.YES)
        self.assertEqual(self.reorder(fx, "T3", "--after", "T1", *self.YES)[0], 0)

    def test_a_task_being_dispatched_is_refused(self):
        fx = self.fixture("", "")
        git = ["git", "-C", fx.root, "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(git + ["init", "-q"], check=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "base"], check=True)
        self.assertEqual(run("branch", fx.path, "T1")[0], 0)
        self.refused(fx, 4, "already has a worktree", "T1", "--after", "T2", *self.YES)

    def test_a_worker_group_moves_as_one_and_is_never_split(self):
        first = "worker W1 · gate cmd:true"
        fx = self.fixture(first, "needs T1 · worker W1", "")
        self.refused(fx, 1, "moves as one", "T2", "--before", "T1", *self.YES)
        self.refused(fx, 2, "consecutive", "T3", "--after", "T1", *self.YES)
        code, out, err = self.reorder(fx, "T2", "--after", "T3", *self.YES)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.order(fx), ["T3", "T1", "T2"])
        self.assertIn("T1, T2 move together (worker W1)", out["say"])
        fx = self.fixture(first + " · status done", "needs T1 · worker W1", "")
        self.refused(fx, 4, "T1 is done", "T2", "--after", "T3", *self.YES)

    def test_a_stacked_branch_keeps_its_need(self):
        fx = self.fixture("", "needs T1", base={2: "x/T1"})
        self.refused(fx, 2, "must need T1", "T2", "--needs", "none", *self.YES)
        self.assertEqual(self.reorder(fx, "T2", "--needs", "T1@merged", *self.YES)[0], 0)

    def test_usage_errors(self):
        fx = self.fixture("", "")
        self.refused(fx, 1, "give --before, --after or --needs", "T1", *self.YES)
        self.refused(fx, 1, "nothing to change", "T1", "--before", "T2", *self.YES)
        self.refused(fx, 1, "next to itself", "T1", "--before", "T1", *self.YES)
        self.refused(fx, 1, "unknown task T9", "T1", "--after", "T9", *self.YES)
        self.refused(fx, 1, "bad needs entry", "T2", "--needs", "T1@soon", *self.YES)

    def test_other_lines_stay_and_the_plan_table_follows(self):
        fx = self.fixture("", "")
        lines = fx.text().split("\n")
        i = next(i for i, l in enumerate(lines) if "· T2 ·" in l)
        lines.insert(i, "A note between tasks.")
        with open(fx.path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        plan = os.path.join(fx.plans, "x-plan.md")
        with open(plan, "w", encoding="utf-8") as f:
            f.write("# Plan\n\n## Tasks\n%s\n|---|\n| old |\n\n## Coverage\n| C | Task |\n|---|---|\n| a | T1, T2 |\n"
                    % self.TABLE)
        code, out, err = self.reorder(fx, "T2", "--before", "T1", *self.YES)
        self.assertEqual((code, out and out["plan"]), (0, plan), err)
        after = fx.text().split("\n")
        self.assertEqual(after[i], "A note between tasks.")
        self.assertIn("· T2 ·", after[i - 1])
        self.assertIn("· T1 ·", after[i + 1])
        with open(plan, encoding="utf-8") as f:
            text = f.read()
        table = subprocess.run([sys.executable, SCRIPT, "table", fx.path], capture_output=True, text=True).stdout
        self.assertEqual(text, "# Plan\n\n## Tasks\n%s\n## Coverage\n| C | Task |\n|---|---|\n| a | T1, T2 |\n"
                         % table)


if __name__ == "__main__":
    unittest.main()


class Tail(unittest.TestCase):
    def test_tail_keeps_error_lines_and_the_last_80(self):
        sys.path.insert(0, os.path.dirname(SCRIPT))
        import tasks
        d = tempfile.mkdtemp(prefix="tail-test-")
        self.addCleanup(shutil.rmtree, d)
        log = os.path.join(d, "T1-gate.log")
        with open(log, "w") as f:
            f.write("\n".join(["ok %d" % i for i in range(100)] + ["ERROR: boom"] + ["x %d" % i for i in range(100)]))
        with open(tasks.write_tail(log)) as f:
            text = f.read()
        self.assertIn("101: ERROR: boom", text)
        self.assertIn("x 99", text)
        self.assertNotIn("ok 5\n", text)
        self.assertIn("The last 80 of 201 lines", text)


class PlanTools(unittest.TestCase):
    def setUp(self):
        body = (line(1, "worker W1 · repo . · tier sonnet · effort medium · gate cmd:python3 -m unittest · status pending")
                + line(2, "needs T1, T3 · worker W1 · repo . · tier haiku · effort low · gate cmd:nosuchtool-xyz run · status pending")
                + line(3, "repo . · tier opus · effort high · advisor none · gate pr · status pending"))
        self.fx = Fixture(self, body, prefix="p")
        for n, title, branch in ((1, "Add | API", "p/T1"), (2, "Wire it", "p/T1"), (3, "Docs", "p/T1")):
            self.fx.write_brief(n, "# T%d: %s\n\nSize: S.\n\n## Scope\n- Branch: `%s`, from `main`\n\n## Handoff\nx\n"
                                % (n, title, branch))
        with open(os.path.join(self.fx.plans, "p-plan.md"), "w") as f:
            f.write("# Plan\n\n## Coverage\n| Criterion | Task |\n|---|---|\n| a | T1 |\n| b | |\n| c | T9 |\n\n## Risks\n")

    def test_table(self):
        p = subprocess.run([sys.executable, SCRIPT, "table", self.fx.path], capture_output=True, text=True)
        rows = p.stdout.splitlines()
        self.assertEqual(rows[0], "| ID | Title | Needs | Worker | Repo | Size | Tier | Gate |")
        self.assertEqual(rows[2], "| [[p-briefs/T1\\|T1]] | Add / API | none | W1 | `.` | S | sonnet:medium | cmd |")
        self.assertEqual(rows[3], "| [[p-briefs/T2\\|T2]] | Wire it | T1, T3 | W1 | `.` | S | haiku:low | cmd |")

    def test_lint_plan(self):
        code, out, _ = run("lint", self.fx.path, "--plan")
        errors = "\n".join(out["errors"])
        warnings = "\n".join(out["warnings"])
        self.assertIn("plan: T2: needs T3, which comes after it", errors)
        self.assertIn("plan: T3: the brief's branch p/T1 is not its group's branch p/T3", errors)
        self.assertIn("plan: Coverage row with no task: | b | |", errors)
        self.assertIn("plan: Coverage names T9, which is not a task", errors)
        self.assertIn("plan: T2: the gate's first word 'nosuchtool-xyz'", warnings)
        self.assertNotIn("python3", warnings)
        self.assertIn("plan: T3 covers no acceptance criterion", warnings)
        code, out, _ = run("lint", self.fx.path)
        self.assertFalse(any(e.startswith("plan:") for e in out["errors"]))

    def test_size_card(self):
        sys.path.insert(0, os.path.dirname(SCRIPT))
        import tasks
        out = tasks.size_card({"D": 1, "S": 0, "V": 1, "R": 0, "N": 0, "C": 0}, "api")
        self.assertEqual(out["card"], "D1 S0 V1 R0 N0 C0 → sonnet:medium · advisor opus")
        self.assertEqual(out["segments"], "tier sonnet · effort medium · advisor opus · kind api")
        self.assertEqual(tasks.size_card({"D": 0, "S": 0, "V": 0, "R": 0, "N": 0, "C": 0})["card"],
                         "D0 S0 V0 R0 N0 C0 → haiku:medium · advisor none")


class RoleStats(unittest.TestCase):
    def test_role_lines_apart_from_worker_stats(self):
        d = tempfile.mkdtemp(prefix="stats-test-")
        self.addCleanup(shutil.rmtree, d)
        os.makedirs(os.path.join(d, "herdr-spec-kit"))
        with open(os.path.join(d, "herdr-spec-kit", "ledger.jsonl"), "w") as f:
            f.write(json.dumps({"role": "worker", "kind": "api", "tier": "sonnet", "effort": "low", "dollars": 0.1, "attempt": 1, "result": "pass"}) + "\n")
            f.write(json.dumps({"role": "spec", "model": "opus", "effort": "medium", "dollars": 2.0}) + "\n")
        env = dict(os.environ, XDG_STATE_HOME=d)
        p = subprocess.run([sys.executable, SCRIPT, "stats"], capture_output=True, text=True, env=env)
        self.assertEqual(len(p.stdout.splitlines()), 1)
        self.assertTrue(p.stdout.startswith("api  sonnet:low  n=1"))
        p = subprocess.run([sys.executable, SCRIPT, "stats", "--role", "spec"], capture_output=True, text=True, env=env)
        self.assertTrue(p.stdout.startswith("spec  opus:medium  n=1  first-try pass=-  median $2.0000"))


class AddAndAmend(unittest.TestCase):
    """tasks.py add and tasks.py amend: add or modify tasks and briefs with lint --plan enforcement."""

    BRIEF = (
        "# T{n}: Follow-up task\n\n"
        "Deliver the split-out work.\n\n"
        "## Scope\n"
        "- In: `src/a.py`\n"
        "- Out: `src/b.py`\n"
        "- Branch: `{branch}`, from `main`\n\n"
        "## Sizing\n"
        "{card}\n\n"
        "## Gate\n"
        "pr\n\n"
        "## Handoff\n"
        "Write your handoff to plans/x-handoffs/T{n}.md.\n"
    )
    HAIKU_CARD = "D0 S0 V1 R0 N0 C0 → haiku:medium · advisor none"
    SONNET_CARD = "D0 S1 V1 R0 N0 C0 → sonnet:medium · advisor none"

    def make_fixture(self, body=None, briefs=None):
        if body is None:
            body = (
                line(1, "repo . · tier haiku · effort medium · gate pr · merge ask · status done", checked=True)
                + line(2, "needs T1 · repo . · tier haiku · effort medium · gate pr · merge ask · status pending")
            )
        fx = Fixture(self, body)
        for n in (briefs if briefs is not None else [1, 2]):
            fx.write_brief(n, self.BRIEF.format(n=n, branch="x/T%d" % n, card=self.HAIKU_CARD))
        return fx

    def draft(self, fx, name, text):
        p = os.path.join(fx.root, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_add_inserts_after_task_auto_id_and_writes_brief(self):
        fx = self.make_fixture()
        before_lines = fx.text().splitlines()
        draft = self.draft(fx, "draft.md", self.BRIEF.format(n=3, branch="x/T3", card=self.SONNET_CARD))
        code, out, err = run(
            "add", fx.path, "--after", "T1",
            "--line", "needs T1 · repo . · tier sonnet · effort medium · gate pr · merge ask",
            "--brief", draft,
        )
        self.assertEqual(code, 0, err)
        self.assertEqual((out["ok"], out["id"]), (True, "T3"))
        self.assertEqual(out["line"],
                         "- [ ] [[x-briefs/T3]] · T3 · needs T1 · repo . · tier sonnet · effort medium · "
                         "gate pr · merge ask · status pending")
        after_lines = fx.text().splitlines()
        self.assertEqual(len(after_lines), len(before_lines) + 1)
        t1_idx = next(i for i, l in enumerate(after_lines) if "· T1 ·" in l)
        self.assertIn("· T3 ·", after_lines[t1_idx + 1])
        self.assertIn("· T2 ·", after_lines[t1_idx + 2])
        self.assertTrue(os.path.isfile(out["brief"]))
        with open(out["brief"], encoding="utf-8") as f:
            self.assertIn("# T3: Follow-up task", f.read())
        code, lout, lerr = run("lint", fx.path, "--plan")
        self.assertEqual(code, 0, (lout, lerr))

    def test_add_default_end_explicit_id_and_stdin_brief(self):
        fx = self.make_fixture()
        brief_text = self.BRIEF.format(n=5, branch="x/T5", card=self.HAIKU_CARD)
        p = subprocess.run(
            [sys.executable, SCRIPT, "add", fx.path, "--id", "T5",
             "--line", "needs T2 · repo . · tier haiku · effort medium · gate pr · merge never",
             "--brief", "-"],
            input=brief_text, capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual((out["ok"], out["id"]), (True, "T5"))
        lines = [l for l in fx.text().splitlines() if l.startswith("- [")]
        self.assertIn("· T5 ·", lines[-1])
        # Duplicate ID is refused.
        draft = self.draft(fx, "dup.md", brief_text)
        code, _, err = run(
            "add", fx.path, "--id", "T5",
            "--line", "repo . · tier haiku · effort medium · gate pr · merge never",
            "--brief", draft,
        )
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

    def test_add_refuses_lint_errors_without_writing_files(self):
        fx = self.make_fixture()
        before = fx.text()
        brief_dest = os.path.join(fx.plans, "x-briefs", "T3.md")
        good_draft = self.draft(fx, "good.md", self.BRIEF.format(n=3, branch="x/T3", card=self.HAIKU_CARD))
        # Missing explicit merge on PR task (lint --plan check).
        code, out, err = run(
            "add", fx.path, "--after", "T2",
            "--line", "needs T2 · repo . · tier haiku · effort medium · gate pr",
            "--brief", good_draft,
        )
        self.assertEqual(code, 2)
        self.assertFalse(out["ok"])
        self.assertIn("merge", "\n".join(out["errors"]))
        self.assertIn("merge", err)
        self.assertEqual(fx.text(), before)
        self.assertFalse(os.path.exists(brief_dest))
        # Brief with wrong branch.
        bad_branch = self.draft(fx, "branch.md", self.BRIEF.format(n=3, branch="x/T1", card=self.HAIKU_CARD))
        code, out, _ = run(
            "add", fx.path, "--line", "repo . · tier haiku · effort medium · gate pr · merge ask",
            "--brief", bad_branch,
        )
        self.assertEqual(code, 2)
        self.assertIn("branch", "\n".join(out["errors"]))
        self.assertEqual(fx.text(), before)
        self.assertFalse(os.path.exists(brief_dest))
        # Brief naming -spec.md.
        bad_spec = self.draft(fx, "spec.md", self.BRIEF.format(n=3, branch="x/T3", card=self.HAIKU_CARD) + "See x-spec.md.\n")
        code, out, _ = run(
            "add", fx.path, "--line", "repo . · tier haiku · effort medium · gate pr · merge ask",
            "--brief", bad_spec,
        )
        self.assertEqual(code, 2)
        self.assertIn("-spec.md", "\n".join(out["errors"]))
        self.assertEqual(fx.text(), before)
        self.assertFalse(os.path.exists(brief_dest))
        # Sizing card mismatch with task line.
        code, out, _ = run(
            "add", fx.path, "--line", "repo . · tier sonnet · effort medium · gate pr · merge ask",
            "--brief", good_draft,
        )
        self.assertEqual(code, 2)
        self.assertIn("sizing card", "\n".join(out["errors"]))
        self.assertEqual(fx.text(), before)
        self.assertFalse(os.path.exists(brief_dest))

    def test_add_refuses_unknown_after_and_existing_brief_but_accepts_same_path(self):
        fx = self.make_fixture()
        draft = self.draft(fx, "t3.md", self.BRIEF.format(n=3, branch="x/T3", card=self.HAIKU_CARD))
        code, _, err = run(
            "add", fx.path, "--after", "T99",
            "--line", "repo . · tier haiku · effort medium · gate pr · merge ask",
            "--brief", draft,
        )
        self.assertEqual(code, 1)
        self.assertIn("T99", err)
        # Pre-existing brief at destination: refuses another source path, accepts the destination itself.
        dest = os.path.join(fx.plans, "x-briefs", "T3.md")
        fx.write_brief(3, self.BRIEF.format(n=3, branch="x/T3", card=self.HAIKU_CARD))
        code, _, err = run(
            "add", fx.path, "--line", "repo . · tier haiku · effort medium · gate pr · merge ask",
            "--brief", draft,
        )
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        code, out, err = run(
            "add", fx.path, "--line", "repo . · tier haiku · effort medium · gate pr · merge ask",
            "--brief", dest,
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out["id"], "T3")

    def test_amend_scope_updates_brief_and_preserves_branch(self):
        fx = self.make_fixture()
        before_tasks = fx.text()
        code, out, err = run("amend", fx.path, "T2", "scope=Drop src/a.py; moved to T3")
        self.assertEqual(code, 0, err)
        self.assertEqual((out["ok"], out["id"], out["changed"]["scope"]),
                         (True, "T2", "Drop src/a.py; moved to T3"))
        self.assertEqual(fx.text(), before_tasks)
        with open(os.path.join(fx.plans, "x-briefs", "T2.md"), encoding="utf-8") as f:
            brief = f.read()
        self.assertIn("- Branch: `x/T2`, from `main`", brief)
        self.assertRegex(brief, r"- Amended \(\d{4}-\d{2}-\d{2}\): Drop src/a\.py; moved to T3\n\n## Sizing")
        self.assertEqual(run("lint", fx.path, "--plan")[0], 0)
        # Brief without ## Scope gets one inserted before ## Handoff.
        fx.write_brief(1, "# T1: Minimal\n\n## Sizing\n" + self.HAIKU_CARD + "\n\n## Handoff\nx\n")
        code, out, err = run("amend", fx.path, "T1", "scope=Only touch docs")
        self.assertEqual(code, 0, err)
        with open(os.path.join(fx.plans, "x-briefs", "T1.md"), encoding="utf-8") as f:
            b1 = f.read()
        self.assertRegex(b1, r"## Scope\n- Amended \(\d{4}-\d{2}-\d{2}\): Only touch docs\n\n## Handoff")
        # Scope naming -spec.md is refused and brief is untouched.
        code, out, _ = run("amend", fx.path, "T1", "scope=See x-spec.md")
        self.assertEqual(code, 2)
        self.assertIn("-spec.md", "\n".join(out["errors"]))
        with open(os.path.join(fx.plans, "x-briefs", "T1.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), b1)

    def test_amend_plan_keys_flags_brief_and_refusals(self):
        fx = self.make_fixture()
        code, out, err = run(
            "amend", fx.path, "T2",
            "merge=auto", "after_merge=main_ci", "kind=api", "carry=on",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out["changed"],
                         {"merge": "auto", "after_merge": "main_ci", "kind": "api", "carry": True})
        # New plan segments sit before `status`.
        t2_line = [l for l in fx.text().splitlines() if "· T2 ·" in l][0]
        self.assertLess(t2_line.index("kind api"), t2_line.index("status pending"))
        self.assertIn(" · carry · ", t2_line)
        # Clear a segment and a flag.
        code, out, err = run("amend", fx.path, "T2", "kind=", "carry=")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["changed"], {"kind": None, "carry": False})
        # Replace brief together with tier change matching the new brief's sizing card.
        new_brief = self.draft(fx, "new_t2.md", self.BRIEF.format(n=2, branch="x/T2", card=self.SONNET_CARD))
        code, out, err = run("amend", fx.path, "T2", "--brief", new_brief, "tier=sonnet")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["changed"]["tier"], "sonnet")
        self.assertEqual(run("lint", fx.path, "--plan")[0], 0)
        # Runner key is refused.
        code, _, err = run("amend", fx.path, "T2", "status=done")
        self.assertEqual(code, 1)
        self.assertIn("tasks.py set", err)
        code, _, err = run("amend", fx.path, "T2", "needs=")
        self.assertEqual(code, 1)
        self.assertIn("reorder", err)
        # Removing merge from a PR task is refused by lint --plan, leaving file untouched.
        before = fx.text()
        code, out, _ = run("amend", fx.path, "T2", "merge=")
        self.assertEqual(code, 2)
        self.assertIn("merge", "\n".join(out["errors"]))
        self.assertEqual(fx.text(), before)
        # Changing tier without matching the brief's sizing card is refused.
        code, out, _ = run("amend", fx.path, "T2", "tier=opus")
        self.assertEqual(code, 2)
        self.assertIn("sizing card", "\n".join(out["errors"]))
        self.assertEqual(fx.text(), before)
