"""Tests for skills/run/scripts/tasks.py.

Run from the repo root: python3 -m unittest discover -s tests -v
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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
        code, task, err = run("set", self.fx.path, "T3", "status=running")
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

    def test_ready_lowest_number(self):
        body = (
            line(1, "repo . · tier haiku · gate pr · status done", checked=True)
            + line(10, "needs T1 · repo . · tier haiku · gate pr · status pending")
            + line(2, "needs T1@pr-ready · repo . · tier haiku · gate pr · status pending")
            + line(3, "needs T2 · repo . · tier haiku · gate pr · status pending")
        )
        code, out, _ = self.nxt(body)
        self.assertEqual(code, 0)
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["task"]["id"], "T2")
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
        self.assertEqual(out["task"]["id"], "T3")
        self.assertEqual(out["running"], ["T3", "T4"])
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
        _, task, _ = run("set", self.fx.path, "T1", "status=done")
        self.assertTrue(task["checked"])
        self.assertIn("- [x] [[x-briefs/T1]] · T1 ·", self.fx.text())
        _, task, _ = run("set", self.fx.path, "T1", "status=blocked")
        self.assertFalse(task["checked"])
        self.assertIn("- [ ] [[x-briefs/T1]] · T1 ·", self.fx.text())

    def test_dispatch_record_order_and_started_now(self):
        code, task, err = run("set", self.fx.path, "T1", "started=now", "term=t6w", "tab=tb9",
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
        _, task, _ = run("set", self.fx.path, "T2", "attempts=+sonnet")
        self.assertEqual(task["attempts"], ["sonnet", "sonnet"])
        self.assertIn("attempts sonnet>sonnet", self.fx.text())
        _, task, _ = run("set", self.fx.path, "T2", "attempts=opus")
        self.assertEqual(task["attempts"], ["opus"])

    def test_empty_value_removes_segment(self):
        _, task, _ = run("set", self.fx.path, "T2", "tab=")
        self.assertIsNone(task["tab"])
        self.assertNotIn("tab tb1", self.fx.text())
        self.assertIn("[[x-plan#Task 2]] · T2 · repo . · tier sonnet · gate pr · status running"
                      " · attempts sonnet\n", self.fx.text())

    def test_owner_is_recorded_after_attempts_and_before_term(self):
        code, task, err = run("set", self.fx.path, "T1", "owner=t5", "term=t6w",
                              "status=running", "attempts=+haiku")
        self.assertEqual(code, 0, err)
        self.assertEqual(task["owner"], "t5")
        self.assertIn("· attempts haiku · owner t5 · term t6w", self.fx.text())

    def test_refuses_plan_owned_keys(self):
        before = self.fx.text()
        for kv in ("tier=opus", "gate=manual", "repo=../b", "needs=T2", "tier="):
            code, _, _ = run("set", self.fx.path, "T1", "status=done", kv)
            self.assertEqual(code, 1, kv)
        self.assertEqual(self.fx.text(), before)

    def test_refuses_bad_values(self):
        before = self.fx.text()
        for kv in ("status=finished", "attempts=+gpt", "attempts=haiku>big", "started=yesterday"):
            code, _, _ = run("set", self.fx.path, "T1", kv)
            self.assertEqual(code, 1, kv)
        self.assertEqual(self.fx.text(), before)

    def test_unknown_task(self):
        code, _, err = run("set", self.fx.path, "T7", "status=done")
        self.assertEqual(code, 1)
        self.assertIn("T7", err)
        code, _, _ = run("get", self.fx.path, "T7")
        self.assertEqual(code, 1)

    def test_unknown_segment_and_links_preserved(self):
        run("set", self.fx.path, "T1", "status=running")
        run("set", self.fx.path, "T2", "status=done", "pr=https://f/2")
        text = self.fx.text()
        self.assertIn("· status running · color blue\n", text)
        self.assertIn("- [x] [[x-plan#Task 2]] · T2 ·", text)
        self.assertIn("· pr https://f/2\n", text)

    def test_crlf_preserved(self):
        raw = header().replace("\n", "\r\n") + line(
            1, "repo . · tier haiku · gate pr · status pending").replace("\n", "\r\n")
        fx = Fixture(self, None, raw=raw)
        run("set", fx.path, "T1", "status=done")
        self.assertEqual(fx.text(), raw.replace("- [ ]", "- [x]").replace("pending", "done"))


class Lint(unittest.TestCase):
    CLEAN = (
        line(1, "repo ../app · tier haiku · gate cmd:pnpm test -- a.test.ts · status pending")
        + line(2, "needs T1 · repo . · tier sonnet · gate manual · status pending")
        + line(3, "needs T1@merged, T2 · repo . · tier opus · gate pr · status done", checked=True)
    )

    def lint(self, body, briefs=(1, 2, 3)):
        fx = Fixture(self, body, status="draft", briefs=briefs)
        code, out, _ = run("lint", fx.path)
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

    def test_missing_effort_warns_but_passes_except_haiku(self):
        code, out, _ = self.lint(self.CLEAN)
        self.assertEqual(code, 0)
        self.assertEqual(len(out["warnings"]), 2)
        self.assertTrue(all(w.startswith(("T2: ", "T3: ")) for w in out["warnings"]))

    def test_effort_segment_valid_and_exposed(self):
        body = line(1, "repo . · tier opus · effort low · gate pr · status pending")
        code, out, fx = self.lint(body, briefs=(1,))
        self.assertEqual((code, out), (0, {"ok": True, "errors": [], "warnings": []}))
        _, task, _ = run("get", fx.path, "T1")
        self.assertEqual(task["effort"], "low")

    def test_bad_effort_and_haiku_effort_fail(self):
        body = (line(1, "repo . · tier opus · effort huge · gate pr · status pending")
                + line(2, "repo . · tier haiku · effort low · gate pr · status pending"))
        code, out, _ = self.lint(body, briefs=(1, 2))
        self.assertEqual(code, 2)
        self.assertEqual(len(out["errors"]), 2)

    def test_attempts_may_record_effort(self):
        body = line(1, "repo . · tier opus · gate pr · status running · attempts opus:low>opus:medium")
        code, out, fx = self.lint(body, briefs=(1,))
        self.assertEqual(code, 0, out)
        _, task, _ = run("get", fx.path, "T1")
        self.assertEqual(task["attempts"], ["opus:low", "opus:medium"])
        code, _, err = run("set", fx.path, "T1", "attempts=+opus:high")
        self.assertEqual(code, 0, err)
        self.assertIn("attempts opus:low>opus:medium>opus:high", fx.text())
        code, _, _ = run("set", fx.path, "T1", "attempts=+opus:turbo")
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
        code, task, err = run("set", self.fx.path, "T1", "status=blocked", "attempts=-",
                              "tab=", "term=", "started=")
        self.assertEqual(code, 0, err)
        self.assertEqual(task["attempts"], ["haiku"])
        self.assertIsNone(task["tab"])
        self.assertTrue(self.fx.text().endswith(
            "T1 · repo . · tier sonnet · gate pr · status blocked · attempts haiku\n"))

    def test_attempts_minus_on_last_entry_removes_segment(self):
        run("set", self.fx.path, "T1", "attempts=haiku")
        _, task, _ = run("set", self.fx.path, "T1", "attempts=-")
        self.assertEqual(task["attempts"], [])
        self.assertNotIn("attempts", self.fx.text())

    def test_pending_clears_owner(self):
        run("set", self.fx.path, "T1", "owner=t5")
        _, task, _ = run("set", self.fx.path, "T1", "status=pending")
        self.assertIsNone(task["owner"])
        self.assertNotIn("owner", self.fx.text())

    def test_pending_clears_tab_term_started(self):
        _, task, _ = run("set", self.fx.path, "T1", "status=pending")
        self.assertEqual((task["tab"], task["term"], task["started"]), (None, None, None))
        self.assertEqual(task["attempts"], ["haiku", "sonnet"])
        self.assertTrue(self.fx.text().endswith(
            "status pending · attempts haiku>sonnet\n"))

    def test_running_creates_handoffs_folder(self):
        fx = Fixture(self, line(1, "repo . · tier haiku · gate pr · status pending"))
        folder = os.path.join(fx.plans, "x-handoffs")
        self.assertFalse(os.path.isdir(folder))
        run("set", fx.path, "T1", "status=running")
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
            {"repo_abs": app, "tasks": ["T1", "T3"], "trusted": True},
            {"repo_abs": "/opt/web", "tasks": ["T2"], "trusted": False},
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


if __name__ == "__main__":
    unittest.main()
