"""Tests for the hsk commands that drive agents, against a fake hc and herdr-app (tests/fake_hc.py).

Run from the repo root: python3 -m unittest discover -s tests -v
"""

import datetime
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_hsk import HSK, Env, entry, write  # noqa: E402

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_hc.py")
SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills", "run", "scripts")
sys.path.insert(1, SCRIPTS)
import hcio  # noqa: E402
import hsk  # noqa: E402


def wait_for(test, check, seconds=15):
    end = time.time() + seconds
    while not check():
        test.assertLess(time.time(), end, "timed out")
        time.sleep(0.05)


def run(argv, env):
    p = subprocess.run(argv, capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stderr
    return p.stdout
HEADER = ('---\ntype: tasks\ntitle: T\nstatus: approved\ncreated: 2026-12-08\nspec: "[[p-spec]]"\n'
          'plan: "[[p-plan]]"\n---\n\n# Tasks\n\n')
BRIEF = ("# T{n}: Task {n}\n\nSize: S.\n\n## Scope\n- Branch: `p/T{first}`, from `main`\n\n## Sizing\n"
         "D0 S0 V0 R0 N0 C0 → haiku:low · advisor none\noverride: test\n\n## Handoff\nx\n")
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

    def report(self, n, text=None, status="done"):
        """What a successful `hsk finish` leaves: the handoff and the report marker."""
        return [[self.handoff(n), text or DONE.format(n=n)],
                [os.path.join(self.handoffs, ".T%d.report" % n), {"status": status}]]

    @staticmethod
    def submitted(path, text):
        """What `hsk submit --out path` leaves: the file and its marker."""
        return [[path, text], [os.path.join(os.path.dirname(path), ".%s.ok" % os.path.basename(path)), {}]]

    def sent(self):
        return [x["text"] for x in self.state().get("sent", [])]

    def runs(self, name):
        return [r["argv"] for r in self.state()["log"] if r["argv"][:1] == ["run"] and name in r["argv"]]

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
        self.rules([{"on": "run", "name": "^t1-", "write": self.report(1), "status": "done",
                     "turn_add": 1}])
        out = self.hsk("dispatch", self.tasks, "T1")
        self.assertEqual((out["event"], out["attempt"], out["term"]), ("started", "haiku:low", "f1"))
        t = self.task(1)
        self.assertEqual((t["status"], t["term"], t["owner"], t["session"]), ("running", "f1", "t0", out["session"]))
        argv = self.state()["terminals"]["f1"]["argv"]
        self.assertIn("--session-id", argv)
        self.assertIn("ENABLE_CLAUDEAI_MCP_SERVERS=false", argv)
        self.assertIn("Task: T1.", argv[-1])
        for field in ("Spec: ", "Plan: ", "Tasks: %s." % self.tasks):
            self.assertIn(field, argv[-1])
        self.assertIn("read the spec, plan or tasks only if it leaves the intent open", argv[-1])
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertIn("statusLine", settings)
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["ended"]), ("pass", "f1"))
        self.assertEqual(self.task(1)["status"], "done")
        self.assertEqual(self.state()["removed"], ["f1"])
        reg = self.e.registry("p")
        self.assertEqual([r["role"] for r in reg if not r.get("update")], ["coordinator", "worker"])

    def group(self, e1, e2):
        self.tasksfile(["worker W1 · repo . · tier haiku · effort %s · gate cmd:true · status pending" % e1,
                        "needs T1 · worker W1 · repo . · tier haiku · effort %s · gate cmd:true · status pending" % e2],
                       first={2: 1})

    def test_handover_at_the_same_effort_keeps_context_and_sends_next_task(self):
        self.group("low", "low")
        # The Next task message starts a turn a moment later, and ends it later still (#12: the wait's
        # baseline is the turn read before the send, not a guess after it).
        self.rules([{"on": "run", "name": "^t1-", "write": self.report(1), "status": "done", "turn_add": 1},
                    {"on": "send", "match": "Next task", "delay": 0.05, "status": "working",
                     "then": [{"delay": 0.3, "status": "done", "turn_add": 1, "write": self.report(2)}]}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        self.assertIn("kept", self.hsk("settle", self.tasks, "T1"))
        out = self.hsk("dispatch", self.tasks, "T2")
        self.assertEqual((out["event"], out["handover"], out["attempt"]), ("started", True, "haiku:low"))
        self.assertFalse(out["cleared"])
        sent = self.state()["sent"]
        self.assertEqual([(x["text"][:6], x["raw"]) for x in sent], [("Follow", False)])
        self.assertIn("Next task", sent[0]["text"])
        with open(os.path.join(self.handoffs, ".T2.wait.json")) as f:
            self.assertEqual(json.load(f)["turn"], 1)
        self.assertEqual(self.task(2)["session"], self.task(1)["session"])
        w = self.hsk("wait", self.tasks, "T2")
        self.assertEqual(w["event"], "done", (w, self.state()))
        self.assertNotIn("No report", " ".join(self.sent()))
        self.assertEqual(self.hsk("settle", self.tasks, "T2")["ended"], "f1")

    def test_handover_at_another_effort_starts_fresh_and_never_sends_effort(self):
        self.group("low", "medium")
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1},
                    {"on": "run", "name": "^t2-", "status": "working"}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        self.hsk("settle", self.tasks, "T1")
        out = self.hsk("dispatch", self.tasks, "T2")
        self.assertEqual((out["event"], out["term"], out["attempt"]), ("started", "f2", "haiku:medium"))
        self.assertNotIn("handover", out)
        argv = self.state()["terminals"]["f2"]["argv"]
        self.assertEqual(argv[argv.index("--effort") + 1], "medium")
        self.assertEqual(self.state()["removed"], ["f1"])
        self.assertFalse([x for x in self.sent() if x.startswith("/effort")])

    def hand_over(self, e1="low", e2="low", record=None, flag=None, transcript=False, extra=()):
        """T1 done on a live agent, with T2's flag, T1's status-line record and transcript as given;
        then dispatch T2. Returns (T1's session, T2's event)."""
        self.group(e1, e2)
        if flag:
            with open(self.tasks) as f:
                text = f.read()
            write(self.tasks, text.replace("needs T1 · ", "needs T1 · %s · " % flag))
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1},
                    {"on": "send", "match": "Next task", "status": "working", "turn_add": 1}]
                   + list(extra) + [{"on": "run", "name": "^t2-", "status": "working"}])
        session = self.hsk("dispatch", self.tasks, "T1")["session"]
        if transcript:
            self.e.transcript(session, ['{"type": "user"}'] if transcript is True else transcript)
        if record:
            write(os.path.join(self.e.state, "herdr-spec-kit", "sessions", session + ".json"), json.dumps(record))
        self.hsk("wait", self.tasks, "T1")
        self.hsk("settle", self.tasks, "T1")
        return session, self.hsk("dispatch", self.tasks, "T2")

    @staticmethod
    def asked(minutes):
        """A transcript whose one request was sent that many minutes ago."""
        at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)
        return [entry("r1", at.isoformat())]

    SMALL = {"model": "Sonnet 5.5", "context_pct": 10, "context_tokens": 20000}

    def test_handover_cold_cache_clears(self):
        for record in (self.SMALL, None):
            with self.subTest(record=record):
                self.setUp()
                _, out = self.hand_over(record=record, transcript=self.asked(6))
                self.assertEqual((out["cleared"], out.get("clear_why")), (True, "cache cold: idle 6m > 5m"))
                self.assertEqual(self.raw_sends(), ["/clear"])

    def test_handover_cold_cache_keeps_with_carry(self):
        _, out = self.hand_over(flag="carry", record=self.SMALL, transcript=self.asked(6))
        self.assertFalse(out["cleared"])
        self.assertEqual(self.raw_sends(), [])

    def test_handover_warm_cache_keeps_context(self):
        for transcript in (self.asked(4), True):
            with self.subTest(transcript=transcript):
                self.setUp()
                _, out = self.hand_over(record=self.SMALL, transcript=transcript)
                self.assertFalse(out["cleared"])
                self.assertEqual(self.raw_sends(), [])

    def test_handover_cold_cache_follows_the_configured_ttl(self):
        for minutes, cleared in ((6, False), (61, True)):
            with self.subTest(minutes=minutes):
                self.setUp()
                self.e.config('[cache]\nworker = "1h"\n')
                _, out = self.hand_over(record=self.SMALL, transcript=self.asked(minutes))
                self.assertEqual(out["cleared"], cleared, out)

    def raw_sends(self):
        return [x["text"] for x in self.state().get("sent", []) if x["raw"]]

    def test_handover_clears_above_the_context_threshold(self):
        _, out = self.hand_over(record={"model": "Sonnet 5.5", "context_pct": 40, "context_tokens": 40000})
        self.assertEqual((out["cleared"], out["clear_why"]), (True, "context 40% >= 40%"))
        self.assertEqual(self.raw_sends(), ["/clear"])

    def test_handover_clears_haiku_on_tokens(self):
        _, out = self.hand_over(record={"model": "Haiku 5.5", "context_pct": 33, "context_tokens": 65000})
        self.assertEqual((out["cleared"], out["clear_why"]), (True, "context 65k >= 65k"))
        self.assertEqual(self.raw_sends(), ["/clear"])

    def test_handover_below_the_threshold_keeps_context(self):
        _, out = self.hand_over(record={"model": "Haiku 5.5", "context_pct": 39, "context_tokens": 64000})
        self.assertFalse(out["cleared"])
        self.assertEqual(self.raw_sends(), [])

    def test_handover_respects_configured_carry_thresholds_and_validates(self):
        # Lower carry_max_pct (for example 35% below a 40% autoCompactWindow) clears at 36% instead of 40%.
        self.e.config("[workers]\ncarry_max_pct = 35\n")
        _, out = self.hand_over(record={"model": "Sonnet 5.5", "context_pct": 36, "context_tokens": 20000})
        self.assertEqual((out["cleared"], out["clear_why"]), (True, "context 36% >= 35%"))
        self.assertEqual(self.raw_sends(), ["/clear"])
        # A value of 55 keeps 54% warm, above the default of 40.
        sys.path.insert(0, SCRIPTS)
        import kitconfig
        self.assertEqual(kitconfig.DEFAULTS["workers"]["carry_max_pct"], 40)
        self.e.config("[workers]\ncarry_max_pct = 55\n")
        _, out = self.hand_over(record={"model": "Sonnet 5.5", "context_pct": 54, "context_tokens": 20000})
        self.assertFalse(out["cleared"])
        # Raising carry_max_pct keeps 60% warm.
        self.e.config("[workers]\ncarry_max_pct = 75\n")
        _, out = self.hand_over(record={"model": "Sonnet 5.5", "context_pct": 60, "context_tokens": 20000})
        self.assertFalse(out["cleared"])
        # Custom Haiku carry_max_tokens overrides the 65k default.
        self.e.config("[workers]\ncarry_max_tokens = 40000\n")
        _, out = self.hand_over(record={"model": "Haiku 5.5", "context_pct": 20, "context_tokens": 41000})
        self.assertEqual((out["cleared"], out["clear_why"]), (True, "context 41k >= 40k"))
        # Invalid values fail closed with exit code 2 naming the key.
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        for bad, key in (("carry_max_pct = 0", "[workers] carry_max_pct"),
                         ("carry_max_pct = 101", "[workers] carry_max_pct"),
                         ("carry_max_pct = true", "[workers] carry_max_pct"),
                         ('carry_max_pct = "55"', "[workers] carry_max_pct"),
                         ("carry_max_tokens = 0", "[workers] carry_max_tokens"),
                         ("carry_max_tokens = -10", "[workers] carry_max_tokens"),
                         ("carry_max_tokens = false", "[workers] carry_max_tokens")):
            self.e.config("[workers]\n%s\n" % bad)
            code, _, err = self.e.hsk("dispatch", self.tasks, "T1")
            self.assertEqual(code, 2, bad)
            self.assertIn(key, err, bad)

    def test_handover_clear_flag(self):
        _, out = self.hand_over(flag="clear")
        self.assertEqual((out["cleared"], out["clear_why"]), (True, "clear flag"))
        self.assertEqual(self.raw_sends(), ["/clear"])

    def test_handover_carry_flag_beats_the_threshold(self):
        _, out = self.hand_over(flag="carry", record={"model": "Sonnet 5.5", "context_pct": 90})
        self.assertFalse(out["cleared"])
        self.assertEqual(self.raw_sends(), [])

    def test_handover_at_another_effort_resumes_the_session(self):
        session, out = self.hand_over(e2="medium", transcript=True)
        self.assertEqual((out["event"], out["term"], out["attempt"]), ("started", "f2", "haiku:medium"))
        self.assertEqual((out["handover"], out["cleared"], out["resumed"]), (True, False, session))
        argv = self.state()["terminals"]["f2"]["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], session)
        self.assertEqual(argv[argv.index("--effort") + 1], "medium")
        self.assertNotIn("--session-id", argv)
        self.assertIn("Next task", argv[-1])
        self.assertEqual(self.state()["removed"], ["f1"])
        t = self.task(2)
        self.assertEqual((t["status"], t["term"], t["session"]), ("running", "f2", session))

    def test_handover_at_another_effort_with_clear_starts_fresh(self):
        _, out = self.hand_over(e2="medium", transcript=True, flag="clear")
        self.assertEqual((out["term"], "resumed" in out), ("f2", False))
        self.assertNotIn("--resume", self.state()["terminals"]["f2"]["argv"])

    def test_handover_resume_that_does_not_start_falls_back_to_a_fresh_agent(self):
        _, out = self.hand_over(e2="medium", transcript=True,
                                extra=[{"on": "run", "name": "^t2-", "match": "--resume"}])  # never starts
        self.assertEqual((out["event"], out["term"], "resumed" in out), ("started", "f3", False))
        self.assertNotIn("--resume", self.state()["terminals"]["f3"]["argv"])
        self.assertEqual(self.state()["removed"], ["f1", "f2"])

    def test_handover_resume_keeps_the_live_agents_escalated_tier(self):
        self.group("low", "medium")
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1},
                    {"on": "run", "name": "^t2-", "status": "working"}])
        session = self.hsk("dispatch", self.tasks, "T1")["session"]
        self.e.transcript(session, ['{"type": "user"}'])
        self.hsk("wait", self.tasks, "T1")
        self.hsk("settle", self.tasks, "T1")
        with open(self.tasks) as f:  # as if T1 had been escalated before it passed
            text = f.read()
        self.assertIn("attempts haiku:low", text)
        write(self.tasks, text.replace("attempts haiku:low", "attempts haiku:low>sonnet:low"))
        out = self.hsk("dispatch", self.tasks, "T2")
        self.assertEqual((out["attempt"], out["resumed"]), ("sonnet:medium", session))
        argv = self.state()["terminals"]["f2"]["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")

    def test_handover_that_does_not_take_starts_fresh(self):
        self.group("low", "low")
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1},
                    {"on": "run", "name": "^t2-", "status": "working"}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        self.hsk("settle", self.tasks, "T1")
        out = self.hsk("dispatch", self.tasks, "T2")  # the Next task message never starts a turn
        self.assertEqual((out["event"], out["term"]), ("started", "f2"))
        self.assertEqual(self.state()["removed"], ["f1"])

    def test_handover_dialog(self):
        self.group("low", "low")
        self.rules([{"on": "run", "name": "^t1-", "write": self.report(1), "status": "done", "turn_add": 1},
                    {"on": "send", "match": "Next task", "status": "blocked", "kind": "permission", "msg": "Bash(x)"}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        self.hsk("settle", self.tasks, "T1")
        out = self.hsk("dispatch", self.tasks, "T2")
        self.assertEqual((out["event"], out["kind"], out["handover"]), ("dialog", "permission", True))
        self.assertEqual(self.task(2)["status"], "running")

    def test_ladder_resume_at_higher_effort_triage_and_tier_up(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:false · status pending"])
        triage = os.path.join(self.handoffs, "T1-triage.md")
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1},
                    # The resumed agent: startup idle, then its turn ends with a report a moment later.
                    {"on": "run", "name": "^t1-", "once": True, "delay": 0.1, "status": "done", "turn_add": 1,
                     "write": self.report(1)},
                    {"on": "run", "name": "^triage-", "write": self.submitted(triage, "class: capability\nwrong\n"),
                     "status": "done", "turn_add": 1},
                    {"on": "run", "name": "^t1-", "status": "working"}])
        out = self.hsk("dispatch", self.tasks, "T1")
        session = out["session"]
        self.e.transcript(session, ['{"type": "user"}'])
        self.hsk("wait", self.tasks, "T1")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["attempt"], out["term"], out["resumed"]),
                         ("retry", "haiku:medium", "f2", session))
        argv = self.state()["terminals"]["f2"]["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], session)
        # The same tool list and cache lifetime as the start, or the cached prefix is lost.
        first = [a for a in self.runs("t1-p") if "--resume" not in a][0]
        self.assertEqual(argv[argv.index("--tools") + 1], first[first.index("--tools") + 1])
        self.assertEqual(argv[argv.index("--tools") + 1], "Bash,Read,Edit,Write,Glob,Grep,ToolSearch")
        self.assertIn("CLAUDE_CODE_PROMPT_CACHE_TTL=5m", first)
        self.assertIn("CLAUDE_CODE_PROMPT_CACHE_TTL=5m", argv)
        self.assertEqual(argv[argv.index("--effort") + 1], "medium")
        self.assertNotIn("--session-id", argv)
        self.assertIn("T1-gate.tail.log", argv[-1])
        self.assertIn("f1", self.state()["removed"])
        with open(os.path.join(self.handoffs, ".T1.wait.json")) as f:
            self.assertEqual(json.load(f)["turn"], 0)  # a new terminal counts from 0
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["class"], out["attempt"]), ("escalated", "capability", "sonnet:medium"))
        with open(os.path.join(self.e.state, "herdr-spec-kit", "runs", "p", "events.jsonl")) as f:
            logged = [json.loads(ln) for ln in f]
        self.assertIs([e for e in logged if e.get("event") == "dispatching"][-1].get("escalate"), True)
        t = self.task(1)
        self.assertEqual((t["attempts"], t["triage"]), (["haiku:low", "haiku:medium", "sonnet:medium"], None))
        self.assertNotEqual(t["session"], session)
        new = self.state()["terminals"][out["term"]]["argv"]
        self.assertEqual(json.loads(new[new.index("--settings") + 1])["advisorModel"], "opus")
        self.assertIn("Retry after triage (capability)", new[-1])
        tri = self.runs("triage-t1-p")[0]
        self.assertIn("--no-notify", tri)
        self.assertIn("--disable-slash-commands", tri)
        self.assertEqual(tri[tri.index("--model") + 1], "haiku")
        self.assertEqual(tri[tri.index("--effort") + 1], "medium")
        self.assertFalse([x for x in self.sent() if x.startswith("/effort")])
        with open(os.path.join(self.e.state, "herdr-spec-kit", "ledger.jsonl")) as f:
            results = [json.loads(x)["result"] for x in f.read().splitlines()]
        self.assertEqual(results, ["fail", "fail"])

    def test_resume_that_does_not_start_falls_back_to_a_fresh_agent(self):
        # F: `claude --resume` fails (no conversation found, say): once, a fresh agent at the old effort.
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:false · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1},
                    {"on": "run", "name": "^t1-", "match": "--resume"},  # never starts a turn
                    {"on": "run", "name": "^t1-", "status": "working"}])
        session = self.hsk("dispatch", self.tasks, "T1")["session"]
        self.e.transcript(session, ['{"type": "user"}'])
        self.hsk("wait", self.tasks, "T1")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["attempt"], out["term"]), ("retry", "haiku:low", "f3"))
        self.assertIn("resume did not start", out["note"])
        argv = self.state()["terminals"]["f3"]["argv"]
        self.assertNotIn("--resume", argv)
        self.assertEqual(argv[argv.index("--effort") + 1], "low")
        self.assertIn("T1-gate.tail.log", argv[-1])
        t = self.task(1)
        self.assertEqual((t["status"], t["attempts"], t["term"]), ("running", ["haiku:low", "haiku:low"], "f3"))
        self.assertNotEqual(t["session"], session)
        self.assertEqual(self.state()["removed"], ["f1", "f2"])

    def code_mode(self, setting="true", accepted=True):
        self.e.config("[workers]\ncode_mode = %s\n" % setting)
        if accepted:
            write(os.path.join(self.e.claude, ".claude.json"), '{"codeModeCaveatsAcceptedV1": true}')

    ON = "\u26a0 Code Mode (experimental) is on \u00b7 this session can be resumed only with Code Mode on\n"
    OFF = ("\u26a0 Code Mode (experimental) isn't available: this launch's tool options leave it out. Starting "
           "with the ordinary tools.\n")

    def test_code_mode_worker(self):
        self.code_mode()
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working", "screen": self.ON}])
        out = self.hsk("dispatch", self.tasks, "T1")
        self.assertEqual((out["event"], out["code_mode"]), ("started", "on"))
        self.assertNotIn("say", out)
        argv = self.state()["terminals"]["f1"]["argv"]
        self.assertIn("CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1", argv)
        self.assertTrue(argv[argv.index("--tools") + 1].endswith(",REPL"))
        self.assertEqual(argv[argv.index("--model") + 1], "claude-haiku-5-5")
        reg = [r for r in self.e.registry("p") if r.get("role") == "worker"]
        self.assertIs(reg[0]["code_mode"], True)

    def test_code_mode_not_accepted_runs_without_it_and_says_so(self):
        self.code_mode(accepted=False)
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working"}])
        out = self.hsk("dispatch", self.tasks, "T1")
        self.assertEqual((out["event"], out["code_mode"], out["code_mode_why"]), ("started", "off", "not accepted"))
        self.assertIn("CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude", out["say"])
        argv = self.state()["terminals"]["f1"]["argv"]
        self.assertFalse([x for x in argv if "CODE_MODE" in x])
        self.assertNotIn("REPL", argv[argv.index("--tools") + 1])

    def test_code_mode_banner_fallback_is_recorded(self):
        self.code_mode()
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working", "screen": self.OFF}])
        out = self.hsk("dispatch", self.tasks, "T1")
        self.assertEqual(out["code_mode"], "off")
        self.assertIn("isn't available", out["code_mode_why"])
        upd = [r for r in self.e.registry("p") if r.get("update") and "code_mode" in r]
        self.assertEqual([r["code_mode"] for r in upd], [False])

    def test_code_mode_per_task(self):
        self.code_mode("\"task\"")
        self.tasksfile(["repo . · tier sonnet · effort low · gate cmd:true · code on · status pending",
                        "repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working", "screen": self.ON},
                    {"on": "run", "name": "^t2-", "status": "working"}])
        self.assertEqual(self.hsk("dispatch", self.tasks, "T1")["code_mode"], "on")
        a1 = self.state()["terminals"]["f1"]["argv"]
        self.assertEqual(a1[a1.index("--model") + 1], "claude-sonnet-5-5")
        out = self.hsk("dispatch", self.tasks, "T2")
        self.assertNotIn("code_mode", out)
        self.assertFalse([x for x in self.state()["terminals"]["f2"]["argv"] if "CODE_MODE" in x])
        # true: every worker, except a task that says `code off`.
        self.code_mode("true")
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · code off · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working"}])
        self.assertNotIn("code_mode", self.hsk("dispatch", self.tasks, "T1"))

    def test_code_mode_resume_follows_the_session_not_the_config(self):
        self.code_mode()
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:false · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1, "screen": self.ON},
                    {"on": "run", "name": "^t1-", "status": "working", "screen": self.ON}])
        session = self.hsk("dispatch", self.tasks, "T1")["session"]
        self.e.transcript(session, ['{"type": "user"}'])
        self.hsk("wait", self.tasks, "T1")
        self.e.config("[workers]\ncode_mode = false\n")  # changed mid-run: the resume must not drop Code Mode
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["resumed"], out["code_mode"]), ("retry", session, "on"))
        argv = self.state()["terminals"]["f2"]["argv"]
        self.assertIn("--resume", argv)
        self.assertIn("CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1", argv)
        self.assertTrue(argv[argv.index("--tools") + 1].endswith(",REPL"))

    def test_code_mode_follows_a_resumed_cleared_session(self):
        # T2 resumes the transcript that followed a /clear; the ledger knows only the root's Code Mode.
        self.code_mode()
        self.tasksfile(["worker W1 · repo . · tier haiku · effort low · gate cmd:true · status pending",
                        "needs T1 · worker W1 · repo . · tier haiku · effort medium · gate cmd:true · status pending",
                        "needs T2 · worker W1 · repo . · tier haiku · effort medium · gate cmd:true · status pending"],
                       first={2: 1, 3: 1})
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1, "screen": self.ON},
                    {"on": "run", "name": "^t2-", "write": self.report(2), "status": "done", "turn_add": 1,
                     "screen": self.ON},
                    {"on": "send", "match": "Next task", "status": "working", "turn_add": 1}])
        session = self.hsk("dispatch", self.tasks, "T1")["session"]
        child = "child-of-t1"
        self.e.transcript(session, ['{"type": "user"}'])
        self.e.transcript(child, [json.dumps({"type": "derived-from",
                                              "sessions": [{"id": session, "via": "clear"}]})])
        self.hsk("wait", self.tasks, "T1")
        self.hsk("settle", self.tasks, "T1")
        out = self.hsk("dispatch", self.tasks, "T2")
        self.assertEqual((out["resumed"], out["code_mode"]), (child, "on"))
        self.hsk("wait", self.tasks, "T2")
        self.hsk("settle", self.tasks, "T2")
        out = self.hsk("dispatch", self.tasks, "T3")
        self.assertEqual((out["handover"], out["term"]), (True, "f2"))

    def test_code_mode_handover_only_to_a_matching_agent(self):
        self.code_mode()
        self.tasksfile(["worker W1 · repo . · tier haiku · effort low · gate cmd:true · status pending",
                        "needs T1 · worker W1 · repo . · tier haiku · effort low · gate cmd:true · code off · "
                        "status pending"], first={2: 1})
        self.rules([{"on": "run", "name": "^t1-", "once": True, "write": self.report(1), "status": "done",
                     "turn_add": 1, "screen": self.ON},
                    {"on": "send", "match": "Next task", "status": "working", "turn_add": 1},
                    {"on": "run", "name": "^t2-", "status": "working"}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        self.hsk("settle", self.tasks, "T1")
        out = self.hsk("dispatch", self.tasks, "T2")
        self.assertEqual((out["event"], out["term"]), ("started", "f2"))
        self.assertNotIn("handover", out)
        self.assertEqual(self.sent(), [])  # no /clear, no Next task: a fresh agent without Code Mode
        self.assertEqual(self.state()["removed"], ["f1"])
        self.assertFalse([x for x in self.state()["terminals"]["f2"]["argv"] if "CODE_MODE" in x])

    def test_code_mode_handover_to_a_code_mode_agent(self):
        self.code_mode()
        self.group("low", "low")
        self.rules([{"on": "run", "name": "^t1-", "write": self.report(1), "status": "done", "turn_add": 1,
                     "screen": self.ON},
                    {"on": "send", "match": "Next task", "status": "working", "turn_add": 1}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        self.hsk("settle", self.tasks, "T1")
        out = self.hsk("dispatch", self.tasks, "T2")
        self.assertEqual((out["event"], out["term"], out["handover"]), ("started", "f1", True))

    def test_agents_of_t1_in_two_plans_have_different_names(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        other = os.path.join(self.plans, "q-tasks.md")
        with open(self.tasks) as f:
            write(other, f.read().replace("p-", "q-"))
        write(os.path.join(self.plans, "q-briefs", "T1.md"), BRIEF.format(n=1, first=1).replace("p/", "q/"))
        self.rules([{"on": "run", "name": "^t1-", "status": "working"}])
        first = self.hsk("dispatch", self.tasks, "T1")["term"]
        second = self.hsk("dispatch", other, "T1")["term"]
        terms = self.state()["terminals"]
        self.assertEqual((terms[first]["name"], terms[second]["name"]), ("t1-p", "t1-q"))

    def test_workers_start_without_exit_notes(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working"}])
        self.hsk("dispatch", self.tasks, "T1")
        self.assertIn("--no-notify", self.runs("t1-p")[0])

    def test_worker_argv_dispatch_wait_settle_on_another_cli(self):
        self.e.config('[workers]\nargv = ["agy", "--model", "gemini-4-carbon-high", "--prompt-interactive", "{prompt}"]\n'
                      'extra_args = ["--verbose"]\ncode_mode = true\n')
        write(os.path.join(self.e.claude, ".claude.json"), '{"codeModeCaveatsAcceptedV1": true}')
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "write": self.report(1), "status": "done", "turn_add": 1}])
        out = self.hsk("dispatch", self.tasks, "T1")
        self.assertEqual((out["event"], out["attempt"], out["session"]), ("started", "haiku:low", None))
        self.assertNotIn("code_mode", out)
        t = self.task(1)
        self.assertEqual((t["status"], t["term"], t["session"]), ("running", "f1", None))
        argv = self.state()["terminals"]["f1"]["argv"]
        prog = argv.index("agy")
        self.assertEqual(argv[prog:prog + 4], ["agy", "--model", "gemini-4-carbon-high", "--prompt-interactive"])
        self.assertIn("Task: T1.", argv[prog + 4])
        self.assertNotIn("--effort", argv)
        self.assertNotIn("--verbose", argv)
        self.assertFalse([x for x in argv if "CODE_MODE" in x or x.startswith("CLAUDE_CODE_PROMPT_CACHE_TTL")])
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "pass")

    def test_triage_brief_blocks(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        triage = os.path.join(self.handoffs, "T1-triage.md")
        self.rules([{"on": "run", "name": "^t1-", "status": "working"},
                    {"on": "run", "name": "^triage-", "write": self.submitted(triage, "class: brief\nthe brief is wrong\n"),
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

    def test_blocked_then_answer(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        blocked = "# T1 handoff\n**Status:** blocked\nwhich db?\n"
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1,
                     "write": self.report(1, blocked, "blocked")},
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

    def test_pr_gate_ends_at_push(self):
        other = os.path.join(self.e.root, "other")
        os.makedirs(other)
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · status pending",
                        "repo %s · tier haiku · effort low · gate cmd:true · status pending" % other])
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1,
                     "write": self.report(1, DONE.format(n=1).replace("none", "https://x/pull/1"))}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["pr"], out["ended"]), ("waiting", "https://x/pull/1", "f1"))
        self.assertIn("restored", out)
        t = self.task(1)
        self.assertEqual((t["status"], t["pr"]), ("waiting", "https://x/pull/1"))
        self.assertEqual(self.state()["removed"], ["f1"])
        self.assertEqual(self.sent(), [])  # no rule text sent to the worker
        ledger = os.path.join(self.e.state, "herdr-spec-kit", "ledger.jsonl")
        if os.path.exists(ledger):
            with open(ledger) as f:
                self.assertFalse([l for l in f if json.loads(l).get("task") == "T1"])
        with open(os.path.join(self.handoffs, ".T1.watch.json")) as f:
            w = json.load(f)
        self.assertEqual((w["stage"], w["fix_rounds"], w["extra_fix_rounds"]), ("checks", 0, 0))
        self.assertTrue(w["head_seen_at"])
        nxt = json.loads(run([sys.executable, os.path.join(SCRIPTS, "tasks.py"), "next", self.tasks], self.e.env))
        self.assertEqual((nxt["state"], nxt["task"]["id"]), ("ready", "T2"))

    GH_PR = "https://github.com/owner/repo/pull/1"

    def gh(self, **over):
        """A fake gh with one open PR on the task's branch, all checks green."""
        import fake_gh
        fake = os.path.join(os.path.dirname(FAKE), "fake_gh.py")
        os.chmod(fake, 0o755)
        if not os.path.exists(os.path.join(self.e.bin, "gh")):
            os.symlink(fake, os.path.join(self.e.bin, "gh"))
        state = os.path.join(self.e.root, "gh.json")
        rec = dict(headRefName="p/T1", contexts=[fake_gh.check_run("build"), fake_gh.status_context("ci/lint")])
        rec.update(over)
        write(state, json.dumps({"prs": {self.GH_PR: fake_gh.pr(self.GH_PR, **rec)}}))
        self.e.env.update(FAKE_GH_STATE=state, HSK_WATCH_POLL="0.01")
        rule = os.path.join(self.e.env["XDG_CONFIG_HOME"], "herdr-spec-kit", "gates", "pr.md")
        write(rule, "The description of {pr} says what changed and why.\n")
        return rule

    def gate_report(self, result, why):
        gate = os.path.join(self.handoffs, "T1-gate.md")
        return [[gate, "gate: %s %s\n" % (result, why)], [os.path.join(self.handoffs, ".T1-gate.md.ok"), {"gate": result}]]

    def test_pr_gate(self):
        # The full flow: the worker ends at the push, hsk watch sees green checks and a pr.md, and
        # hsk pr-rule runs one fresh agent for one turn on the green PR.
        rule = self.gh()
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "once": True, "status": "done", "turn_add": 1,
                     "write": self.report(1, DONE.format(n=1).replace("none", self.GH_PR))},
                    {"on": "run", "match": "Evaluate this rule once", "status": "done", "turn_add": 1,
                     "write": self.gate_report("pass", "says what and why")}])
        self.hsk("dispatch", self.tasks, "T1")
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        self.assertEqual(self.hsk("settle", self.tasks, "T1")["event"], "waiting")
        self.assertEqual(self.task(1)["status"], "waiting")
        out = self.hsk("watch", self.tasks, "--once")
        self.assertEqual((out["event"], out["task"], out["rule"]), ("pr_rule_ready", "T1", rule))
        out = self.hsk("pr-rule", self.tasks, "T1")
        self.assertEqual(out, {"event": "checks_passed", "task": "T1"})
        t = self.task(1)
        self.assertEqual((t["status"], t["term"], t["attempts"]), ("done", None, ["haiku:low", "haiku:low"]))
        msg = [r["argv"] for r in self.state()["log"] if r["argv"][:1] == ["run"]][-1][-1]
        self.assertIn("do not wait, poll, comment or merge", msg)
        self.assertIn("The description of %s says" % self.GH_PR, msg)
        self.assertEqual(self.state()["removed"], ["f1", "f2"])
        with open(os.path.join(self.handoffs, ".T1.watch.json")) as f:
            self.assertEqual(json.load(f)["stage"], "done")

    def test_pr_rule_is_capped_by_gates_pr_timeout(self):
        self.gh()
        self.e.config("[gates.pr]\ntimeout_minutes = 0.01\n")
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · status waiting · pr %s" % self.GH_PR])
        # The agent starts a turn and never reports.
        self.rules([{"on": "run", "match": "Evaluate this rule once", "status": "working", "turn_add": 1}])
        started = time.time()
        out = self.hsk("pr-rule", self.tasks, "T1")
        self.assertLess(time.time() - started, 20)
        self.assertEqual(out, {"event": "pr_rule_failed", "task": "T1", "why": "timeout"})
        t = self.task(1)
        self.assertEqual((t["status"], t["term"]), ("waiting", None))
        self.assertEqual(self.state()["removed"], ["f1"])

    def test_pr_gate_settle_keeps_watch_sidecar_keys(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · status running · pr https://x/pull/1"])
        write(self.handoff(1), DONE.format(n=1))
        write(os.path.join(self.handoffs, ".T1.watch.json"), json.dumps({"fix_rounds": 2, "summary": "s"}))
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["pr"]), ("waiting", "https://x/pull/1"))
        with open(os.path.join(self.handoffs, ".T1.watch.json")) as f:
            w = json.load(f)
        self.assertEqual((w["fix_rounds"], w["summary"], w["stage"], w["extra_fix_rounds"]), (2, "s", "checks", 0))

    def test_pr_gate_needs_no_rule(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1,
                     "write": self.report(1, DONE.format(n=1).replace("none", "https://x/pull/1"))}])
        self.hsk("dispatch", self.tasks, "T1")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual(out["event"], "waiting")
        self.assertEqual(self.task(1)["status"], "waiting")

    def test_pr_gate_without_a_pr_keeps_the_agent(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate pr · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1, "write": self.report(1)}])
        self.hsk("dispatch", self.tasks, "T1")
        out = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((out["event"], out["why"]), ("no_pr", "the handoff names no PR"))
        self.assertNotIn("ended", out)
        self.assertEqual(self.task(1)["status"], "waiting")
        self.assertFalse(self.state().get("removed"))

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
        self.assertIn("--status blocked", err)  # a way on for files the worker did not make
        blocked = DONE.format(n=1).replace("**Status:** done", "**Status:** blocked (why: a.txt is not mine)")
        self.assertEqual(self.e.hsk("finish", self.tasks, "T1", "--status", "blocked", stdin=blocked)[0], 0)

    def test_handoff_without_finish_is_not_a_report(self):
        # #4: the worker wrote its handoff but `hsk finish` never passed (a dirty tree, say); its turn
        # ends a moment later. That is a silent end, not done.
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working", "write": [[self.handoff(1), DONE.format(n=1)]],
                     "then": [{"delay": 0.2, "status": "done", "turn_add": 1}]},
                    {"on": "send", "match": "No report", "status": "done", "turn_add": 1}])
        self.hsk("dispatch", self.tasks, "T1")
        out = self.hsk("wait", self.tasks, "T1")
        self.assertEqual((out["event"], out["reason"]), ("failed", "silent"))

    def test_finish_writes_the_report_marker_only_when_its_checks_pass(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status running"])
        marker = os.path.join(self.handoffs, ".T1.report")
        self.e.hsk("finish", self.tasks, "T1", "--status", "done", stdin="\n".join(["l"] * 16))
        self.assertFalse(os.path.exists(marker))
        self.hsk("finish", self.tasks, "T1", "--status", "done", stdin=DONE.format(n=1))
        with open(marker) as f:
            self.assertEqual(json.load(f)["status"], "done")

    def test_busy_agent_is_not_nudged(self):
        # #1: the agent ends its turn while a background command of its own runs (a review).
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working"},
                    {"on": "send", "match": "No report", "status": "done", "turn_add": 1}])
        out = self.hsk("dispatch", self.tasks, "T1")
        argv = self.state()["terminals"]["f1"]["argv"]
        self.assertIn("HSK_BUSY=" + out["session"], argv)
        # Keyed on the start session, not the terminal id: inside a tab the agent's own HC_TERMINAL_ID
        # need not be the id the coordinator holds (D).
        agent = {"HSK_BUSY": out["session"], "HC_TERMINAL_ID": "tab-terminal"}
        self.hsk("busy", "on", env=agent)
        s = self.state()
        s["terminals"]["f1"].update(status="done", turn=1)
        with open(self.fake, "w") as f:
            json.dump(s, f)
        p = subprocess.Popen([sys.executable, os.path.join(SCRIPTS, "hsk.py"), "wait", self.tasks, "T1"],
                             stdout=subprocess.PIPE, text=True, env=self.e.env)
        time.sleep(1.0)
        self.assertIsNone(p.poll())
        self.assertEqual(self.sent(), [])
        # The review ends: the marker goes, the agent's next turn ends with its report.
        self.hsk("busy", "off", env=agent)
        # The report first, as an agent writes it: a turn that ends with none in place is silent.
        write(os.path.join(self.handoffs, ".T1.report"), json.dumps({"status": "done", "ts": time.time()}))
        s = self.state()
        s["terminals"]["f1"].update(status="done", turn=2)
        with open(self.fake, "w") as f:
            json.dump(s, f)
        out, _ = p.communicate(timeout=30)
        self.assertEqual(json.loads(out)["event"], "done")
        self.assertEqual(self.sent(), [])

    def test_stale_busy_marker_is_ignored(self):
        # E: the marker names a process that is gone: the turn end is silent after all. (Without the
        # pid check, the wait would sit out the cap: 3 seconds here.)
        self.e.config("agent_timeout_minutes = 0.05\n")
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1},
                    {"on": "send", "match": "No report", "status": "done", "turn_add": 1}])
        out = self.hsk("dispatch", self.tasks, "T1")
        gone = subprocess.Popen(["true"])
        gone.wait()
        write(os.path.join(self.e.state, "herdr-spec-kit", "busy", out["session"]),
              json.dumps({"pid": gone.pid, "ts": time.time()}))
        out = self.hsk("wait", self.tasks, "T1")
        self.assertEqual((out["event"], out["reason"]), ("failed", "silent"))

    def test_answer_moves_the_cap(self):
        # #2: a late answer gets a full window, not the rest of the attempt's.
        self.e.config("agent_timeout_minutes = 1\n")
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1,
                     "write": self.report(1, "# T1\n**Status:** blocked\nwhich db?\n", "blocked")},
                    {"on": "send", "match": "^postgres$", "status": "working",
                     "then": [{"delay": 0.3, "status": "done", "turn_add": 1, "write": self.report(1)}]}])
        self.hsk("dispatch", self.tasks, "T1")
        self.hsk("wait", self.tasks, "T1")
        run([sys.executable, os.path.join(SCRIPTS, "tasks.py"), "set", self.tasks, "T1",
             "started=2026-01-01T00:00:00Z"], self.e.env)
        self.hsk("answer", self.tasks, "T1", stdin="postgres\n")
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")

    def test_blocked_report_says_where_the_repo_is(self):
        # #10: an agent kept on a block leaves the repo on its branch: say so, and how to restore.
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "done", "turn_add": 1,
                     "write": self.report(1, "# T1\n**Status:** blocked\nno access\n", "blocked")}])
        self.hsk("dispatch", self.tasks, "T1")
        out = self.hsk("wait", self.tasks, "T1")
        self.assertEqual(out["event"], "blocked")
        self.assertIn("tasks.py restore %s T1" % self.tasks, out["restore"])
        self.assertIn("branch", out)

    def test_two_failed_starts_block_restore_and_leave_no_cost_line(self):
        # #6 and #10: no agent is left, so the repo is restored; the registered sessions never ran.
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        out = self.hsk("dispatch", self.tasks, "T1")  # the fake agent never starts a turn
        self.assertEqual(out["event"], "blocked")
        self.assertIn("restored", out)
        self.assertEqual(self.task(1)["status"], "blocked")
        _, cost, _ = self.e.hsk("cost", "p")
        self.assertNotIn("worker", [r["role"] for r in cost["roles"]])

    def test_names_are_made_valid_for_hc(self):
        # #3: hc 0.1.18 refuses upper case; the fake refuses it too.
        self.e.config("[layout]\nagent_tabs = false\n")
        brief = os.path.join(self.spec_dir, "specs", ".drafts", "HS-1-Home-brief.md")
        write(brief, "x")
        self.rules([{"on": "run", "status": "working"}])
        out = self.hsk("agent", "start", "--role", "spec", "--run", "HS-1-Home", "--brief", brief)
        self.assertEqual(out["event"], "started")
        self.assertEqual(self.state()["terminals"]["f1"]["name"], "spec-hs-1-home")
        self.assertIn("--no-notify", self.runs("spec-hs-1-home")[0])  # #9

    def test_dispatch_runs_worker_in_herdr_worktree_and_cleans_cmd_or_keeps_pr(self):
        app = os.path.join(self.spec_dir, "app")
        os.makedirs(app)
        git = ["git", "-C", app, "-c", "user.name=t", "-c", "user.email=t@e"]
        subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
        write(os.path.join(app, "a.txt"), "base\n")
        subprocess.run(git + ["add", "a.txt"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "base"], check=True)
        # Main repo has uncommitted tracked edits; worktree dispatch still succeeds untouched.
        write(os.path.join(app, "a.txt"), "local-edit-on-main\n")
        self.tasksfile(["repo app · tier haiku · effort low · gate cmd:test \"$(git branch --show-current)\" = p/T1 · status pending",
                        "repo app · tier haiku · effort low · gate pr · status pending"])
        self.rules([{"on": "run", "name": "^t1-", "status": "working"},
                    {"on": "run", "name": "^t2-", "status": "done", "turn_add": 1,
                     "write": self.report(2, DONE.format(n=2).replace("none", "https://x/pull/2"))}])
        self.hsk("dispatch", self.tasks, "T1")
        wt1 = os.path.join(self.e.worktrees, "app", "p-T1")
        self.assertTrue(os.path.isdir(wt1))
        self.assertEqual(self.state()["terminals"]["f1"]["cwd"], wt1)
        main_branch = subprocess.run(["git", "-C", app, "branch", "--show-current"],
                                     capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(main_branch, "main")
        # Dirty file in worktree blocks `hsk finish --status done`; dirty main repo does not.
        write(os.path.join(wt1, "untracked.txt"), "dirty\n")
        code, _, err = self.e.hsk("finish", self.tasks, "T1", "--status", "done", stdin=DONE.format(n=1))
        self.assertNotEqual(code, 0)
        self.assertIn("untracked.txt", err)
        os.unlink(os.path.join(wt1, "untracked.txt"))
        self.hsk("finish", self.tasks, "T1", "--status", "done", stdin=DONE.format(n=1))
        s = self.state()
        s["terminals"]["f1"]["status"] = "done"
        s["terminals"]["f1"]["turn"] = 1
        with open(self.fake, "w") as f:
            json.dump(s, f)
        self.assertEqual(self.hsk("wait", self.tasks, "T1")["event"], "done")
        settle1 = self.hsk("settle", self.tasks, "T1")
        self.assertEqual((settle1["event"], settle1["restored"]), ("pass", wt1))
        self.assertFalse(os.path.exists(wt1))
        # Now T2 (`gate pr`): runs in its Herdr worktree and keeps it on disk after settle.
        self.hsk("dispatch", self.tasks, "T2")
        wt2 = os.path.join(self.e.worktrees, "app", "p-T2")
        self.assertTrue(os.path.isdir(wt2))
        self.assertEqual(self.state()["terminals"]["f2"]["cwd"], wt2)
        self.assertEqual(self.hsk("wait", self.tasks, "T2")["event"], "done")
        settle2 = self.hsk("settle", self.tasks, "T2")
        self.assertEqual((settle2["event"], settle2["restored"], settle2["worktree"]), ("waiting", None, wt2))
        self.assertTrue(os.path.isdir(wt2))


class Long(unittest.TestCase):
    """`hsk long`: a slow command runs detached, and each call returns within one slice."""

    def setUp(self):
        self.e = Env(self)
        # Long enough that a fast command finishes in one call; the tests of `running` shorten it.
        self.e.env.update(HSK_LONG_SLICE="20", HSK_BUSY="w1")
        self.work = os.path.join(self.e.root, "work")
        os.makedirs(self.work)
        # Runs before Env's rmtree, so no job outlives its test.
        self.addCleanup(self.e.hsk, "long", "--stop")

    def long(self, *cmd):
        t0 = time.time()
        p = subprocess.run([sys.executable, HSK, "long", "--"] + list(cmd), capture_output=True, text=True,
                           env=self.e.env, cwd=self.work, timeout=30)
        self.took = time.time() - t0
        self.assertTrue(p.stdout, p.stderr)
        return p.returncode, json.loads(p.stdout)

    def until_finished(self, *cmd):
        calls = []
        while True:
            code, out = self.long(*cmd)
            calls.append(out)
            if out["event"] == "finished":
                return code, out, calls
            self.assertEqual(code, 0)
            self.assertLess(len(calls), 20)

    def read(self, path):
        with open(path) as f:
            return f.read().splitlines()

    def test_fast_command(self):
        code, out = self.long("echo one; echo two >&2")
        self.assertEqual((code, out["event"], out["exit"], out["tail"]), (0, "finished", 0, ["one", "two"]))
        self.assertEqual(self.read(out["log"]), ["one", "two"])
        self.assertIn("started", out)

    def test_several_arguments_are_one_command(self):
        _, out = self.long("printf", "%s|", "a b", "c")
        self.assertEqual(out["tail"], ["a b|c|"])

    def test_failing_command(self):
        code, out = self.long("seq 50; exit 7")
        self.assertEqual((code, out["event"], out["exit"]), (3, "finished", 7))
        self.assertEqual(out["tail"], [str(n) for n in range(11, 51)])
        self.assertEqual(len(self.read(out["log"])), 50)

    def test_a_command_that_outlives_two_slices_starts_once(self):
        self.e.env["HSK_LONG_SLICE"] = "1"
        cmd = "echo start >> starts; for i in 1 2 3 4 5 6; do echo $i; sleep 0.45; done"
        code, out, calls = self.until_finished(cmd)
        self.assertGreaterEqual(len(calls), 3)
        first = calls[0]
        self.assertEqual(first["event"], "running")
        self.assertIn("call again: python3 ", first["next"])
        self.assertIn(" long -- ", first["next"])
        self.assertEqual((first["started"], first["log"]), (out["started"], out["log"]))
        self.assertEqual((code, out["exit"]), (0, 0))
        self.assertEqual(self.read(out["log"]), ["1", "2", "3", "4", "5", "6"])
        self.assertEqual(self.read(os.path.join(self.work, "starts")), ["start"])

    def test_the_call_after_a_hand_over_runs_again(self):
        _, one = self.long("echo start >> starts")
        _, two = self.long("echo start >> starts")
        self.assertNotEqual(one["log"], two["log"])
        self.assertTrue(os.path.exists(one["log"]))
        self.assertEqual(len(self.read(os.path.join(self.work, "starts"))), 2)

    def test_a_cut_short_call_loses_nothing(self):
        cmd = "echo start >> starts; sleep 2; echo done"
        env = dict(self.e.env, HSK_LONG_SLICE="20")
        p = subprocess.Popen([sys.executable, HSK, "long", "--", cmd], env=env, cwd=self.work,
                             stdout=subprocess.DEVNULL, start_new_session=True)
        starts = os.path.join(self.work, "starts")
        wait_for(self, lambda: os.path.exists(starts))
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        _, out, _ = self.until_finished(cmd)
        self.assertEqual(out["tail"], ["done"])
        self.assertEqual(self.read(starts), ["start"])

    def test_two_calls_at_once_start_one_run(self):
        cmd = "echo start >> starts; sleep 0.5"
        argv = [sys.executable, HSK, "long", "--", cmd]
        env = dict(self.e.env, HSK_LONG_SLICE="20")
        ps = [subprocess.Popen(argv, env=env, cwd=self.work, stdout=subprocess.PIPE, text=True) for _ in range(2)]
        outs = [json.loads(p.communicate(timeout=30)[0]) for p in ps]
        self.assertEqual([o["event"] for o in outs], ["finished", "finished"])
        self.assertEqual(self.read(os.path.join(self.work, "starts")), ["start"])

    CHILD = "sleep 60 & echo $! > child; echo $$ > shell; echo start >> starts; wait"

    def pids(self):
        files = [os.path.join(self.work, n) for n in ("shell", "child", "starts")]
        wait_for(self, lambda: all(os.path.exists(f) and self.read(f) for f in files))
        return [int(self.read(f)[0]) for f in files[:2]]

    @staticmethod
    def gone(pid):
        """Whether the process has ended; one its new parent has not collected yet counts."""
        try:
            with open("/proc/%d/stat" % pid) as f:
                return f.read().rsplit(")", 1)[1].split()[0] == "Z"
        except OSError:
            return not hcio.pid_alive(pid)

    def test_the_command_ends_when_its_agent_goes(self):
        self.e.env["HSK_LONG_SLICE"] = "1"
        # A shell whose process name is `claude`, as agent_pid() looks for; `read` keeps it from
        # exec-ing its last command.
        claude = os.path.join(self.e.root, "agent", "claude")
        os.makedirs(os.path.dirname(claude))
        os.symlink(shutil.which("bash"), claude)
        call = shlex.join([sys.executable, HSK, "long", "--", self.CHILD])
        agent = subprocess.Popen([claude, "-c", call + "; read _"], env=self.e.env, cwd=self.work,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(agent.wait)
        self.addCleanup(agent.kill)
        self.addCleanup(agent.stdin.close)
        self.addCleanup(agent.stdout.close)
        self.assertEqual(json.loads(agent.stdout.readline())["event"], "running")
        pids = self.pids()
        self.assertFalse(any(self.gone(p) for p in pids))
        agent.kill()
        agent.wait()
        wait_for(self, lambda: all(self.gone(p) for p in pids))
        # The killed run is no result: the same command starts again.
        time.sleep(0.3)
        _, out = self.long(self.CHILD)
        self.assertEqual(out["event"], "running")
        wait_for(self, lambda: len(self.read(os.path.join(self.work, "starts"))) == 2)

    def test_with_no_claude_ancestor_the_command_ends_with_its_terminal(self):
        fake = os.path.join(self.e.root, "fake.json")
        live = {"name": "w", "state": "live", "status": "working", "turn": 0}
        write(fake, json.dumps({"terminals": {"t5": live}, "rules": [], "me": "t0"}))
        # The fake calls the caller's own terminal live whatever its state, so hide whose call it is.
        write(os.path.join(self.e.bin, "hc"), '#!/bin/sh\nunset HC_TERMINAL_ID\nexec %s %s "$@"\n'
              % (shlex.quote(sys.executable), shlex.quote(FAKE)), 0o755)
        env = dict(self.e.env, HC_TERMINAL_ID="t5", FAKE_HC_STATE=fake)
        # In-process: a suite run under Claude Code always has a real `claude` ancestor.
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(hsk, "agent_pid", return_value=None):
            folder = os.path.join(hsk.long_dir(), "job")
            here = os.getcwd()
            os.chdir(self.work)
            try:
                job = hsk.start_job(folder, self.CHILD, "again")
            finally:
                os.chdir(here)
        self.assertEqual(job["watch"], {"term": "t5"})
        pids = self.pids()
        time.sleep(hsk.LONG_CHECK * (hsk.LONG_MISSES + 1))
        self.assertFalse(any(self.gone(p) for p in pids))  # a live terminal keeps it
        write(fake, json.dumps({"terminals": {}, "rules": [], "me": "t0"}))
        wait_for(self, lambda: all(self.gone(p) for p in pids), 30)

    def test_output_still_being_written_when_the_shell_exits_reaches_the_log(self):
        _, out = self.long("echo hi > >(sleep 0.3; cat)")
        self.assertEqual(out["tail"], ["hi"])

    def test_a_dead_supervisor_is_a_failed_job_not_a_running_one(self):
        self.e.env["HSK_LONG_SLICE"] = "1"
        _, out = self.long(self.CHILD)
        pids = self.pids()
        with open(os.path.join(os.path.dirname(out["log"]), "job.json")) as f:
            sup = json.load(f)["sup"]
        os.kill(sup, signal.SIGKILL)
        wait_for(self, lambda: self.gone(sup))
        time.sleep(0.3)
        code, out = self.long(self.CHILD)
        self.assertEqual((code, out["event"], out["exit"]), (3, "finished", 1))
        self.assertIn("supervisor", out["error"])
        wait_for(self, lambda: all(self.gone(p) for p in pids))

    def test_stop_ends_a_running_job(self):
        self.e.env["HSK_LONG_SLICE"] = "1"
        _, first = self.long(self.CHILD)
        pids = self.pids()
        code, out, err = self.e.hsk("long", "--stop")
        self.assertEqual((code, out), (0, {"ok": True, "stopped": 1, "dropped": 0}), err)
        self.assertTrue(all(self.gone(p) for p in pids))  # --stop returns only once they are
        _, out = self.long(self.CHILD)
        self.assertEqual(out["event"], "running")
        self.assertNotEqual(out["log"], first["log"])

    def test_stop_drops_a_result_never_handed_over(self):
        self.e.env["HSK_LONG_SLICE"] = "1"
        cmd = "echo start >> starts; sleep 1.5"
        _, first = self.long(cmd)
        self.assertEqual(first["event"], "running")
        wait_for(self, lambda: any(f.endswith(".result") for f in os.listdir(os.path.dirname(first["log"]))))
        _, out, _ = self.e.hsk("long", "--stop")
        self.assertEqual(out, {"ok": True, "stopped": 0, "dropped": 1})
        _, again = self.long(cmd)
        self.assertEqual(again["event"], "running")
        self.assertEqual(len(self.read(os.path.join(self.work, "starts"))), 2)

    def test_stop_takes_no_command(self):
        code, _, err = self.e.hsk("long", "--stop", "--", "true")
        self.assertEqual(code, 1)
        self.assertIn("no command", err)

    def finish(self, status):
        tasks = os.path.join(self.e.root, "plans", "p-tasks.md")
        write(tasks, HEADER + "- [ ] [[p-briefs/T1]] · T1 · one · repo . · tier haiku · effort low · gate cmd:true · "
              "status running\n")
        write(os.path.join(self.e.root, "plans", "p-briefs", "T1.md"), BRIEF.format(n=1, first=1))
        return self.e.hsk("finish", tasks, "T1", "--status", status,
                          stdin=DONE.format(n=1).replace("done", status))

    def test_finish_done_refuses_while_a_job_runs(self):
        self.e.env["HSK_LONG_SLICE"] = "1"
        self.long(self.CHILD)
        pids = self.pids()
        code, _, err = self.finish("done")
        self.assertEqual(code, 1)
        self.assertIn("still running", err)
        self.assertIn("sleep 60", err)
        self.assertIn("hsk long --stop", err)
        self.assertFalse(any(self.gone(p) for p in pids))
        self.assertFalse(os.path.exists(os.path.join(self.e.root, "plans", "p-handoffs", "T1.md")))

    def test_finish_blocked_ends_the_job(self):
        self.e.env["HSK_LONG_SLICE"] = "1"
        self.long(self.CHILD)
        pids = self.pids()
        code, _, err = self.finish("blocked")
        self.assertEqual(code, 0, err)
        self.assertTrue(all(self.gone(p) for p in pids))

    def test_finish_drops_results_never_handed_over(self):
        self.e.env["HSK_LONG_SLICE"] = "1"
        _, first = self.long("sleep 1.5")
        wait_for(self, lambda: any(f.endswith(".result") for f in os.listdir(os.path.dirname(first["log"]))))
        code, _, err = self.finish("done")
        self.assertEqual(code, 0, err)
        _, again = self.long("sleep 1.5")
        self.assertEqual(again["event"], "running")

    def test_the_default_slice_returns_within_240_seconds(self):
        self.assertGreater(hsk.LONG_MARGIN, 0)
        self.assertLessEqual(hsk.LONG_SLICE + hsk.LONG_MARGIN, 240)


class AgentOverrides(unittest.TestCase):
    """`hsk agent start` applies the brief's `Overrides:` line."""

    setUp = Run.setUp
    rules = Run.rules
    state = Run.state
    hsk = Run.hsk

    def brief(self, text):
        self.e.config("[layout]\nagent_tabs = false\n")
        self.rules([{"on": "run", "status": "working"}])
        path = os.path.join(self.spec_dir, "specs", ".drafts", "o-brief.md")
        write(path, text)
        return path

    def start(self, role, text, *flags):
        out = self.hsk("agent", "start", "--role", role, "--run", "o", "--brief", self.brief(text), *flags)
        return out, self.state()["terminals"]["f1"]["argv"]

    def flag(self, argv, name):
        return argv[argv.index(name) + 1]

    def test_spec_prompt_names_the_interview_depth(self):
        config = '[layout]\nagent_tabs = false\n[spec]\neffort = "high"\n'
        cases = [("medium", None, "", ()),
                 ("high", config, "", ()),
                 ("low", config, "Overrides: effort=low\n", ()),
                 ("max", config, "Overrides: effort=low\n", ("--effort", "max")),
                 ("low", config + 'depth = "low"\n', "", ("--effort", "max")),
                 ("medium", 'cost = "quality"\n[layout]\nagent_tabs = false\n', "", ())]
        for level, conf, text, flags in cases:
            with self.subTest(level=level):
                self.setUp()
                brief = self.brief("Short name: o\n" + text)
                if conf:
                    self.e.config(conf)
                self.hsk("agent", "start", "--role", "spec", "--run", "o", "--brief", brief, *flags)
                argv = self.state()["terminals"]["f1"]["argv"]
                self.assertTrue(argv[-1].endswith("Interview depth: %s." % level), argv[-1])
        self.setUp()
        _, argv = self.start("planner", "Overrides: effort=low\n")
        self.assertNotIn("Interview depth", argv[-1])

    def test_spec_effort_from_the_brief(self):
        out, argv = self.start("spec", "Short name: o\nOverrides: effort=low\n")
        self.assertEqual((out["event"], out["model"], out["effort"]), ("started", "opus", "low"))
        self.assertEqual(self.flag(argv, "--effort"), "low")

    def test_idea_and_planner_pairs(self):
        out, argv = self.start("idea", "Overrides: idea=low\n")
        self.assertEqual((out["effort"], self.flag(argv, "--effort")), ("low", "low"))

    def test_planner_model_and_effort(self):
        out, argv = self.start("planner", "Overrides: planner=opus:low\n")
        self.assertEqual((out["model"], out["effort"], self.flag(argv, "--model")), ("opus", "low", "opus"))

    def test_the_last_line_wins(self):
        out, _ = self.start("spec", "Overrides: nonsense\n  Overrides: effort=max\nOverrides: effort=low\n"
                                    "text Overrides: effort=high\n")
        self.assertEqual(out["effort"], "low")

    def test_flags_beat_the_brief(self):
        out, argv = self.start("spec", "Overrides: spec=sonnet:low\n", "--effort", "high")
        self.assertEqual((out["model"], out["effort"], self.flag(argv, "--effort")), ("sonnet", "high", "high"))

    def test_model_flag_beats_the_brief(self):
        out, argv = self.start("spec", "Overrides: spec=sonnet:low\n", "--model", "haiku")
        self.assertEqual((out["model"], out["effort"], self.flag(argv, "--model")), ("haiku", "low", "haiku"))

    def test_an_invalid_line_starts_nothing(self):
        brief = self.brief("Overrides: spec=sonnet:fast\n")
        code, _, err = self.e.hsk("agent", "start", "--role", "spec", "--run", "o", "--brief", brief)
        self.assertNotEqual(code, 0)
        self.assertIn(brief, err)
        self.assertIn("bad override spec=sonnet:fast", err)
        self.assertEqual(len(err.strip().splitlines()), 1)
        log = self.state().get("log", [])
        self.assertFalse([r for r in log if "run" in r["argv"][:2] or "tab.new" in r["argv"]], log)
        self.assertEqual(self.state()["terminals"], {})
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(brief), "o-dispatch.md")))
        self.assertEqual(self.e.registry("o"), [])

    def dry(self, role, text, *flags, run="o", brief=None):
        brief = brief or self.brief(text)
        return self.hsk("agent", "start", "--role", role, "--run", run, "--brief", brief, *flags, "--dry-run")

    def assertNoSideEffects(self, brief):
        log = self.state().get("log", [])
        self.assertFalse([r for r in log if "run" in r["argv"][:2] or "tab.new" in r["argv"]], log)
        self.assertEqual(self.state()["terminals"], {})
        self.assertEqual(self.e.registry("o"), [])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(brief), "o-dispatch.md")))

    def same_as_start(self, role, text, *flags):
        d = self.dry(role, text, *flags)
        self.assertEqual(d["event"], "dry_run")
        self.assertEqual(d["role"], role)
        self.assertNoSideEffects(self.brief(text))
        self.setUp()
        out, _ = self.start(role, text, *flags)
        self.assertEqual(out["event"], "started")
        self.assertEqual((d["model"], d["effort"]), (out["model"], out["effort"]))
        return d

    def test_dry_run_prints_the_pair_and_starts_nothing(self):
        d = self.dry("spec", "Short name: o\nOverrides: spec=sonnet:low\n")
        self.assertEqual(d, {"event": "dry_run", "role": "spec", "program": "claude", "model": "sonnet",
                             "effort": "low"})
        self.assertNoSideEffects(self.brief("Short name: o\nOverrides: spec=sonnet:low\n"))

    def test_dry_run_matches_start_for_config_brief_and_flags(self):
        self.same_as_start("spec", "Short name: o\n")
        self.setUp()
        self.same_as_start("spec", "Short name: o\nOverrides: spec=sonnet:low\n")
        self.setUp()
        d = self.same_as_start("spec", "Overrides: spec=sonnet:low\n", "--model", "haiku", "--effort", "high")
        self.assertEqual((d["model"], d["effort"]), ("haiku", "high"))

    def test_dry_run_matches_start_for_the_spec_overrides(self):
        for flags in ((), ("--model", "opus", "--effort", "max")):
            with self.subTest(flags=flags):
                self.setUp()
                path = os.path.join(self.spec_dir, "plans", ".drafts", "o-brief.md")
                write(path, "x\n")
                write(os.path.join(self.spec_dir, "specs", "o-spec.md"),
                      '---\ntype: spec\noverrides: "planner=haiku:medium"\n---\n# o\n')
                self.e.config("[layout]\nagent_tabs = false\n")
                self.rules([{"on": "run", "status": "working"}])
                d = self.hsk("agent", "start", "--role", "planner", "--run", "o", "--brief", path, *flags,
                             "--dry-run")
                self.assertNoSideEffects(path)
                s = self.hsk("agent", "start", "--role", "planner", "--run", "o", "--brief", path, *flags)
                self.assertEqual((d["model"], d["effort"]), (s["model"], s["effort"]))
                if not flags:
                    self.assertEqual((d["model"], d["effort"]), ("haiku", "medium"))

    def test_dry_run_with_another_cli_in_planner_argv(self):
        conf = '[layout]\nagent_tabs = false\n[planner]\nargv = ["codex", "--model", "gpt-x"]\n'
        for flags in ((), ("--model", "gpt-y", "--effort", "high")):
            with self.subTest(flags=flags):
                self.setUp()
                brief = self.brief("Short name: o\n")
                self.e.config(conf)
                d = self.hsk("agent", "start", "--role", "planner", "--run", "o", "--brief", brief, *flags,
                             "--dry-run")
                self.assertEqual(d["program"], "codex")
                self.assertEqual(d["model"], flags[1] if flags else "gpt-x")
                self.assertNoSideEffects(brief)
                s = self.hsk("agent", "start", "--role", "planner", "--run", "o", "--brief", brief, *flags)
                self.assertEqual((d["model"], d["effort"]), (s["model"], s["effort"]))

    def test_dry_run_for_the_idea_role(self):
        d = self.same_as_start("idea", "Overrides: idea=low\n")
        self.assertEqual((d["role"], d["effort"]), ("idea", "low"))

    def test_dry_run_writes_no_kb_folder(self):
        kb = os.path.join(self.e.root, "kb")
        self.setUp()
        brief = self.brief("Short name: o\n")
        self.e.config('[layout]\nagent_tabs = false\n[kb]\ndir = "%s"\n' % kb)
        self.dry("planner", "", brief=brief)
        self.assertFalse(os.path.exists(kb))
        self.hsk("agent", "start", "--role", "planner", "--run", "o", "--brief", brief)
        self.assertTrue(os.path.isdir(os.path.join(kb, "checks")))

    def test_dry_run_on_an_invalid_line_fails_like_a_start(self):
        brief = self.brief("Overrides: spec=sonnet:fast\n")
        args = ("agent", "start", "--role", "spec", "--run", "o", "--brief", brief)
        code, _, err = self.e.hsk(*args)
        dcode, dout, derr = self.e.hsk(*args, "--dry-run")
        self.assertNotEqual(dcode, 0)
        self.assertEqual(derr, err)
        self.assertFalse(dout)
        self.assertEqual(len(derr.strip().splitlines()), 1)
        self.assertNotEqual(code, 0)


