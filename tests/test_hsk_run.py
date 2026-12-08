"""Tests for the hsk commands that drive agents, against a fake hc and herdr-app (tests/fake_hc.py).

Run from the repo root: python3 -m unittest discover -s tests -v
"""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_hsk import Env, write  # noqa: E402

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_hc.py")
HEADER = ('---\ntype: tasks\ntitle: T\nstatus: approved\ncreated: 2026-12-08\nspec: "[[p-spec]]"\n'
          'plan: "[[p-plan]]"\n---\n\n# Tasks\n\n')
BRIEF = ("# T{n}: Task {n}\n\nSize: S.\n\n## Scope\n- Branch: `p/T{first}`, from `main`\n\n## Sizing\n"
         "D0 S0 V0 R0 N0 C0 → haiku:low · advisor none · budget $0.10\noverride: test\n\n## Handoff\nx\n")
DONE = "# T{n} handoff\n**Status:** done\n**PR:** none\n**What changed:** x\n"


class Run(unittest.TestCase):
    def setUp(self):
        self.e = Env(self)
        for prog in ("hc", "herdr-app"):
            os.symlink(FAKE, os.path.join(self.e.bin, prog))
        os.chmod(FAKE, 0o755)
        self.fake = os.path.join(self.e.root, "fake.json")
        self.e.env.update(HC_TERMINAL_ID="t0", HSK_POLL="0.01", HSK_START_SECONDS="0.3", FAKE_HC_STATE=self.fake,
                          XDG_CONFIG_HOME=os.path.join(self.e.root, "xdg"))
        self.spec_dir = os.path.join(self.e.root, "work")
        self.plans = os.path.join(self.spec_dir, "plans")
        self.handoffs = os.path.join(self.plans, "p-handoffs")
        self.tasks = os.path.join(self.plans, "p-tasks.md")
        self.rules([])

    def rules(self, rules):
        with open(self.fake, "w") as f:
            json.dump({"terminals": {}, "rules": rules, "me": "t0"}, f)

    def add_rules(self, rules):
        s = self.state()
        s["rules"] += rules
        with open(self.fake, "w") as f:
            json.dump(s, f)

    def state(self):
        with open(self.fake) as f:
            return json.load(f)

    def tasksfile(self, lines, first=None):
        write(self.tasks, HEADER + "".join("- [ ] [[p-briefs/T%d]] · T%d · %s\n" % (i + 1, i + 1, l)
                                           for i, l in enumerate(lines)))
        for i in range(len(lines)):
            write(os.path.join(self.plans, "p-briefs", "T%d.md" % (i + 1)),
                  BRIEF.format(n=i + 1, first=(first or {}).get(i + 1, i + 1)))

    def handoff(self, n):
        return os.path.join(self.handoffs, "T%d.md" % n)

    def task(self, n):
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(FAKE), "..", "skills", "run", "scripts",
                                                         "tasks.py"), "get", self.tasks, "T%d" % n],
                           capture_output=True, text=True, env=self.e.env)
        return json.loads(p.stdout)

    def hsk(self, *a, **kw):
        code, out, err = self.e.hsk(*a, **kw)
        self.assertEqual(code, 0, err)
        return out

    def test_fresh_dispatch_wait_settle_pass(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "write": [[self.handoff(1), DONE.format(n=1)]], "status": "done",
                     "turn_add": 1}])
        out = self.hsk("dispatch", self.tasks, "T1")
        self.assertEqual((out["event"], out["attempt"], out["term"]), ("started", "haiku:low", "f1"))
        t = self.task(1)
        self.assertEqual((t["status"], t["term"], t["owner"], t["session"]), ("running", "f1", "t0", out["session"]))
        argv = self.state()["terminals"]["f1"]["argv"]
        self.assertIn("--session-id", argv)
        self.assertIn("ENABLE_CLAUDEAI_MCP_SERVERS=false", argv)
        self.assertIn("Task: T1.", argv[-1])
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertIn("statusLine", settings)
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["ended"]), ("pass", "f1"))
        self.assertEqual(self.task(1)["status"], "done")
        self.assertEqual(self.state()["removed"], ["f1"])
        reg = self.e.registry("p")
        self.assertEqual([r["role"] for r in reg if not r.get("update")], ["coordinator", "worker"])

    def test_handover_clears_and_sets_effort(self):
        self.tasksfile(["worker W1 · repo . · tier haiku · effort low · gate cmd:true · status pending",
                        "needs T1 · worker W1 · repo . · tier haiku · effort medium · gate cmd:true · status pending"],
                       first={2: 1})
        self.rules([{"on": "run", "name": "^t1-", "write": [[self.handoff(1), DONE.format(n=1)]], "status": "done",
                     "turn_add": 1},
                    {"on": "send", "match": "Next task", "write": [[self.handoff(2), DONE.format(n=2)]],
                     "status": "done", "turn_add": 1}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        self.assertIn("kept", self.hsk("settle", self.tasks, "T1"))
        out = self.hsk("dispatch", self.tasks, "T2")
        self.assertEqual((out["event"], out["handover"], out["attempt"]), ("started", True, "haiku:medium"))
        sent = self.state()["sent"]
        self.assertEqual([(s["text"][:12], s["raw"]) for s in sent],
                         [("/clear", True), ("/effort medi", True), ("Follow " + sent[2]["text"][7:12], False)])
        self.assertIn("Next task", sent[2]["text"])
        self.assertEqual(self.task(2)["session"], self.task(1)["session"])
        self.assertEqual(self.hsk("wait", self.tasks, "T2")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T2")["ended"], "f1")

    def test_ladder_retry_triage_and_tier_up(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:false · status pending"])
        triage = os.path.join(self.handoffs, "T1-triage.md")
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": [[self.handoff(1), DONE.format(n=1)]],
                     "status": "done", "turn_add": 1},
                    {"on": "send", "match": "gate: fail", "write": [[self.handoff(1), DONE.format(n=1)]],
                     "status": "done", "turn_add": 1},
                    {"on": "run", "name": "^triage-", "write": [[triage, "class: capability\nwrong approach\n"]],
                     "status": "done", "turn_add": 1},
                    {"on": "run", "name": "^t1-", "status": "working"}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["attempt"]), ("retry", "haiku:medium"))
        sent = self.state()["sent"]
        self.assertEqual((sent[0]["text"], sent[0]["raw"]), ("/effort medium", True))
        self.assertIn("T1-gate.tail.log", sent[1]["text"])
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["class"], out["attempt"]), ("escalated", "capability", "sonnet:medium"))
        t = self.task(1)
        self.assertEqual((t["attempts"], t["triage"]), (["haiku:low", "haiku:medium", "sonnet:medium"], None))
        terms = self.state()["terminals"]
        new = terms[out["term"]]["argv"]
        self.assertEqual(json.loads(new[new.index("--settings") + 1])["advisorModel"], "opus")
        self.assertIn("Retry after triage (capability)", new[-1])
        self.assertIn("--disable-slash-commands", [a for r in self.state()["log"] if r["argv"][:1] == ["run"]
                                                   and "triage-t1" in r["argv"] for a in r["argv"]])
        tri = [r["argv"] for r in self.state()["log"] if r["argv"][:1] == ["run"] and "triage-t1" in r["argv"]][0]
        self.assertIn("--no-notify", tri)
        with open(os.path.join(self.e.state, "herdr-spec-kit", "ledger.jsonl")) as f:
            results = [json.loads(x)["result"] for x in f.read().splitlines()]
        self.assertEqual(results, ["fail", "fail"])

    def test_triage_brief_blocks(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        triage = os.path.join(self.handoffs, "T1-triage.md")
        self.rules([{"on": "run", "name": "^t1-", "status": "working"},
                    {"on": "run", "name": "^triage-", "write": [[triage, "class: brief\nthe brief is wrong\n"]],
                     "status": "done", "turn_add": 1}])
        self.hsk("dispatch", self.tasks, "T1")
        out = self.hsk("triage", self.tasks, "T1", "--result", "timeout")
        self.assertEqual((out["event"], out["class"], out["why"]), ("blocked", "brief", "the brief is wrong"))
        self.assertEqual((self.task(1)["status"], self.task(1)["triage"]), ("blocked", "brief"))

    def test_wait_silent_nudge_then_failed(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1},
                    {"on": "send", "status": "done", "turn_add": 1}])
        self.hsk("dispatch", self.tasks, "T1")
        out = self.hsk("wait", self.tasks, "T1")
        self.assertEqual((out["event"], out["result"]), ("failed", "fail"))
        self.assertIn("hsk.py triage", out["next"])
        sent = self.state()["sent"]
        self.assertEqual(len(sent), 1)
        self.assertIn("finish", sent[0]["text"])

    def test_wait_dialogs(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working", "turn_add": 1}])
        self.hsk("dispatch", self.tasks, "T1")
        s = self.state()
        s["terminals"]["f1"].update(status="blocked", kind="permission", msg="Bash(rm x)")
        with open(self.fake, "w") as f:
            json.dump(s, f)
        out = self.hsk("wait", self.tasks, "T1")
        self.assertEqual((out["event"], out["kind"]), ("dialog", "permission"))
        self.assertIn("screen of f1", out["screen"])
        self.assertEqual(self.task(1)["status"], "running")
        s = self.state()
        s["terminals"]["f1"].update(kind="question")
        with open(self.fake, "w") as f:
            json.dump(s, f)
        self.hsk("wait", self.tasks, "T1")
        self.assertEqual(self.task(1)["status"], "blocked")

    def test_wait_raises_over_budget_once(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working", "turn_add": 1}])
        out = self.hsk("dispatch", self.tasks, "T1")
        write(os.path.join(self.e.state, "herdr-spec-kit", "sessions", out["session"] + ".json"),
              json.dumps({"cost": 0.35, "context_pct": 20}))
        out = self.hsk("wait", self.tasks, "T1")
        self.assertEqual((out["event"], out["ratio"], out["say"]), ("over_budget", 3.5, "T1 at 3.5× budget ($0.35 of $0.10)"))

    def test_blocked_then_answer(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        blocked = "# T1 handoff\n**Status:** blocked\nwhich db?\n"
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1,
                     "write": [[self.handoff(1), blocked]]},
                    {"on": "send", "match": "^postgres$", "status": "working", "turn_add": 0}])
        self.hsk("dispatch", self.tasks, "T1")
        out = self.hsk("wait", self.tasks, "T1")
        self.assertEqual((out["event"], self.task(1)["status"]), ("blocked", "blocked"))
        self.assertIn("which db?", out["why"])
        out = self.hsk("answer", self.tasks, "T1", stdin="postgres\n")
        self.assertEqual(self.task(1)["status"], "running")
        self.assertEqual(self.state()["sent"][-1]["text"], "postgres")
        import time
        time.sleep(1.1)
        self.add_rules([])
        s = self.state()
        s["terminals"]["f1"].update(status="done", turn=2)
        with open(self.fake, "w") as f:
            json.dump(s, f)
        os.utime(self.handoff(1), (time.time() - 5, time.time() - 5))
        self.add_rules([{"on": "send", "match": "No report", "status": "done", "turn_add": 1}])
        out = self.hsk("wait", self.tasks, "T1")
        self.assertEqual(out["event"], "failed")  # the old blocked handoff is not a new report

    def test_trust_dialog_at_start(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "blocked", "kind": "permission",
                     "msg": "Quick safety check: trust this folder"}])
        out = self.hsk("dispatch", self.tasks, "T1")
        self.assertEqual(out["event"], "trust")
        t = self.task(1)
        self.assertEqual((t["status"], t["attempts"], t["term"]), ("blocked", [], None))
        self.assertEqual(self.state()["removed"], ["f1"])

    def test_pr_gate(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · status pending"])
        write(os.path.join(self.e.root, "xdg", "herdr-spec-kit", "gates", "pr.md"), "Drive {pr} to green.\n")
        gate = os.path.join(self.handoffs, "T1-gate.md")
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1,
                     "write": [[self.handoff(1), DONE.format(n=1).replace("none", "https://x/pull/1")]]},
                    {"on": "send", "match": "Drive https://x/pull/1 to green", "status": "done", "turn_add": 1,
                     "write": [[gate, "gate: pass all green\n"]]}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["pr"]), ("gate_sent", "https://x/pull/1"))
        self.assertEqual(self.task(1)["pr"], "https://x/pull/1")
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "gate_pass")
        self.assertEqual(self.hsk("settle", self.tasks, "T1", "--gate-result", "pass")["event"], "pass")

    def test_pr_gate_without_rule_waits(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1,
                     "write": [[self.handoff(1), DONE.format(n=1).replace("none", "https://x/pull/1")]]}])
        self.hsk("dispatch", self.tasks, "T1")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual(out["event"], "waiting")
        self.assertEqual(self.task(1)["status"], "waiting")

    def test_finish(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status running"])
        code, _, err = self.e.hsk("finish", self.tasks, "T1", "--status", "done", stdin="\n".join(["l"] * 16))
        self.assertEqual(code, 1)
        self.assertIn("at most 15", err)
        out = self.hsk("finish", self.tasks, "T1", "--status", "blocked", stdin="# T1 handoff\nwhy: no access\n")
        self.assertIn("timer", out["next"])
        with open(self.handoff(1)) as f:
            self.assertEqual(f.read(), "# T1 handoff\n**Status:** blocked\nwhy: no access\n")
        code, _, err = self.e.hsk("finish", self.tasks, "T1", "--status", "done", stdin=DONE.format(n=1).replace("done", "blocked"))
        self.assertEqual(code, 1)
        self.hsk("finish", self.tasks, "T1", "--gate", "fail", stdin="CI red")
        with open(os.path.join(self.handoffs, "T1-gate.md")) as f:
            self.assertEqual(f.read(), "gate: fail CI red\n")

    def test_finish_refuses_a_dirty_tree(self):
        repo = os.path.join(self.e.root, "repo")
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q", repo], check=True)
        write(os.path.join(repo, "a.txt"), "x")
        self.tasksfile(["repo %s · tier haiku · effort low · gate cmd:true · status running" % repo])
        code, _, err = self.e.hsk("finish", self.tasks, "T1", "--status", "done", stdin=DONE.format(n=1))
        self.assertEqual(code, 1)
        self.assertIn("a.txt", err)


class PhaseAgents(unittest.TestCase):
    setUp = Run.setUp
    rules = Run.rules
    state = Run.state
    hsk = Run.hsk

    def drafts(self, *p):
        return os.path.join(self.spec_dir, "specs", ".drafts", *p)

    def test_spec_agent_relay_and_approve(self):
        self.e.config("[layout]\nagent_tabs = false\n")
        brief = self.drafts("home-brief.md")
        write(brief, "Short name: home\n")
        ask = json.dumps({"event": "ask", "path": self.drafts("home-ask.md")})
        done = json.dumps({"event": "done", "path": self.drafts("home-result.md")})
        self.rules([{"on": "run", "name": "^spec-home", "status": "done", "turn_add": 1,
                     "write": [[self.drafts("home-ask.md"), "Q: who is it for?\nGUESS: you"],
                               [self.drafts("home-event.json"), ask]]},
                    {"on": "send", "match": "^me, it's \\$5", "status": "done", "turn_add": 1,
                     "write": [[self.drafts("home-result.md"), "Spec: specs/HS-1-home-spec.md"],
                               [self.drafts("home-event.json"), done]]}])
        out = self.hsk("agent", "start", "--role", "spec", "--run", "home", "--brief", brief)
        self.assertEqual((out["event"], out["term"], out["tab"], out["model"]), ("started", "f1", "none", "opus"))
        term = self.state()["terminals"]["f1"]
        self.assertIn("CLAUDE_CODE_PROMPT_CACHE_TTL=1h", term["argv"])
        self.assertIn("HSK_DRAFTS=" + self.drafts(), term["argv"])
        self.assertTrue(term["argv"][-1].endswith("Coordinator: t0."))
        dispatch = out["dispatch"]
        out = self.hsk("agent", "wait", dispatch)
        self.assertEqual((out["event"], out["text"]), ("ask", "Q: who is it for?\nGUESS: you"))
        self.assertEqual(self.hsk("agent", "wait", dispatch)["event"], "ask")  # after a /clear: same event
        out = self.hsk("agent", "reply", dispatch, "--wait", stdin="me, it's $5 `now`\n")
        self.assertEqual((out["event"], out["text"]), ("done", "Spec: specs/HS-1-home-spec.md"))
        self.assertEqual(self.state()["sent"][0]["text"], "me, it's $5 `now`")
        spec = os.path.join(self.spec_dir, "specs", "HS-1-home-spec.md")
        write(spec, "---\ntype: spec\nstatus: draft\n---\n# x\n")
        out = self.hsk("approve", "spec", spec, "--dispatch", dispatch)
        self.assertEqual((out["run"], out["ended"]), ("HS-1-home", "f1"))
        with open(spec) as f:
            self.assertIn("status: approved", f.read())
        self.assertFalse(os.path.exists(self.drafts()))
        self.assertTrue(os.path.exists(os.path.join(self.e.state, "herdr-spec-kit", "runs", "HS-1-home", "cost.json")))
        _, cost, _ = self.e.hsk("cost", "HS-1-home")
        self.assertIn("spec", [r["role"] for r in cost["roles"]])

    def test_tabs_start_in_herdr_app(self):
        brief = os.path.join(self.spec_dir, "plans", ".drafts", "p-brief.md")
        write(brief, "x")
        self.rules([{"on": "run", "name": "^plan-p", "status": "working"}])
        out = self.hsk("agent", "start", "--role", "planner", "--run", "p", "--brief", brief)
        self.assertEqual((out["tab"], out["model"], out["effort"]), ("tb-f1", "sonnet", "high"))
        log = [r for r in self.state()["log"] if r["prog"] == "herdr-app"]
        self.assertEqual(log[0]["argv"][:4], ["do", "tab.new", "--space", "s1"])
        self.hsk("agent", "end", out["dispatch"])
        self.assertIn(["do", "tab.close", "--id", "tb-f1", "--confirmed", "true"], [r["argv"] for r in self.state()["log"]])

    def test_ask_and_done_inside_an_agent(self):
        env = {"HSK_ROLE": "spec", "HSK_RUN": "home", "HSK_DRAFTS": self.drafts()}
        out = self.hsk("ask", stdin="Q?", env=env)
        self.assertIn("End your turn", out["next"])
        with open(self.drafts("home-event.json")) as f:
            self.assertEqual(json.load(f)["event"], "ask")
        self.hsk("done", "--blocked", stdin="no repo access", env=env)
        with open(self.drafts("home-event.json")) as f:
            self.assertEqual(json.load(f)["event"], "blocked")
        self.assertEqual(self.e.hsk("ask", stdin="")[0], 1)

    def test_review_round_and_finish(self):
        self.e.config("[layout]\nagent_tabs = false\n")
        env = {"HSK_ROLE": "spec", "HSK_RUN": "home", "HSK_DRAFTS": self.drafts()}
        spec = os.path.join(self.spec_dir, "specs", "HS-1-home-spec.md")
        write(spec, "---\nstatus: draft\n---\n# x\n")
        review = self.drafts("home-review-1.md")
        self.rules([{"on": "run", "name": "^review-1-home", "status": "done", "turn_add": 1,
                     "write": [[review, "review: x\nBlockers\n  1. 1 AC: vague\nVerdict: fix blockers first\n"]]}])
        out = self.hsk("review", "round", "1", "--target", "spec", spec, env=env)
        self.assertEqual((out["event"], out["label"]), ("review", "claude"))
        self.assertIn("1 AC: vague", out["text"])
        run = [r["argv"] for r in self.state()["log"] if r["argv"][:1] == ["run"]][0]
        self.assertIn("--no-notify", run)
        self.assertIn("--disable-slash-commands", run)
        self.assertIn("skills/review/spec.md", run[-1])
        self.assertEqual(self.state()["removed"], ["f1"])
        code, _, err = self.e.hsk("review", "round", "2", "--target", "spec", spec, env=env)
        self.assertEqual(code, 1)
        self.assertIn("still in", err)
        out = self.hsk("review", "finish", "1", stdin="B1 accept: fair\n", env=env)
        self.assertEqual(out["blockers"], {"accept": 1, "reject": 0})
        self.assertEqual(os.listdir(self.drafts()), [])
        reg = self.e.registry("home")
        self.assertEqual([(r["role"], r.get("round")) for r in reg if not r.get("update")], [("spec-review", 1)])

    def test_bundle(self):
        spec = os.path.join(self.spec_dir, "specs", "p-spec.md")
        base = os.path.join(self.spec_dir, "specs", "base-spec.md")
        write(spec, "---\nstatus: approved\ntags: []\n---\nBuilds on [[base-spec]].\n")
        write(base, "the base\n")
        code, text, _ = self.e.hsk("bundle", "--spec", spec)
        self.assertEqual(code, 0)
        self.assertIn("===== builds on: %s =====\nthe base" % base, text)
        self.assertIn("===== profile Review checks =====", text)
        Run.tasksfile(self, ["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        write(os.path.join(self.plans, "p-plan.md"), "# plan\n## Coverage\n| a | T1 |\n")
        code, text, _ = self.e.hsk("bundle", "--plan", os.path.join(self.plans, "p-plan.md"))
        self.assertIn("===== brief: ", text)
        self.assertIn("===== tasks.py lint --plan =====", text)

    def test_baseline_runs_on_a_clone(self):
        repo = os.path.join(self.e.root, "repo")
        os.makedirs(repo)
        for c in (["init", "-q"], ["-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", "-C", repo] + c, check=True)
        os.makedirs(self.spec_dir)
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(FAKE), "..", "skills", "run", "scripts", "hsk.py"),
                            "baseline", "--repo", repo, "--", "echo hi && pwd && exit 3"],
                           capture_output=True, text=True, env=self.e.env, cwd=self.spec_dir)
        out = json.loads(p.stdout)
        self.assertEqual(out["exit"], 3)
        self.assertEqual(out["tail"][0], "hi")
        self.assertNotEqual(out["tail"][1], repo)
        self.assertTrue(out["log"].startswith(os.path.join(self.spec_dir, "logs")))

    def test_size_errors(self):
        self.assertEqual(self.e.hsk("size", "D1", "S0", "V1", "R0", "N0", "X1")[0], 1)
        self.assertEqual(self.e.hsk("size", "D1", "D0", "V1", "R0", "N0", "C1")[0], 1)


if __name__ == "__main__":
    unittest.main()