class SpecOverrides(unittest.TestCase):
    """The planner also reads `overrides:` from the spec document's frontmatter."""

    setUp = Run.setUp
    rules = Run.rules
    state = Run.state
    hsk = Run.hsk

    def inputs(self, spec=None, brief=""):
        """Write the config, the spec document (spec: its overrides line) and the brief."""
        self.e.config('[planner]\nmodel = "sonnet"\neffort = "high"\n[layout]\nagent_tabs = false\n')
        self.rules([{"on": "run", "status": "working"}])
        if spec is not None:
            write(self.spec_path(), "---\ntype: spec\n%s\n---\n# p\n" % spec)
        path = os.path.join(self.spec_dir, "plans", ".drafts", "p-brief.md")
        write(path, "x\n" + brief)
        return path

    def spec_path(self):
        return os.path.join(self.spec_dir, "specs", "p-spec.md")

    def started(self, spec=None, brief="", flags=(), role="planner"):
        path = self.inputs(spec, brief)
        out = self.hsk("agent", "start", "--role", role, "--run", "p", "--brief", path, *flags)
        return out["model"], out["effort"]

    def test_the_spec_sets_the_planner(self):
        self.assertEqual(self.started('overrides: "planner=haiku:medium"'), ("haiku", "medium"))

    def test_text_after_the_closing_quote_is_ignored(self):
        self.assertEqual(self.started('overrides: "planner=haiku:medium"  # for this one'), ("haiku", "medium"))

    def test_spec_beats_config(self):
        self.assertEqual(self.started('overrides: "planner=opus:medium"'), ("opus", "medium"))

    def test_brief_beats_spec(self):
        self.assertEqual(self.started('overrides: "planner=opus:medium"', "Overrides: planner=haiku:low\n"),
                         ("haiku", "low"))

    def test_flag_beats_brief(self):
        self.assertEqual(self.started('overrides: "planner=opus:medium"', "Overrides: planner=haiku:low\n",
                                      ("--effort", "max")), ("haiku", "max"))

    def test_fields_merge_separately(self):
        self.assertEqual(self.started('overrides: "planner=opus:medium"', "Overrides: effort=low\n"), ("opus", "low"))

    def test_no_spec_document(self):
        self.assertEqual(self.started(), ("sonnet", "high"))

    def test_no_overrides_key(self):
        self.assertEqual(self.started("status: approved"), ("sonnet", "high"))

    def test_spec_and_idea_never_read_it(self):
        self.assertEqual(self.started('overrides: "nonsense"', role="spec"), ("opus", "medium"))
        self.assertEqual(self.started('overrides: "nonsense"', role="idea"), ("sonnet", "high"))

    def test_an_invalid_value_starts_nothing(self):
        path = self.inputs('overrides: "planner=sonnet:fast"', "Overrides: planner=haiku:low\n")
        code, _, err = self.e.hsk("agent", "start", "--role", "planner", "--run", "p", "--brief", path,
                                  "--model", "opus", "--effort", "max")
        self.assertNotEqual(code, 0)
        self.assertIn(self.spec_path(), err)
        self.assertIn("bad override planner=sonnet:fast", err)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertFalse([r for r in self.state().get("log", []) if "run" in r["argv"][:2]])
        self.assertEqual(self.e.registry("p"), [])


class PhaseAgents(unittest.TestCase):
    setUp = Run.setUp
    rules = Run.rules
    state = Run.state
    hsk = Run.hsk
    tasksfile = Run.tasksfile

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
        self.assertTrue(term["argv"][-1].endswith("Coordinator: t0. Interview depth: medium."))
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

    def test_the_planners_result_ends_with_merge_policy_and_spend(self):
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending · merge auto"])
        env = {"HSK_ROLE": "planner", "HSK_RUN": "p", "HSK_DRAFTS": os.path.join(self.plans, ".drafts")}
        out = self.hsk("done", stdin="The plan.\n", env=env)
        with open(out["path"]) as f:
            text = f.read()
        self.assertTrue(text.startswith("The plan.\n\nMerge policy and projected spend:\n- T1: merge auto · no cost data yet\n"), text)
        out = self.hsk("done", "--blocked", stdin="no\n", env=env)
        with open(out["path"]) as f:
            self.assertEqual(f.read(), "no\n")

    def small(self, criteria=2, tasks=1):
        spec = os.path.join(self.spec_dir, "specs", "p-spec.md")
        write(spec, "---\nstatus: draft\n---\n# Spec\n\n## Acceptance criteria\n\n" + "- [ ] x\n" * criteria
              + "\n## Boundaries\n- [ ] not one\n")
        plan = os.path.join(self.plans, "p-plan.md")
        write(plan, "---\nstatus: draft\n---\n# Plan\n")
        self.tasksfile(["repo . · tier haiku · effort low · gate cmd:true · status pending · merge ask"] * tasks)
        return spec, plan

    def status_of(self, path):
        with open(path) as f:
            return [ln for ln in f if ln.startswith("status:")][0].split()[1]

    def test_one_yes_covers_a_small_spec_and_its_plan(self):
        spec, plan = self.small()
        out = self.hsk("approve", "spec", spec, "--with-plan")
        self.assertEqual((out["approved"], self.status_of(spec)), ([], "draft"))
        out = self.hsk("approve", "plan", plan, "--tasks", "--with-spec")
        self.assertEqual(out["approved"], [spec, plan, self.tasks])
        self.assertEqual((self.status_of(spec), self.status_of(plan)), ("approved", "approved"))

    def test_a_bigger_spec_needs_its_own_yes(self):
        spec, _ = self.small(criteria=4)
        code, _, err = self.e.hsk("approve", "spec", spec, "--with-plan")
        self.assertEqual(code, 1)
        self.assertIn("4 acceptance criteria", err)
        spec, plan = self.small(tasks=2)
        code, _, err = self.e.hsk("approve", "plan", plan, "--tasks", "--with-spec")
        self.assertEqual(code, 1)
        self.assertIn("2 tasks", err)
        self.assertEqual((self.status_of(spec), self.status_of(plan)), ("draft", "draft"))

    def test_ask_and_done_from_a_quoted_heredoc(self):
        # The skills tell agents to run: python3 "$HSK" ask <<'HSK_END' ... HSK_END, in one Bash call.
        body = ("Q: does \"it\" use `make test` or $HOME/bin?\n\n"
                "GUESS: it's `$(echo no)` and ${VAR:-x}; a \\ backslash stays.\n\n\nEnd.\n")
        env = dict(self.e.env, HSK=os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "skills", "run",
                                                                  "scripts", "hsk.py")),
                   HSK_ROLE="spec", HSK_RUN="home", HSK_DRAFTS=self.drafts(), VAR="expanded")
        for cmd, name in (("ask", "home-ask.md"), ("done", "home-result.md"), ("done --blocked", "home-blocked.md")):
            script = "python3 \"$HSK\" %s <<'HSK_END'\n%sHSK_END\n" % (cmd, body)
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            with open(self.drafts(name)) as f:
                self.assertEqual(f.read(), body, cmd)

    def test_skills_hand_questions_and_results_to_a_heredoc(self):
        root = os.path.join(os.path.dirname(__file__), "..", "skills")
        for rel in ("run/protocol.md", "spec/agent.md", "plan/planner.md"):
            with open(os.path.join(root, rel)) as f:
                text = f.read()
            # The heredoc form is in the protocol; the agent files point to it.
            self.assertIn("<<'HSK_END'" if rel == "run/protocol.md" else "../run/protocol.md", text, rel)
            self.assertNotRegex(text, r"(ask|done)( --blocked)? < (specs|plans|<that)", rel)
            self.assertNotRegex(text, r"Write .*-(ask|result)\.md", rel)

    def test_review_round_and_finish(self):
        self.e.config("[layout]\nagent_tabs = false\n")
        env = {"HSK_ROLE": "spec", "HSK_RUN": "home", "HSK_DRAFTS": self.drafts()}
        spec = os.path.join(self.spec_dir, "specs", "HS-1-home-spec.md")
        write(spec, "---\nstatus: draft\n---\n# x\n")
        review = self.drafts("home-review-1.md")
        self.rules([{"on": "run", "name": "^review-1-home", "status": "done", "turn_add": 1,
                     "write": Run.submitted(review, "review: x\nBlockers\n  1. 1 AC: vague\nVerdict: fix blockers first\n")}])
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

    def test_plan_review_round_is_skipped_for_a_simple_plan(self):
        self.e.config("[layout]\nagent_tabs = false\n")
        env = {"HSK_ROLE": "planner", "HSK_RUN": "p", "HSK_DRAFTS": self.drafts()}
        Run.tasksfile(self, ["repo . · tier haiku · effort low · gate cmd:true · status pending"])
        brief = os.path.join(self.plans, "p-briefs", "T1.md")
        with open(brief) as f:
            text = f.read()
        write(brief, text.replace("haiku:low", "haiku:medium").replace("override: test\n", ""))
        write(self.tasks, HEADER + "- [ ] [[p-briefs/T1]] · T1 · repo . · tier haiku · effort medium · "
                                   "gate cmd:true · merge never · status pending\n")
        plan = os.path.join(self.plans, "p-plan.md")
        write(plan, "# plan\n## Coverage\n| Criterion | Task |\n|---|---|\n| a | T1 |\n")
        out = self.hsk("review", "round", "1", "--target", "plan", plan, env=env)
        self.assertEqual((out["event"], out["round"]), ("skipped", 1), out)
        self.assertEqual(self.state().get("terminals"), {})
        review = self.drafts("p-plan-review-1.md")
        self.rules([{"on": "run", "name": "^review-1-p", "status": "done", "turn_add": 1,
                     "write": Run.submitted(review, "Verdict: approve\n")}])
        out = self.hsk("review", "round", "1", "--target", "plan", plan, "--force", env=env)
        self.assertEqual(out["event"], "review")

    def test_review_round_marks_its_agent_busy(self):
        # #1: the spec agent ends its turn while the round runs; its terminal is busy until the end.
        self.e.config("[layout]\nagent_tabs = false\n")
        env = {"HSK_ROLE": "spec", "HSK_RUN": "home", "HSK_DRAFTS": self.drafts(), "HSK_BUSY": "s5"}
        spec = os.path.join(self.spec_dir, "specs", "HS-1-home-spec.md")
        write(spec, "---\nstatus: draft\n---\n# x\n")
        review = self.drafts("home-review-1.md")
        self.rules([{"on": "run", "name": "^review-1-home", "status": "working",
                     "then": [{"delay": 0.8, "status": "done", "turn_add": 1,
                               "write": Run.submitted(review, "review: x\nVerdict: approve\n")}]}])
        e = dict(self.e.env, **env)
        p = subprocess.Popen([sys.executable, os.path.join(SCRIPTS, "hsk.py"), "review", "round", "1", "--target",
                              "spec", spec], stdout=subprocess.PIPE, text=True, env=e)
        busy = os.path.join(self.e.state, "herdr-spec-kit", "busy", "s5")
        seen = False
        for _ in range(60):
            seen = seen or os.path.exists(busy)
            if p.poll() is not None:
                break
            time.sleep(0.05)
        out, _ = p.communicate(timeout=30)
        self.assertTrue(seen)
        self.assertFalse(os.path.exists(busy))
        # C: already busy when the reviewer is started.
        self.assertEqual([r["busy"] for r in self.state()["log"] if "review-1-home" in r["argv"]], [["s5"]])
        self.assertEqual(json.loads(out)["event"], "review")

    def test_own_drafts_only(self):
        # #14: `auth` must not catch `auth-tokens-*`.
        self.e.config("[layout]\nagent_tabs = false\n")
        for name in ("auth-brief.md", "auth-result.md", "auth-review-1.md", ".auth-review-1.md.ok",
                     "auth-tokens-brief.md", "auth-tokens-review-1.md", "auth-dispatch.md"):
            write(self.drafts(name), "term: f9\nrun: auth\n" if name == "auth-dispatch.md" else "x")
        self.hsk("agent", "end", self.drafts("auth-dispatch.md"))
        self.assertEqual(sorted(os.listdir(self.drafts())), ["auth-tokens-brief.md", "auth-tokens-review-1.md"])
        env = {"HSK_ROLE": "spec", "HSK_RUN": "auth", "HSK_DRAFTS": self.drafts()}
        spec = os.path.join(self.spec_dir, "specs", "auth-spec.md")
        write(spec, "---\nstatus: draft\n---\n")
        self.rules([{"on": "run", "status": "working"}])
        code, _, err = self.e.hsk("review", "round", "1", "--target", "spec", spec, "--timeout", "1", env=env)
        self.assertNotIn("still in", err)

    def test_idea_agent_gets_the_skill_by_path(self):
        # #16: the capped skills list may hide the skill's name.
        self.e.config("[layout]\nagent_tabs = false\n")
        brief = self.drafts("idea1-brief.md")
        write(brief, "an idea")
        self.rules([{"on": "run", "status": "working"}])
        self.hsk("agent", "start", "--role", "idea", "--run", "idea1", "--brief", brief)
        prompt = self.state()["terminals"]["f1"]["argv"][-1]
        kit = os.path.normpath(os.path.join(SCRIPTS, "..", "..", ".."))
        self.assertIn("Read %s/skills/idea-refine/SKILL.md" % kit, prompt)
        self.assertNotIn("herdr-spec-kit:idea-refine", prompt)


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
        self.assertTrue(out["log"].startswith(os.path.join(self.spec_dir, "plans", "logs") + os.sep))

    def test_baseline_leaves_nothing_outside_plans_when_the_spec_folder_is_the_repo(self):
        # Live run, 0.17.0: the log went to <repo>/logs/, and hsk finish refused the untracked folder.
        repo = os.path.join(self.e.root, "repo")
        os.makedirs(repo)
        for c in (["init", "-q"], ["-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", "-C", repo] + c, check=True)
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(FAKE), "..", "skills", "run", "scripts", "hsk.py"),
                            "baseline", "--repo", repo, "--", "true"],
                           capture_output=True, text=True, env=self.e.env, cwd=repo)
        self.assertEqual(json.loads(p.stdout)["exit"], 0, p.stderr)
        st = subprocess.run(["git", "-C", repo, "status", "--porcelain", "--untracked-files=all"],
                            capture_output=True, text=True).stdout.splitlines()
        self.assertTrue(st)
        self.assertEqual([l for l in st if not l[3:].startswith("plans/")], [])

    def test_size_errors(self):
        self.assertEqual(self.e.hsk("size", "D1", "S0", "V1", "R0", "N0", "X1")[0], 1)
        self.assertEqual(self.e.hsk("size", "D1", "D0", "V1", "R0", "N0", "C1")[0], 1)


FINDING = {"severity": "blocker", "path": "a.py", "line": 3, "side": "new", "text": "off by one"}


class SubmitFindings(unittest.TestCase):
    """hsk submit --findings: the review a person asked for, as checked JSON."""

    def setUp(self):
        self.e = Env(self)
        self.path = os.path.join(self.e.root, "drafts", "review.json")
        self.marker = os.path.join(self.e.root, "drafts", ".review.json.ok")

    def submit(self, text, *flags):
        return self.e.hsk("submit", "--out", self.path, *(flags or ["--findings"]), stdin=text)

    def test_a_valid_review_is_written_with_its_marker(self):
        rows = [FINDING, dict(FINDING, severity="suggestion", side="old", text="naïve — reword"),
                dict(FINDING, path=None, line=None)]
        for data in ({"verdict": "fix", "summary": "two", "findings": rows},
                     {"verdict": "approve", "summary": "", "findings": []}):
            code, out, err = self.submit(json.dumps(data))
            self.assertEqual((code, out["ok"], out["path"]), (0, True, self.path), err)
            with open(self.path, encoding="utf-8") as f:
                self.assertEqual(f.read(), json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            self.assertTrue(os.path.exists(self.marker))

    def test_a_bad_review_is_refused_and_nothing_is_written(self):
        good = {"verdict": "fix", "summary": "s", "findings": [FINDING]}
        bad = [("JSON", "not json"), ("stdin", ""), ("object", "[1]"),
               ("verdict", {"summary": "s", "findings": []}), ("verdict", dict(good, verdict="maybe")),
               ("verdict", dict(good, verdict=["fix"])), ("summary", dict(good, summary=1)),
               ("findings", dict(good, findings={})), ("findings[0]", dict(good, findings=["x"])),
               ("Unicode", dict(good, summary="\ud800"))]
        for key, values in (("severity", ["nit", None]), ("side", ["left", None]), ("path", ["", 1]),
                            ("line", [0, -1, True, "5", 2.0]), ("text", ["", "  \n", None])):
            bad += [(key, dict(good, findings=[dict(FINDING, **{key: v})])) for v in values]
            bad.append((key, dict(good, findings=[{k: v for k, v in FINDING.items() if k != key}])))
        for word, data in bad:
            code, out, err = self.submit(data if isinstance(data, str) else json.dumps(data))
            self.assertEqual((code, out, err.count("\n")), (1, None, 1), (data, err))
            self.assertIn(word, err, data)
            self.assertFalse(os.path.exists(self.path), data)
            self.assertFalse(os.path.exists(self.marker), data)

    def test_without_the_flag_any_text_is_taken(self):
        code, _, err = self.submit("Verdict: approve\n", "--out", self.path)
        self.assertEqual(code, 0, err)
        with open(self.path) as f:
            self.assertEqual(f.read(), "Verdict: approve\n")


class NoToml(unittest.TestCase):
    """#11: on Python 3.9 and 3.10 with no tomli, commands inside agents still work."""

    def setUp(self):
        self.e = Env(self)
        self.e.config('[review]\nargv = ["claude", "--model", "sonnet"]\n')

    def hsk(self, *args, env=None, stdin=None, script=None):
        script = script or os.path.join(SCRIPTS, "hsk.py")
        code = ("import sys, runpy; sys.modules['tomllib'] = None; sys.modules['tomli'] = None; "
                "sys.path.insert(0, %r); sys.argv = [%r] + sys.argv[1:]; runpy.run_path(%r, run_name='__main__')"
                % (os.path.dirname(script), script, script))
        e = dict(self.e.env, **(env or {}))
        p = subprocess.run([sys.executable, "-c", code] + list(args), capture_output=True, text=True, env=e,
                           input=stdin)
        return p.returncode, p.stdout, p.stderr

    def test_agent_side_commands_need_no_toml(self):
        d = os.path.join(self.e.root, "d")
        env = {"HSK_ROLE": "spec", "HSK_RUN": "k", "HSK_DRAFTS": d}
        self.assertEqual(self.hsk("ask", env=env, stdin="Q?")[0], 0)
        self.assertEqual(self.hsk("done", env=env, stdin="R")[0], 0)
        self.assertEqual(self.hsk("submit", "--out", os.path.join(d, "x.md"), stdin="y")[0], 0)

    def test_agents_get_the_config_as_json(self):
        code, out, err = self.e.hsk("argv", "--role", "spec", "--run", "k", "--prompt", "p")
        argv = json.loads(out)["argv"] if isinstance(out, str) else out["argv"]
        js = [a for a in argv if a.startswith("HSK_CONFIG_JSON=")][0].split("=", 1)[1]
        self.assertEqual(json.loads(js)["review"]["argv"], ["claude", "--model", "sonnet"])
        code, out, err = self.hsk("argv", "--role", "plan-review", "--run", "k", "--prompt", "p",
                                  env={"HSK_ROLE": "spec", "HSK_CONFIG_JSON": js})
        self.assertEqual(code, 0, err)
        self.assertIn("sonnet", json.loads(out)["argv"])

    def test_review_scripts_read_the_config_from_json(self):
        # G: profiles.py and reviewers.py run inside the spec agent and the planner.
        review_scripts = os.path.join(os.path.dirname(os.path.dirname(SCRIPTS)), "review", "scripts")
        profiles = os.path.join(self.e.root, "profiles")
        write(os.path.join(profiles, "k8s.md"), "---\ntype: profile\ntags: [k8s]\n---\n## Spec\nx\n")
        js = json.dumps({"review": {"argv": ["agent", "-p"]}, "profiles": {"dirs": [profiles]}})
        env = {"HSK_CONFIG_JSON": js}
        code, out, err = self.hsk("list", env=env, script=os.path.join(review_scripts, "profiles.py"))
        self.assertEqual(code, 0, err)
        self.assertEqual([p["file"] for p in json.loads(out)], ["k8s.md"])
        code, out, err = self.hsk("info", "--round", "1", env=env, script=os.path.join(review_scripts, "reviewers.py"))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["program"], "agent")

    def test_coordinator_commands_say_what_is_missing(self):
        code, out, err = self.hsk("cost", "k")
        self.assertEqual(code, 2)
        self.assertIn("needs Python 3.11+ or the tomli package", err)


if __name__ == "__main__":
    unittest.main()
