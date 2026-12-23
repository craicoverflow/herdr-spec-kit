"""Tests for skills/run/scripts/hsk.py: argv building, the session registry and the ledger.

Run from the repo root: python3 -m unittest discover -s tests -v
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "run", "scripts")
HSK = os.path.join(SCRIPTS, "hsk.py")
COORD = "c0000000-0000-0000-0000-000000000000"


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)


def entry(rid, ts, out=10, model="claude-sonnet-5-5", inp=0, read=1000, w5=0, w1=100):
    return json.dumps({"type": "assistant", "requestId": rid, "timestamp": ts, "message": {"model": model, "usage": {
        "input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": read,
        "cache_creation_input_tokens": w5 + w1,
        "cache_creation": {"ephemeral_5m_input_tokens": w5, "ephemeral_1h_input_tokens": w1}}}})


class Env:
    """A temp home: state, config, Claude transcripts and a bin folder with fake programs."""

    def __init__(self, test):
        self.root = tempfile.mkdtemp(prefix="hsk-test-")
        test.addCleanup(shutil.rmtree, self.root)
        self.state = os.path.join(self.root, "state")
        self.claude = os.path.join(self.root, "claude")
        self.worktrees = os.path.join(self.root, "worktrees")
        self.bin = os.path.join(self.root, "bin")
        self.conf = os.path.join(self.root, "config.toml")
        self.project = os.path.join(self.claude, "projects", "-slug")
        os.makedirs(self.project)
        os.makedirs(self.bin)
        write(os.path.join(self.bin, "claude"), "#!/bin/sh\nexit 0\n", 0o755)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("HSK", "HC_", "HERDR_", "CLAUDE", "ANTHROPIC"))}
        # HOME too: a planner's start creates the default KB folder under it. A subfolder, so the
        # temp repos stay outside it.
        self.env.update(HOME=os.path.join(self.root, "home"), XDG_STATE_HOME=self.state, CLAUDE_CONFIG_DIR=self.claude, HSK_CONFIG=self.conf,
                        HSK_WORKTREES=self.worktrees,
                        PATH=self.bin + os.pathsep + os.environ.get("PATH", ""),
                        CLAUDE_CODE_SESSION_ID=COORD)

    def config(self, text):
        write(self.conf, text)

    def transcript(self, session, lines, sub=None):
        path = os.path.join(self.project, session + ".jsonl")
        if sub:
            path = os.path.join(self.project, session, "subagents", sub + ".jsonl")
        write(path, "\n".join(lines) + "\n")

    def hsk(self, *args, env=None, stdin=None):
        e = dict(self.env, **(env or {}))
        for k, v in list(e.items()):
            if v is None:
                del e[k]
        p = subprocess.run([sys.executable, HSK] + list(args), capture_output=True, text=True, env=e,
                           input=stdin)
        try:
            data = json.loads(p.stdout) if p.stdout.strip() else None
        except ValueError:
            data = p.stdout
        return p.returncode, data, p.stderr

    def registry(self, key):
        path = os.path.join(self.state, "herdr-spec-kit", "runs", key, "sessions.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(x) for x in f.read().splitlines()]


class Argv(unittest.TestCase):
    def setUp(self):
        self.e = Env(self)

    def test_spec_agent_lean_start_and_registry(self):
        code, r, err = self.e.hsk("argv", "--role", "spec", "--run", "clean-home", "--prompt", "Read agent.md")
        self.assertEqual(code, 0, err)
        argv = r["argv"]
        self.assertEqual(argv[0], "env")
        for v in ("HSK_RUN=clean-home", "HSK_ROLE=spec", "HSK_COORDINATOR_SESSION=" + COORD,
                  "XDG_STATE_HOME=" + self.e.state, "CLAUDE_CONFIG_DIR=" + self.e.claude,
                  "CLAUDE_CODE_PROMPT_CACHE_TTL=1h", "ENABLE_CLAUDEAI_MCP_SERVERS=false",
                  "SLASH_COMMAND_TOOL_CHAR_BUDGET=1500"):
            self.assertIn(v, argv)
        prog = argv.index(os.path.join(self.e.bin, "claude"))
        self.assertEqual(argv[prog + 1:prog + 3], ["--tools", "Bash,Read,Edit,Write,Glob,Grep,ToolSearch"])
        self.assertEqual(argv[prog + 3:prog + 5], ["--model", "opus"])
        self.assertIn("--effort", argv)
        self.assertEqual(argv[argv.index("--effort") + 1], "medium")
        self.assertEqual(argv[argv.index("--session-id") + 1], r["session"])
        self.assertEqual(json.loads(argv[argv.index("--settings") + 1]), {"disableClaudeAiConnectors": True})
        self.assertIn("--exclude-dynamic-system-prompt-sections", argv)
        self.assertNotIn("--disable-slash-commands", argv)
        self.assertEqual(argv[-1], "Read agent.md")
        self.assertIn("PATH=" + self.e.env["PATH"], argv)
        reg = self.e.registry("clean-home")
        self.assertEqual([x["role"] for x in reg], ["coordinator", "spec"])
        self.assertEqual(reg[0]["session"], COORD)
        self.assertEqual((reg[1]["session"], reg[1]["coordinator_session"], reg[1]["model"], reg[1]["effort"]),
                         (r["session"], COORD, "opus", "medium"))

    def test_reviewers_and_triage_lose_slash_commands_workers_keep_them(self):
        for role in ("plan-review", "triage"):
            _, r, err = self.e.hsk("argv", "--role", role, "--run", "x", "--prompt", "p")
            self.assertIn("--disable-slash-commands", r["argv"], role)
            if role == "triage":
                self.assertEqual((r["model"], r["effort"]), ("haiku", "medium"))
        _, r, err = self.e.hsk("argv", "--role", "worker", "--run", "x", "--model", "haiku", "--effort", "low",
                               "--prompt", "p", "--settings", '{"advisorModel":"opus"}')
        self.assertNotIn("--disable-slash-commands", r["argv"])
        hsk_py = os.path.join(os.path.realpath(SCRIPTS), "hsk.py")
        self.assertEqual(json.loads(r["argv"][r["argv"].index("--settings") + 1]),
                         {"disableClaudeAiConnectors": True, "advisorModel": "opus",
                          "permissions": {"deny": ["Bash(gh pr merge *)", 'Bash(python3 "$HSK" merge *)',
                                                   "Bash(python3 $HSK merge *)", "Bash(python3 %s merge *)" % hsk_py]}})

    def test_lean_settings_from_config_per_role(self):
        self.e.config('[lean]\nskill_budget = 0\nexclude_dynamic = false\n\n[lean.planner]\nconnectors = true\n'
                      'strict_mcp = true\n')
        _, r, _ = self.e.hsk("argv", "--role", "planner", "--run", "x", "--prompt", "p")
        a = r["argv"]
        self.assertNotIn("ENABLE_CLAUDEAI_MCP_SERVERS=false", a)
        self.assertFalse(any(x.startswith("SLASH_COMMAND_TOOL_CHAR_BUDGET") for x in a))
        self.assertNotIn("--settings", a)
        self.assertNotIn("--exclude-dynamic-system-prompt-sections", a)
        self.assertIn("--strict-mcp-config", a)
        _, r, _ = self.e.hsk("argv", "--role", "spec", "--run", "x", "--prompt", "p")
        self.assertIn("ENABLE_CLAUDEAI_MCP_SERVERS=false", r["argv"])
        self.e.config('[lean]\nconnectors = "no"\n')
        code, _, err = self.e.hsk("argv", "--role", "spec", "--run", "x", "--prompt", "p")
        self.assertEqual(code, 2)
        self.assertIn("connectors", err)

    def test_cursor_reviewer_effort_suffix_and_unpriced(self):
        self.e.config('[review]\nargv = ["agent", "--model", "gpt-5.6-sol-medium"]\n')
        _, r, err = self.e.hsk("argv", "--role", "code-review", "--run", "x", "--effort", "low", "--prompt", "p")
        self.assertIsNone(r["session"])
        a = r["argv"]
        self.assertIn("gpt-5.6-sol-low", a)
        self.assertNotIn("--effort", a)
        self.assertNotIn("--session-id", a)
        self.assertNotIn("ENABLE_CLAUDEAI_MCP_SERVERS=false", a)
        self.assertEqual(a[-1], "p")
        self.assertEqual(r["billed_by"], "Cursor")
        code, _, err = self.e.hsk("argv", "--role", "code-review", "--run", "x", "--effort", "high", "--prompt", "p")
        self.assertEqual(code, 1)

    def test_spec_review_rounds_and_placeholder(self):
        self.e.config('[[review.rounds]]\nlabel = "neon"\nargv = ["agy", "--prompt-interactive", "{prompt}", "--x"]\n')
        _, r, err = self.e.hsk("argv", "--role", "spec-review", "--run", "x", "--round", "2", "--prompt", "go")
        self.assertEqual(r["label"], "neon")
        self.assertEqual(r["argv"][-3:], ["--prompt-interactive", "go", "--x"])
        reg = self.e.registry("x")
        self.assertEqual((reg[-1]["program"], reg[-1]["round"], reg[-1]["label"]), ("agy", 2, "neon"))

    PLANNER_AGY = '[planner]\nargv = ["agy", "--model", "gemini-4-carbon-high", "--prompt-interactive", "{prompt}"]\n'

    def test_planner_argv_runs_another_cli(self):
        self.e.config(self.PLANNER_AGY)
        _, r, err = self.e.hsk("argv", "--role", "planner", "--run", "x", "--prompt", "go")
        a = r["argv"]
        prog = a.index("agy")
        self.assertEqual(a[prog:], ["agy", "--model", "gemini-4-carbon-high", "--prompt-interactive", "go"])
        # None of the Claude-only additions: no lean flags, no effort flag, no cache lifetime.
        self.assertNotIn("--tools", a)
        self.assertNotIn("--effort", a)
        self.assertFalse([x for x in a if x.startswith("CLAUDE_CODE_PROMPT_CACHE_TTL")])
        self.assertIn("HSK_ROLE=planner", a)
        self.assertEqual((r["program"], r["model"]), ("agy", "gemini-4-carbon-high"))
        reg = self.e.registry("x")
        self.assertEqual((reg[-1]["role"], reg[-1]["program"]), ("planner", "agy"))

    def test_planner_argv_model_given_replaces_its_model(self):
        self.e.config(self.PLANNER_AGY)
        _, r, _ = self.e.hsk("argv", "--role", "planner", "--run", "x", "--model", "gemini-4-neon-high",
                             "--prompt", "go")
        a = r["argv"]
        self.assertEqual(a.count("--model"), 1)
        self.assertEqual(a[a.index("--model") + 1], "gemini-4-neon-high")
        self.assertEqual(a[-2:], ["--prompt-interactive", "go"])

    def test_planner_argv_only_for_the_planner(self):
        self.e.config(self.PLANNER_AGY)
        for role in ("spec", "triage"):
            _, r, _ = self.e.hsk("argv", "--role", role, "--run", "x", "--prompt", "p")
            self.assertEqual(r["program"], "claude", role)

    def test_planner_argv_must_be_a_list_of_strings(self):
        for bad in ('argv = []', 'argv = "agy"', 'argv = ["agy", 3]', 'argv = ["agy", ""]',
                    'argv = ["agy", "{prompt}", "{prompt}"]'):
            self.e.config('[planner]\n%s\n' % bad)
            code, _, err = self.e.hsk("argv", "--role", "planner", "--run", "x", "--prompt", "p")
            self.assertEqual(code, 2, bad)
            self.assertIn("[planner] argv", err)

    WORKER_AGY = '[workers]\nargv = ["agy", "--model", "gemini-4-carbon-high", "--prompt-interactive", "{prompt}"]\n'

    def test_worker_argv_validation_and_base_argv(self):
        sys.path.insert(0, SCRIPTS)
        import hsk
        import kitconfig
        unset = kitconfig.Config({})
        self.assertIsNone(unset.worker_argv())
        self.assertEqual(hsk.base_argv(unset, "worker", model="haiku", effort="low"),
                         (["claude", "--model", "haiku"], "low", None))
        with self.assertRaises(hsk.Fail):
            hsk.base_argv(unset, "worker")
        agy_argv = ["agy", "--model", "gemini-4-carbon-high", "--prompt-interactive", "{prompt}"]
        configured = kitconfig.Config({"workers": {"argv": agy_argv}})
        self.assertEqual(configured.worker_argv(), agy_argv)
        self.assertIsNot(configured.worker_argv(), agy_argv)
        # base_argv returns worker_argv unchanged without substituting the tier model or claude effort.
        self.assertEqual(hsk.base_argv(configured, "worker", model="haiku", effort="low"),
                         (agy_argv, None, None))
        self.assertEqual(hsk.base_argv(configured, "worker"), (agy_argv, None, None))
        with self.assertRaises(kitconfig.ConfigError):
            kitconfig.Config({"workers": "bad"}).worker_argv()
        for bad in ('argv = []', 'argv = "agy"', 'argv = ["agy", 3]', 'argv = ["agy", ""]',
                    'argv = ["agy", "{prompt}", "{prompt}"]'):
            self.e.config('[workers]\n%s\n' % bad)
            code, _, err = self.e.hsk("argv", "--role", "worker", "--run", "x", "--model", "haiku", "--prompt", "p")
            self.assertEqual(code, 2, bad)
            self.assertIn("[workers] argv", err)

    def test_worker_argv_runs_another_cli_without_claude_extras(self):
        self.e.config(self.WORKER_AGY + 'extra_args = ["--verbose"]\ncode_mode = true\n')
        code, r, err = self.e.hsk("argv", "--role", "worker", "--run", "x", "--model", "haiku", "--effort", "low",
                                  "--code-mode", "--settings", '{"advisorModel":"opus"}', "--prompt", "go")
        self.assertEqual(code, 0, err)
        a = r["argv"]
        prog = a.index("agy")
        self.assertEqual(a[prog:], ["agy", "--model", "gemini-4-carbon-high", "--prompt-interactive", "go"])
        # No tier model substitution and none of the Claude-only extras.
        self.assertNotIn("haiku", a)
        self.assertNotIn("--tools", a)
        self.assertNotIn("--effort", a)
        self.assertNotIn("--settings", a)
        self.assertNotIn("--session-id", a)
        self.assertNotIn("--verbose", a)
        self.assertFalse([x for x in a if x.startswith("CLAUDE_CODE_PROMPT_CACHE_TTL")])
        self.assertFalse([x for x in a if "CODE_MODE" in x])
        self.assertFalse([x for x in a if x.startswith("ENABLE_CLAUDEAI_MCP_SERVERS")])
        self.assertFalse([x for x in a if x.startswith("SLASH_COMMAND_TOOL_CHAR_BUDGET")])
        self.assertIn("HSK_ROLE=worker", a)
        self.assertEqual((r["program"], r["model"], r["effort"], r["session"], r["code_mode"]),
                         ("agy", "gemini-4-carbon-high", None, None, False))
        reg = self.e.registry("x")
        self.assertEqual((reg[-1]["role"], reg[-1]["program"], reg[-1]["model"]),
                         ("worker", "agy", "gemini-4-carbon-high"))
        for role in ("planner", "spec", "triage"):
            _, other, _ = self.e.hsk("argv", "--role", role, "--run", "x", "--prompt", "p")
            self.assertEqual(other["program"], "claude", role)

    def test_worker_claude_default_path_unchanged(self):
        self.e.config('[workers]\nextra_args = ["--verbose"]\n')
        code, r, err = self.e.hsk("argv", "--role", "worker", "--run", "x", "--model", "haiku", "--effort", "low",
                                  "--prompt", "go")
        self.assertEqual(code, 0, err)
        a = r["argv"]
        prog = a.index(os.path.join(self.e.bin, "claude"))
        self.assertEqual(a[prog + 1:prog + 3], ["--tools", "Bash,Read,Edit,Write,Glob,Grep,ToolSearch"])
        self.assertEqual(a[prog + 3:prog + 5], ["--model", "haiku"])
        self.assertEqual(a[a.index("--effort") + 1], "low")
        self.assertEqual(a[a.index("--session-id") + 1], r["session"])
        self.assertIn("CLAUDE_CODE_PROMPT_CACHE_TTL=5m", a)
        self.assertEqual(a[-2:], ["--verbose", "go"])

    def test_an_agent_opens_no_coordinator_window(self):
        env = {"HSK_ROLE": "spec", "HSK_COORDINATOR_SESSION": COORD, "CLAUDE_CODE_SESSION_ID": "agent-own"}
        self.e.hsk("argv", "--role", "spec-review", "--run", "x", "--round", "1", "--prompt", "p", env=env)
        reg = self.e.registry("x")
        self.assertEqual([x["role"] for x in reg], ["spec-review"])
        self.assertEqual(reg[0]["coordinator_session"], COORD)

    def test_print_forms(self):
        code, out, _ = self.e.hsk("argv", "--role", "triage", "--run", "x", "--prompt", "it's", "--print", "sh")
        self.assertEqual(code, 0)
        self.assertIn("'it'\"'\"'s'", out)


WRITE = "Bash,Read,Edit,Write,Glob,Grep,ToolSearch"
READ = "Bash,Read,Glob,Grep,ToolSearch"
ROLE_TOOLS = {"worker": WRITE, "spec": WRITE, "idea": WRITE, "planner": WRITE,
              "spec-review": READ, "plan-review": READ, "code-review": READ, "triage": READ}
ROLE_TTL = {"spec": "1h", "idea": "1h", "planner": "1h", "worker": "5m", "spec-review": "5m",
            "plan-review": "5m", "code-review": "5m", "triage": "5m"}


class ToolsAndCache(unittest.TestCase):
    """--tools per role, a cache lifetime per role, the lean coordinator."""

    def setUp(self):
        self.e = Env(self)

    def argv(self, role, *extra, code=0):
        args = ["argv", "--role", role, "--run", "x", "--prompt", "p"] + list(extra)
        if role == "worker" and "--model" not in extra:
            args += ["--model", "haiku"]
        c, r, err = self.e.hsk(*args)
        self.assertEqual(c, code, err)
        return r["argv"] if c == 0 else err

    def tools(self, argv):
        return argv[argv.index("--tools") + 1] if "--tools" in argv else None

    def test_every_role_has_its_default_list(self):
        sys.path.insert(0, SCRIPTS)
        import kitconfig
        self.assertEqual(set(ROLE_TOOLS), set(kitconfig.ROLES))
        for role, tools in ROLE_TOOLS.items():
            a = self.argv(role)
            self.assertEqual(self.tools(a), tools, role)
            self.assertEqual(a.count("--tools"), 1, role)
            # --tools takes values up to the next option: an option must follow its list, not the prompt.
            self.assertTrue(a[a.index("--tools") + 2].startswith("--"), role)
            self.assertEqual(a[-1], "p", role)
            for never in ("Agent", "AskUserQuestion", "Skill", "ScheduleWakeup", "Monitor"):
                self.assertNotIn(never, tools.split(","), role)
        import adapters
        self.assertIn("AskUserQuestion", adapters.ROLE_TOOLS["coordinator"])
        for role, tools in adapters.ROLE_TOOLS.items():
            if role != "coordinator":
                self.assertNotIn("AskUserQuestion", tools, role)

    def deny(self, argv):
        if "--settings" not in argv:
            return []
        self.assertEqual(argv.count("--settings"), 1)
        return json.loads(argv[argv.index("--settings") + 1]).get("permissions", {}).get("deny", [])

    def test_deny_rules_per_role(self):
        for role in ("spec-review", "plan-review", "code-review", "triage"):
            deny = self.deny(self.argv(role))
            for rule in ("git push *", "git -C * push", "git -C * push *", "gh pr merge *",
                         'python3 "$HSK" merge *', "python3 $HSK merge *",
                         "python3 %s merge *" % os.path.join(os.path.realpath(SCRIPTS), "hsk.py")):
                self.assertIn("Bash(%s)" % rule, deny, role)
        worker = self.deny(self.argv("worker"))
        for rule in ("gh pr merge *", 'python3 "$HSK" merge *', "python3 $HSK merge *",
                     "python3 %s merge *" % os.path.join(os.path.realpath(SCRIPTS), "hsk.py")):
            self.assertIn("Bash(%s)" % rule, worker, "worker")
        self.assertNotIn("Bash(git push *)", worker)  # a worker pushes its own task branch
        for role in ("spec", "idea", "planner"):
            self.assertEqual(self.deny(self.argv(role)), [], role)

    def test_deny_rules_do_not_depend_on_lean_and_keep_configured_ones(self):
        self.e.config('[lean]\nconnectors = true\n\n[review]\nargv = ["claude", "--model", "sonnet", "--settings", '
                      '\'{"permissions":{"allow":["Read"],"deny":["Bash(curl *)","Bash(gh pr merge *)"]}}\']\n')
        a = self.argv("code-review")
        deny = self.deny(a)
        self.assertEqual(deny[:2], ["Bash(curl *)", "Bash(gh pr merge *)"])
        self.assertEqual(deny.count("Bash(gh pr merge *)"), 1)
        self.assertIn("Bash(git push *)", deny)
        self.assertEqual(json.loads(a[a.index("--settings") + 1])["permissions"]["allow"], ["Read"])
        self.assertIn("Bash(gh pr merge *)", self.deny(self.argv("worker")))
        self.e.config('[review]\nargv = ["claude", "--settings", \'{"permissions":{"deny":"x"}}\']\n')
        self.assertIn("permissions.deny", self.argv("code-review", code=2))

    def test_other_clis_get_no_deny_rules(self):
        self.e.config('[review]\nargv = ["agent", "--model", "gpt-5.6-sol-medium"]\n')
        self.assertNotIn("--settings", self.argv("code-review"))

    def test_tools_config_replaces_a_list_or_turns_it_off(self):
        self.e.config('[lean.worker]\ntools = ["Bash", "Read", "Edit", "Write", "WebFetch"]\n\n'
                      '[lean.triage]\ntools = false\n')
        self.assertEqual(self.tools(self.argv("worker")), "Bash,Read,Edit,Write,WebFetch")
        self.assertIsNone(self.tools(self.argv("triage")))
        self.assertEqual(self.tools(self.argv("code-review")), READ)
        self.e.config('[lean]\ntools = false\n')
        for role in ROLE_TOOLS:
            self.assertIsNone(self.tools(self.argv(role)), role)
        self.e.config('[lean]\ntools = true\n')
        self.assertEqual(self.tools(self.argv("planner")), WRITE)

    def test_tools_config_is_validated(self):
        for bad in ('"Bash"', "[]", '["Bash,Read"]', '["Bash", 3]', '["Bash Read"]', '[""]'):
            self.e.config("[lean.spec]\ntools = %s\n" % bad)
            err = self.argv("spec", code=2)
            self.assertIn("tools", err, bad)
        self.e.config('[workers]\nextra_args = ["--tools", "Bash"]\n')
        self.assertIn("[lean.worker] tools", self.argv("worker", code=2))

    def test_tools_in_the_configured_argv_win(self):
        self.e.config('[review]\nargv = ["claude", "--model", "sonnet", "--tools", "Read"]\n')
        a = self.argv("plan-review")
        self.assertEqual(a.count("--tools"), 1)
        self.assertEqual(self.tools(a), "Read")

    def test_cursor_and_codex_argv_do_not_change(self):
        for argv in (["agent", "--model", "gpt-5.6-sol-medium"], ["codex", "--no-daemon"]):
            self.e.config("[review]\nargv = %s\n" % json.dumps(argv))
            a = self.argv("code-review", "--session", "s1")
            self.assertNotIn("--tools", a)
            self.assertFalse([x for x in a if x.startswith("CLAUDE_CODE_PROMPT_CACHE_TTL")], argv[0])
            prog = a.index(argv[0])
            self.assertEqual(a[prog:], argv + ["p"])

    def test_cache_lifetime_per_role_always_set(self):
        for role, ttl in ROLE_TTL.items():
            a = self.argv(role)
            self.assertEqual([x for x in a if x.startswith("CLAUDE_CODE_PROMPT_CACHE_TTL=")],
                             ["CLAUDE_CODE_PROMPT_CACHE_TTL=" + ttl], role)

    def test_cache_config_overrides_one_role_and_is_validated(self):
        self.e.config('[cache]\nworker = "1h"\nspec = "5m"\n')
        self.assertIn("CLAUDE_CODE_PROMPT_CACHE_TTL=1h", self.argv("worker"))
        self.assertIn("CLAUDE_CODE_PROMPT_CACHE_TTL=5m", self.argv("spec"))
        self.assertIn("CLAUDE_CODE_PROMPT_CACHE_TTL=1h", self.argv("planner"))
        self.assertIn("CLAUDE_CODE_PROMPT_CACHE_TTL=5m", self.argv("triage"))
        self.e.config('[cache]\nworker = "2h"\n')
        self.assertIn("[cache] worker", self.argv("worker", code=2))
        self.e.config('[cache]\nwrker = "1h"\n')
        self.assertIn("not a role", self.argv("spec", code=2))

    def test_resume_gets_the_same_lean_flags(self):
        sys.path.insert(0, SCRIPTS)
        import adapters
        import kitconfig
        cfg = kitconfig.Config({"lean": {"worker": {"tools": ["Bash", "Read", "WebFetch"]}}})
        base = ["claude", "--model", "haiku"]
        fresh, _ = adapters.build(base, "worker", "go", session="s1", effort="low", lean=cfg.lean("worker"))
        resumed, _ = adapters.build(base, "worker", "go on", resume="s1", effort="medium", lean=cfg.lean("worker"))
        self.assertEqual(resumed[resumed.index("--resume") + 1], "s1")
        self.assertEqual(self.tools(resumed), "Bash,Read,WebFetch")
        lean = [x for x in fresh if x.startswith("--") and x not in ("--session-id", "--effort")]
        self.assertEqual(lean, [x for x in resumed if x.startswith("--") and x not in ("--resume", "--effort")])

    def test_code_mode_worker_flags(self):
        a = self.argv("worker", "--code-mode")
        self.assertEqual(self.tools(a), WRITE + ",REPL")
        self.assertIn("CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1", a)
        self.assertEqual(a[a.index("--model") + 1], "claude-haiku-5-5")  # never the alias
        self.assertTrue(a[a.index("--tools") + 2].startswith("--"))
        self.assertEqual(a[-1], "p")
        plain = self.argv("worker")
        self.assertEqual(self.tools(plain), WRITE)
        self.assertFalse([x for x in plain if "CODE_MODE" in x])
        self.assertEqual(plain[plain.index("--model") + 1], "haiku")
        a = self.argv("worker", "--code-mode", "--model", "claude-sonnet-5-5")
        self.assertEqual(a[a.index("--model") + 1], "claude-sonnet-5-5")
        self.assertIn("Code Mode runs on", self.argv("worker", "--code-mode", "--model", "gpt-x", code=2))
        self.assertIn("workers only", self.argv("spec", "--code-mode", code=1))
        # A custom tool list gets REPL; no list (every tool) needs nothing.
        self.e.config('[lean.worker]\ntools = ["Bash", "Read"]\n')
        self.assertEqual(self.tools(self.argv("worker", "--code-mode")), "Bash,Read,REPL")
        self.e.config('[lean.worker]\ntools = false\n')
        self.assertIsNone(self.tools(self.argv("worker", "--code-mode")))

    def test_code_mode_resume_keeps_repl_and_env(self):
        sys.path.insert(0, SCRIPTS)
        import adapters
        import kitconfig
        cfg = kitconfig.Config({})
        base = ["claude", "--model", "sonnet"]
        fresh, info = adapters.build(base, "worker", "go", session="s1", lean=cfg.lean("worker"), code_mode=True)
        resumed, _ = adapters.build(base, "worker", "on", resume="s1", effort="high", lean=cfg.lean("worker"),
                                    code_mode=True)
        self.assertTrue(info["code_mode"])
        for a in (fresh, resumed):
            self.assertIn("CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1", a)
            self.assertTrue(self.tools(a).endswith(",REPL"))
            self.assertEqual(a[a.index("--model") + 1], "claude-sonnet-5-5")
        # A --tools in a configured argv still wins, with REPL added.
        a, _ = adapters.build(["claude", "--model=opus", "--tools", "Read"], "worker", "p", code_mode=True)
        self.assertEqual(self.tools(a), "Read,REPL")
        self.assertEqual(a[a.index("--model") + 1], "claude-opus-5-5")
        with self.assertRaises(adapters.AdapterError):
            adapters.build(["agent", "--model", "m"], "worker", "p", code_mode=True)

    def test_code_mode_config_and_consent(self):
        sys.path.insert(0, SCRIPTS)
        import kitconfig
        self.assertIs(kitconfig.Config({}).code_mode(), False)
        for v in (True, False, "task"):
            self.assertEqual(kitconfig.Config({"workers": {"code_mode": v}}).code_mode(), v)
        for bad in ("yes", 1, "on"):
            with self.assertRaises(kitconfig.ConfigError):
                kitconfig.Config({"workers": {"code_mode": bad}}).code_mode()
        d = self.e.claude
        env = {"CLAUDE_CONFIG_DIR": d}
        self.assertFalse(kitconfig.code_mode_accepted(env))
        write(os.path.join(d, ".claude.json"), '{"codeModeCaveatsAcceptedV1": "yes"}')
        self.assertFalse(kitconfig.code_mode_accepted(env))
        write(os.path.join(d, ".claude.json"), '{"codeModeCaveatsAcceptedV1": true}')
        self.assertTrue(kitconfig.code_mode_accepted(env))

    def coordinator(self, *extra, code=0):
        p = subprocess.run([sys.executable, HSK, "coordinator"] + list(extra), capture_output=True, text=True,
                           # A temp HOME: coordinator re-points the control room's link under it.
                           env=dict(self.e.env, HOME=self.e.root))
        self.assertEqual(p.returncode, code, p.stderr)
        return p.stdout.strip() if code == 0 else p.stderr

    def test_coordinator_line_defaults(self):
        self.assertEqual(self.coordinator(),
                         "CLAUDE_CODE_PROMPT_CACHE_TTL=1h ENABLE_CLAUDEAI_MCP_SERVERS=false claude "
                         "--tools Bash,Read,Write,Edit,AskUserQuestion --model haiku --effort low "
                         "--settings '{\"disableClaudeAiConnectors\":true}' --strict-mcp-config")
        self.assertNotIn("--disable-slash-commands", self.coordinator())
        self.assertNotIn("SLASH_COMMAND_TOOL_CHAR_BUDGET", self.coordinator())

    def test_coordinator_with_a_first_message_is_an_argv_to_run(self):
        argv = json.loads(self.coordinator("--prompt=/herdr-spec-kit:interview it's $HOME"))["argv"]
        self.assertEqual((argv[0], argv[-1]), ("env", "/herdr-spec-kit:interview it's $HOME"))
        self.assertIn("CLAUDE_CODE_PROMPT_CACHE_TTL=1h", argv)

    def test_coordinator_model_and_effort_from_config(self):
        self.e.config('[tiers.haiku]\nmodel = "claude-haiku-5-5"\n\n[coordinator]\nmodel = "sonnet"\neffort = "medium"\n')
        self.assertIn("--model sonnet --effort medium ", self.coordinator())
        self.assertIn("--model sonnet --effort high ", self.coordinator("--effort", "high"))
        self.e.config('[coordinator]\nmodel = "sonnet"\n')
        self.assertIn("--model sonnet --effort low ", self.coordinator())
        self.e.config('[coordinator]\neffort = "tiny"\n')
        self.assertIn("[coordinator] effort", self.coordinator(code=2))

    def test_coordinator_line_follows_config(self):
        # The config skill writes every [lean] key out: the coordinator's own defaults still hold.
        self.e.config('[tiers.haiku]\nmodel = "claude-haiku-5-5"\n\n[lean]\nconnectors = false\nskill_budget = 1500\n'
                      'exclude_dynamic = true\nstrict_mcp = false\n')
        line = self.coordinator("--effort", "medium")
        self.assertTrue(line.startswith("CLAUDE_CODE_PROMPT_CACHE_TTL=1h ENABLE_CLAUDEAI_MCP_SERVERS=false claude "
                                        "--tools Bash,Read,Write,Edit,AskUserQuestion --model claude-haiku-5-5 --effort medium "),
                        line)
        self.assertIn("--strict-mcp-config", line)
        self.assertNotIn("--exclude-dynamic", line)
        self.e.config('[cache]\nworker = "1h"\n\n[lean]\nconnectors = true\n\n[lean.coordinator]\n'
                      'tools = ["Bash", "Read", "Write", "Edit", "ToolSearch"]\nstrict_mcp = false\n')
        line = self.coordinator()
        self.assertEqual(line, "CLAUDE_CODE_PROMPT_CACHE_TTL=1h claude --tools Bash,Read,Write,Edit,ToolSearch "
                               "--model haiku --effort low")
        self.e.config('[lean.coordinator]\ntools = "Bash"\n')
        self.assertIn("tools", self.coordinator(code=2))


class CostPresets(unittest.TestCase):
    """`cost = lean | balanced | quality`: the table in skills/config/SKILL.md."""

    TABLE = {  # planner, spec, idea, triage, reviewer
        "lean": ("sonnet:medium", "sonnet:medium", "sonnet:medium", "haiku:medium", "sonnet:low"),
        "balanced": ("sonnet:high", "opus:medium", "sonnet:high", "haiku:medium", "sonnet:medium"),
        "quality": ("opus:high", "opus:high", "opus:high", "sonnet:medium", "opus:medium"),
    }

    def setUp(self):
        self.e = Env(self)

    def runs(self, role, code=0):
        c, r, err = self.e.hsk("argv", "--role", role, "--run", "x", "--prompt", "p")
        self.assertEqual(c, code, err)
        if code:
            return err
        a = r["argv"]
        return "%s:%s" % (a[a.index("--model") + 1], a[a.index("--effort") + 1])

    def test_each_preset_resolves(self):
        for cost, want in self.TABLE.items():
            self.e.config('cost = "%s"\n' % cost)
            got = tuple(self.runs(r) for r in ("planner", "spec", "idea", "triage", "spec-review"))
            self.assertEqual(got, want, cost)
            self.assertEqual(self.runs("plan-review"), want[-1], cost)
        self.e.config("")
        self.assertEqual(self.runs("spec"), "opus:medium")

    def test_the_skill_states_the_same_table(self):
        with open(os.path.join(SCRIPTS, "..", "..", "config", "SKILL.md"), encoding="utf-8") as f:
            skill = f.read()
        for cost, row in self.TABLE.items():
            self.assertIn("| `%s` | %s |" % (cost, " | ".join("`%s`" % c for c in row)), skill)

    def test_an_explicit_key_wins(self):
        self.e.config('cost = "quality"\n[planner]\neffort = "low"\n[review]\n'
                      'argv = ["claude", "--model", "haiku", "--effort", "low"]\n')
        self.assertEqual((self.runs("planner"), self.runs("spec"), self.runs("spec-review")),
                         ("opus:low", "opus:high", "haiku:low"))
        self.e.config('cost = "quality"\n[[review.rounds]]\nargv = ["claude", "--model", "sonnet", "--effort", "high"]\n')
        self.assertEqual((self.runs("spec-review"), self.runs("plan-review")), ("sonnet:high", "opus:medium"))

    def test_an_unknown_preset_is_refused(self):
        self.e.config('cost = "cheap"\n')
        self.assertIn("cost must be one of lean, balanced, quality", self.runs("spec", code=2))


class ReviewModels(unittest.TestCase):
    """[review.models] and [review.commands] (kitconfig.Config)."""

    def config(self, models=None, **review):
        import kitconfig
        self.k = kitconfig
        if models is not None:
            review["models"] = models
        return kitconfig.Config({"review": review})

    def bad(self, words, models=None, **review):
        cfg = self.config(models, **review)
        with self.assertRaises(self.k.ConfigError) as c:
            cfg.review_models()
        self.assertIn(words, str(c.exception))
        self.assertEqual(cfg.load_review_models(), ([], str(c.exception)))

    def test_models_are_listed_in_config_order(self):
        cfg = self.config({"claude": ["sonnet:low", "opus"], "agy": ["gemini-4-carbon-high"], "agent": ["m1"]})
        rows = [{"id": "claude/sonnet:low", "cli": "claude", "label": "sonnet:low"},
                {"id": "claude/opus", "cli": "claude", "label": "opus"},
                {"id": "agy/gemini-4-carbon-high", "cli": "agy", "label": "gemini-4-carbon-high"},
                {"id": "agent/m1", "cli": "agent", "label": "m1"}]
        self.assertEqual(cfg.review_models(), rows)
        self.assertEqual(cfg.load_review_models(), (rows, None))
        self.assertEqual(self.config().load_review_models(), ([], None))

    def test_the_built_in_commands_get_the_model(self):
        cfg = self.config({"claude": ["opus"], "agy": ["g:high"], "agent": ["m1"]})
        self.assertEqual(cfg.resolve_review_model("claude/opus"),
                         {"id": "claude/opus", "cli": "claude", "label": "opus", "model": "opus",
                          "effort": None, "argv": ["claude", "--model", "opus"]})
        agy = cfg.resolve_review_model("agy/g:high")
        self.assertEqual((agy["model"], agy["effort"], agy["argv"]),
                         ("g:high", None, ["agy", "--model", "g:high", "--prompt-interactive", "{prompt}"]))
        self.assertEqual(cfg.resolve_review_model("agent/m1")["argv"], ["agent", "--model", "m1"])
        with self.assertRaises(self.k.ConfigError):
            cfg.resolve_review_model("claude/sonnet")

    def test_a_claude_entry_takes_any_effort_also_with_its_command_overridden(self):
        models = {"claude": ["sonnet:%s" % e for e in ("low", "medium", "high", "xhigh", "max")]}
        for effort in ("low", "high", "xhigh", "max"):
            r = self.config(models).resolve_review_model("claude/sonnet:" + effort)
            self.assertEqual((r["model"], r["effort"], r["argv"]),
                             ("sonnet", effort, ["claude", "--model", "sonnet", "--effort", effort]))
        cfg = self.config(models, commands={"claude": ["/opt/claude", "--model={model}", "{prompt}"]})
        self.assertEqual(cfg.resolve_review_model("claude/sonnet:high")["argv"],
                         ["/opt/claude", "--model=sonnet", "{prompt}", "--effort", "high"])

    def test_another_cli_needs_a_command(self):
        models = {"codex": ["gpt:high"]}
        self.bad("codex", models)
        command = ["codex", "--no-daemon", "--model", "{model}", "{prompt}"]
        cfg = self.config(models, commands={"codex": command})
        self.assertEqual(cfg.resolve_review_model("codex/gpt:high")["argv"],
                         ["codex", "--no-daemon", "--model", "gpt:high", "{prompt}"])
        self.assertEqual(sorted(cfg.review_commands()), ["agent", "agy", "claude", "codex"])

    def test_bad_models_say_why(self):
        self.bad("[review.models] must be a table", ["sonnet"])
        self.bad("claude", {"claude": "sonnet"})
        self.bad("claude", {"claude": [""]})
        self.bad("claude", {"claude": [3]})
        self.bad("/", {"a/b": ["m"]}, commands={"a/b": ["x"]})
        self.bad("twice", {"claude": ["opus", "opus"]})
        for entry in ("sonnet:huge", "sonnet:", ":low"):
            self.bad(entry, {"claude": [entry]})

    def test_bad_commands_say_why(self):
        self.bad("[review.commands] must be a table", commands=["x"])
        for argv in ("x", [], [""], ["x", 1], ["x", "{prompt}", "{prompt}"], ["{model}"]):
            self.bad("codex", commands={"codex": argv})
        self.bad("CLI", commands={"": ["x"]})

    def test_a_config_that_cannot_be_read_is_a_message_too(self):
        import kitconfig
        self.assertEqual(kitconfig.Config({"review": "no"}).load_review_models(),
                         ([], "[review] must be a table"))

    def test_the_default_review_label_names_the_program_and_model(self):
        for argv, label in ((["/usr/bin/agy", "--model", "g1"], "agy g1"), (["claude", "--model=opus"], "claude opus"),
                            (["codex", "exec"], "codex"), (["codex", "--model"], "codex")):
            self.assertEqual(self.config(argv=argv).default_review_label(), label)
        self.assertEqual(self.config().default_review_label(), "claude sonnet")
        with self.assertRaises(self.k.ConfigError):
            self.config(argv="claude").default_review_label()


class Overrides(unittest.TestCase):
    """The brief's `Overrides:` string (kitconfig.parse_overrides)."""

    def parse(self, text):
        sys.path.insert(0, SCRIPTS)
        import kitconfig
        return kitconfig.parse_overrides(text)

    def rejects(self, text):
        sys.path.insert(0, SCRIPTS)
        import kitconfig
        with self.assertRaises(kitconfig.ConfigError) as c:
            kitconfig.parse_overrides(text)
        self.assertIn(text, str(c.exception))
        self.assertNotIn("\n", str(c.exception))

    def test_accepts(self):
        unset = (None, None)
        self.assertEqual(self.parse(""), {"spec": unset, "planner": unset, "idea": unset})
        low = (None, "low")
        self.assertEqual(self.parse("effort=low"), {"spec": low, "planner": low, "idea": low})
        self.assertEqual(self.parse("planner=sonnet:low spec=low"),
                         {"spec": low, "planner": ("sonnet", "low"), "idea": unset})
        self.assertEqual(self.parse("effort=low spec=opus"),
                         {"spec": ("opus", "low"), "planner": low, "idea": low})

    def test_precedence(self):
        self.assertEqual(self.parse("effort=low effort=high")["spec"], (None, "high"))
        self.assertEqual(self.parse("spec=max effort=low")["spec"], (None, "max"))
        self.assertEqual(self.parse("spec=opus spec=low")["spec"], (None, "low"))

    def test_rejects(self):
        self.rejects("foo=low")
        self.rejects("triage=low")
        self.rejects("spec=")
        self.rejects("spec=:low")
        self.rejects("spec=sonnet:")
        self.rejects("spec=sonnet:fast")
        self.rejects("effort=fast")
        self.rejects("low")


class ApproveCards(unittest.TestCase):
    """approve plan --tasks refuses, changing nothing, while a named check card is not approved."""

    def setUp(self):
        self.e = Env(self)
        self.kb = os.path.join(self.e.root, "kb")
        self.plan = os.path.join(self.e.root, "work", "plans", "p-plan.md")
        self.tasks = os.path.join(self.e.root, "work", "plans", "p-tasks.md")
        write(self.plan, "---\nstatus: draft\n---\n# Plan\n")
        self.env = {"HSK_CONFIG_JSON": json.dumps({"kb": {"dir": self.kb}})}

    def card(self, name, status):
        write(os.path.join(self.kb, "checks", name + ".md"),
              "---\ntype: check\nstatus: %s\nrun: %s.sh\n---\n1. step\n" % (status, name))

    def name_in_tasks(self, *verifies):
        write(self.tasks, "---\nstatus: draft\n---\n\n# Tasks\n\n" + "".join(
            "- [ ] [[p-briefs/T%d]] · T%d · repo . · tier haiku · gate pr · status pending · verify %s\n"
            % (n, n, v) for n, v in enumerate(verifies, 1)))

    def texts(self):
        res = []
        for path in (self.plan, self.tasks):
            with open(path) as f:
                res.append(f.read())
        return res

    def approve(self, *extra):
        return self.e.hsk("approve", "plan", self.plan, *extra, env=self.env)

    def assert_refused(self, *reasons):
        before = self.texts()
        code, _, err = self.approve("--tasks")
        self.assertEqual(code, 1, err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        for reason in reasons:
            self.assertIn(reason, err)
        self.assertEqual(self.texts(), before)
        self.assertFalse(os.path.exists(self.e.state))

    def test_lists_every_draft_retired_and_missing_card(self):
        self.card("a", "draft")
        self.card("b", "retired")
        self.card("ok", "approved")
        self.name_in_tasks("check:a x", "check:b", "check:ok", "check:gone")
        self.assert_refused("T1: card a is draft", "T2: card b is retired", "T4: card gone is missing")
        self.assertNotIn("T3", self.approve("--tasks")[2])

    def test_a_card_that_cannot_be_read_from_the_line_refuses(self):
        self.name_in_tasks("check:../x", "check:c 'open")
        self.assert_refused('T1: bad card name', "T2: bad verify check")

    def test_a_missing_tasks_file_refuses(self):
        code, _, err = self.approve("--tasks")
        self.assertEqual(code, 1, err)
        with open(self.plan) as f:
            self.assertIn("status: draft", f.read())

    def test_approved_cards_pass(self):
        self.card("ok", "approved")
        self.name_in_tasks("check:ok x", "cmd:true")
        code, out, err = self.approve("--tasks")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["approved"], [self.plan, self.tasks])
        self.assertEqual([t.count("status: approved") for t in self.texts()], [1, 1])

    def test_without_tasks_nothing_is_checked(self):
        self.name_in_tasks("check:gone")
        code, _, err = self.approve()
        self.assertEqual(code, 0, err)
        self.assertIn("status: draft", self.texts()[1])


class PlannerKb(unittest.TestCase):
    """The planner writes draft check cards into the KB, which is outside its folder: --add-dir."""

    def setUp(self):
        self.e = Env(self)
        self.kb = os.path.join(self.e.root, "kb")
        self.e.config('[kb]\ndir = "%s"\n' % self.kb)

    def argv(self, role, *extra):
        code, r, err = self.e.hsk("argv", "--role", role, "--run", "x", "--prompt", "Plan it", *extra)
        self.assertEqual(code, 0, err)
        return r["argv"]

    def assert_added(self, argv):
        i = argv.index("--add-dir")
        self.assertEqual(argv[i - 1], os.path.join(self.e.bin, "claude"))
        self.assertEqual(argv[i + 1], self.kb)
        self.assertTrue(argv[i + 2].startswith("-"), argv[i + 2])
        self.assertEqual(argv[-1], "Plan it")
        self.assertEqual(argv.count("--add-dir"), 1)
        self.assertTrue(os.path.isdir(os.path.join(self.kb, "checks")))

    def test_planner_may_write_the_kb(self):
        self.assert_added(self.argv("planner"))

    def test_without_a_tool_list_an_option_still_follows(self):
        self.e.config('[kb]\ndir = "%s"\n[lean.planner]\ntools = false\n' % self.kb)
        argv = self.argv("planner")
        self.assertNotIn("--tools", argv)
        self.assert_added(argv)

    def test_other_roles_are_unchanged(self):
        for role in ("spec", "plan-review", "worker", "triage"):
            extra = ["--model", "haiku"] if role == "worker" else []
            self.assertNotIn("--add-dir", self.argv(role, *extra), role)
        self.assertFalse(os.path.exists(self.kb))

    def test_another_cli_gets_nothing(self):
        self.e.config('[kb]\ndir = "%s"\n[planner]\nargv = ["agent", "--model", "gpt-5.6-sol-medium"]\n' % self.kb)
        self.assertNotIn("--add-dir", self.argv("planner"))


class Windows(unittest.TestCase):
    def setUp(self):
        self.e = Env(self)

    def test_window_moves_between_runs_and_closes_at_freeze(self):
        self.e.hsk("argv", "--role", "spec", "--run", "a", "--prompt", "p")
        self.e.hsk("argv", "--role", "planner", "--run", "a", "--prompt", "p")
        self.assertEqual([x["role"] for x in self.e.registry("a")], ["coordinator", "spec", "planner"])
        self.e.hsk("argv", "--role", "spec", "--run", "b", "--prompt", "p")
        a = self.e.registry("a")
        self.assertTrue(a[-1].get("close"))
        self.assertEqual(a[-1]["session"], COORD)
        self.e.hsk("cost", "b", "--freeze")
        self.assertTrue(self.e.registry("b")[-1].get("close"))

    def test_approve_closes_the_window_it_opens_in_the_same_second(self):
        # approve opens the window on the prefix and freeze closes it at once: both stamps are one
        # second, so the close must not sort before the open and leave the window open.
        spec = os.path.join(self.e.root, "specs", "HS-1-x-spec.md")
        write(spec, "---\nstatus: draft\n---\n# x\n")
        code, _, err = self.e.hsk("approve", "spec", spec)
        self.assertEqual(code, 0, err)
        recs = self.e.registry("HS-1-x")
        self.assertEqual(recs[0]["since"], recs[-1]["until"])  # the case under test: one second
        sys.path.insert(0, SCRIPTS)
        import ledger
        _, windows = ledger.sessions(recs)
        self.assertEqual([w["until"] for w in windows], [recs[-1]["until"]])

    def test_no_session_id_registers_unknown_once(self):
        env = {"CLAUDE_CODE_SESSION_ID": None}
        self.e.hsk("argv", "--role", "spec", "--run", "a", "--prompt", "p", env=env)
        self.e.hsk("argv", "--role", "planner", "--run", "a", "--prompt", "p", env=env)
        coords = [x for x in self.e.registry("a") if x["role"] == "coordinator"]
        self.assertEqual(len(coords), 1)
        self.assertEqual(coords[0]["program"], "unknown")
        _, out, _ = self.e.hsk("cost", "a")
        self.assertTrue(out["roles"][0].get("unmeasured"))


class Cost(unittest.TestCase):
    def setUp(self):
        self.e = Env(self)

    def start(self, role, key="a", **kw):
        args = ["argv", "--role", role, "--run", key, "--prompt", "p"]
        for k, v in kw.items():
            args += ["--" + k, str(v)]
        code, r, err = self.e.hsk(*args)
        self.assertEqual(code, 0, err)
        return r["session"]

    def test_roles_subagents_clear_chain_windows_and_dedup(self):
        spec = self.start("spec")
        self.e.transcript(spec, [entry("s1", "2026-12-08T10:00:00Z"), entry("s2", "2026-12-08T10:01:00Z")])
        self.e.transcript(spec, [entry("s3", "2026-12-08T10:02:00Z", w5=50, w1=0)], sub="agent-1")
        nxt = "d0000000-0000-0000-0000-000000000000"
        derived = json.dumps({"type": "derived-from", "sessions": [{"id": spec, "via": "clear"}]})
        self.e.transcript(nxt, [derived, entry("s4", "2026-12-08T10:03:00Z"), entry("s1", "2026-12-08T10:00:00Z")])
        # The coordinator: requests before its window are not this run's.
        reg = self.e.registry("a")
        since = reg[0]["since"]
        self.e.transcript(COORD, [entry("c0", "2000-01-01T00:00:00Z"), entry("c1", "2099-01-01T00:00:00Z")])
        rev = self.start("plan-review")
        self.e.config('[review]\nargv = ["agent", "--model", "m-medium"]\n')
        self.start("code-review", effort="low", task="T1")
        code, out, err = self.e.hsk("cost", "a")
        self.assertEqual(code, 0, err)
        roles = {r["role"]: r for r in out["roles"]}
        self.assertEqual(roles["spec"]["requests"], 4)
        self.assertEqual(roles["spec"]["cache_write_5m"], 50)
        self.assertEqual(roles["spec"]["cache_write_1h"], 300)
        self.assertEqual(roles["coordinator"]["requests"], 1)
        self.assertEqual(roles["plan-review"]["requests"], 0)
        self.assertEqual(out["unpriced"], [{"role": "code-review", "program": "agent", "model": "m-low",
                                            "round": None, "task": "T1", "billed_by": "Cursor"}])
        self.assertEqual(out["billing"], "subscription")  # the login's: no API key in this environment
        per = (1000 * 2 * 0.05 + 100 * 2 * 2 + 10 * 10) / 1e6
        self.assertAlmostEqual(roles["spec"]["dollars"], round(3 * per + (1000 * 2 * 0.05 + 50 * 2 * 1.25 + 100) / 1e6, 4), 4)
        self.assertTrue(since)
        self.assertIsNotNone(rev)
        code, txt, _ = self.e.hsk("cost", "a", "--text")
        self.assertIn("at API list price", txt)
        self.assertIn("+ code-review on agent (m-low), billed by Cursor", txt)

    def test_the_5_6_models_have_their_own_rates(self):
        spec = self.start("spec")
        self.e.transcript(spec, [entry("s1", "2026-12-23T10:00:00Z", model="claude-sonnet-5-6"),
                                 entry("o1", "2026-12-23T10:01:00Z", model="claude-opus-5-6")])
        code, out, err = self.e.hsk("cost", "a")
        self.assertEqual(code, 0, err)
        role = {r["role"]: r for r in out["roles"]}["spec"]
        # entry(): 1000 read, 100 written for an hour, 10 out
        sonnet = (1000 * 2 * 0.05 + 100 * 2 * 2 + 10 * 10) / 1e6
        opus = (1000 * 4 * 0.05 + 100 * 4 * 2 + 10 * 20) / 1e6
        self.assertAlmostEqual(role["dollars"], sonnet + opus, 4)
        self.assertEqual((role.get("unpriced_models") or [], out["unpriced"]), ([], []))

    def test_code_mode_inner_calls_are_not_requests(self):
        w = self.start("worker", model="haiku")
        synthetic = json.loads(entry("s1", "2026-12-08T10:00:01Z", out=0, model="<synthetic>", read=0, w1=0))
        no_rid = dict(synthetic)
        del no_rid["requestId"]
        synthetic["requestId"] = "x1"
        self.e.transcript(w, [entry("s1", "2026-12-08T10:00:00Z", model="claude-haiku-5-5"), json.dumps(synthetic),
                              json.dumps(no_rid), entry("s2", "2026-12-08T10:00:02Z", model="claude-haiku-5-5")])
        code, out, err = self.e.hsk("cost", "a")
        self.assertEqual(code, 0, err)
        roles = {r["role"]: r for r in out["roles"]}
        self.assertEqual(roles["worker"]["requests"], 2)

    def test_short_name_linked_to_prefix(self):
        s = self.start("spec", key="short")
        self.e.transcript(s, [entry("s1", "2026-12-08T10:00:00Z")])
        p = self.start("planner", key="HS-1-short")
        self.e.transcript(p, [entry("p1", "2026-12-08T11:00:00Z")])
        self.assertEqual(self.e.hsk("link", "short", "HS-1-short")[0], 0)
        _, out, _ = self.e.hsk("cost", "HS-1-short")
        self.assertEqual({r["role"] for r in out["roles"]}, {"coordinator", "spec", "planner"})

    def test_session_view_across_runs(self):
        a = self.start("spec", key="a")
        b = self.start("spec", key="b")
        self.e.transcript(a, [entry("1", "2026-12-08T10:00:00Z")])
        self.e.transcript(b, [entry("2", "2026-12-08T10:00:00Z")])
        other = self.e.hsk("argv", "--role", "spec", "--run", "c", "--prompt", "p",
                           env={"CLAUDE_CODE_SESSION_ID": "other"})[1]["session"]
        self.e.transcript(other, [entry("3", "2026-12-08T10:00:00Z")])
        _, out, _ = self.e.hsk("cost", "--session", COORD)
        self.assertEqual(out["runs"], ["a", "b"])
        spec = [r for r in out["roles"] if r["role"] == "spec"][0]
        self.assertEqual((spec["sessions"], spec["requests"]), (2, 2))

    def test_freeze_writes_cost_json_and_ledger_lines_once_and_survives_deletion(self):
        s = self.start("planner")
        self.e.transcript(s, [entry("p1", "2026-12-08T10:00:00Z")])
        code, out, err = self.e.hsk("cost", "a", "--freeze", "--phase", "plan")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["ledger_lines"], 2)  # the planner and the coordinator window
        self.assertEqual(self.e.hsk("cost", "a", "--freeze")[1]["ledger_lines"], 0)
        with open(os.path.join(self.e.state, "herdr-spec-kit", "ledger.jsonl")) as f:
            lines = [json.loads(x) for x in f.read().splitlines()]
        planner = [x for x in lines if x["role"] == "planner"][0]
        self.assertEqual((planner["run"], planner["phase"], planner["billing"], planner["requests"]), ("a", "plan", "subscription", 1))
        self.assertTrue(os.path.exists(os.path.join(self.e.state, "herdr-spec-kit", "runs", "a", "cost.json")))
        os.unlink(os.path.join(self.e.project, s + ".jsonl"))
        _, out, _ = self.e.hsk("cost", "a")
        self.assertEqual([r for r in out["roles"] if r["role"] == "planner"][0]["requests"], 1)

    def test_missing_transcript_is_not_measured_not_zero(self):
        s = self.start("spec")
        p = self.start("planner")
        self.e.transcript(p, [entry("p1", "2026-12-08T10:00:00Z")])
        code, out, err = self.e.hsk("cost", "a")
        self.assertEqual(code, 0, err)
        spec = [r for r in out["roles"] if r["role"] == "spec"][0]
        self.assertEqual((spec["unmeasured"], spec["requests"]), (1, 0))
        self.assertGreaterEqual(out["unmeasured"], 1)
        self.e.hsk("cost", "a", "--freeze")
        with open(os.path.join(self.e.state, "herdr-spec-kit", "ledger.jsonl")) as f:
            line = [x for x in map(json.loads, f.read().splitlines()) if x["session"] == s][0]
        self.assertIsNone(line["dollars"])
        self.assertIn("not measured", self.e.hsk("cost", "a", "--text")[1])

    def test_failed_start_has_no_line(self):
        s = self.start("spec")
        sys.path.insert(0, SCRIPTS)
        old = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self.e.state
        try:
            import ledger
            ledger.update("a", s, failed=True)
        finally:
            os.environ["XDG_STATE_HOME"] = old or ""
        _, out, _ = self.e.hsk("cost", "a")
        self.assertNotIn("spec", [r["role"] for r in out["roles"]])

    def test_coordinator_window_follows_clear(self):
        self.start("spec")
        nxt = "d0000000-0000-0000-0000-00000000000c"
        self.e.transcript(COORD, [entry("c1", "2099-01-01T00:00:00Z")])
        derived = json.dumps({"type": "derived-from", "sessions": [{"id": COORD, "via": "clear"}]})
        self.e.transcript(nxt, [derived, entry("c2", "2099-01-01T00:01:00Z")])
        _, out, _ = self.e.hsk("cost", "a")
        coord = [r for r in out["roles"] if r["role"] == "coordinator"][0]
        self.assertEqual(coord["requests"], 2)

    def test_windows_in_time_order_across_linked_files(self):
        runs = os.path.join(self.e.state, "herdr-spec-kit", "runs")
        rec = lambda **k: json.dumps(dict({"role": "coordinator", "session": COORD, "program": "claude"}, **k))
        write(os.path.join(runs, "short", "sessions.jsonl"),
              rec(since="2026-12-08T10:00:00Z", seq=1) + "\n" + rec(until="2026-12-08T11:00:00Z", close=True, seq=2)
              + "\n")
        write(os.path.join(runs, "short", "link"), "HS-1\n")
        write(os.path.join(runs, "HS-1", "sessions.jsonl"), rec(since="2026-12-08T11:00:00Z", seq=3) + "\n")
        self.e.transcript(COORD, [entry("c1", "2026-12-08T10:30:00Z"), entry("c2", "2026-12-08T11:30:00Z")])
        _, out, _ = self.e.hsk("cost", "HS-1")
        self.assertEqual([r["requests"] for r in out["roles"] if r["role"] == "coordinator"], [2])

    def test_waits_over_five_minutes_per_role(self):
        spec = self.start("spec")
        user = lambda ts: json.dumps({"type": "user", "timestamp": ts, "message": {"role": "user", "content": "x"}})
        # Sent at 10:00:00, 10:01:00 (answer time after it is not waiting), 10:09:00 (an 8-minute wait,
        # which wrote 900 again) and 10:10:00. Two entries of one request count once.
        self.e.transcript(spec, [user("2026-12-08T10:00:00Z"), entry("s1", "2026-12-08T10:00:30Z"),
                                 user("2026-12-08T10:01:00Z"), entry("s2", "2026-12-08T10:04:00Z"),
                                 entry("s2", "2026-12-08T10:04:10Z"),
                                 user("2026-12-08T10:09:00Z"), entry("s3", "2026-12-08T10:09:20Z", w5=0, w1=900),
                                 entry("s4", "2026-12-08T10:10:00Z", w1=5)])
        worker = self.start("worker", task="T1", model="sonnet")
        self.e.transcript(worker, [entry("w1", "2026-12-08T11:00:00Z"), entry("w2", "2026-12-08T11:02:00Z")])
        code, out, err = self.e.hsk("cost", "a")
        self.assertEqual(code, 0, err)
        roles = {r["role"]: r for r in out["roles"]}
        self.assertEqual((roles["spec"]["long_waits"], roles["spec"]["rewritten_after_wait"],
                          roles["spec"]["longest_wait_s"]), (1, 900, 480))
        self.assertEqual((roles["worker"]["long_waits"], roles["worker"]["rewritten_after_wait"],
                          roles["worker"]["longest_wait_s"]), (0, 0, 120))
        text = self.e.hsk("cost", "a", "--text")[1]
        self.assertIn("waits over 5 min 1 (900 written after), longest 8.0 min", text)
        self.assertIn("waits over 5 min 0 (0 written after), longest 2.0 min", text)
        self.e.hsk("cost", "a", "--freeze")
        with open(os.path.join(self.e.state, "herdr-spec-kit", "ledger.jsonl")) as f:
            line = [json.loads(x) for x in f.read().splitlines() if '"spec"' in x][0]
        self.assertEqual((line["long_waits"], line["rewritten_after_wait"], line["longest_wait_s"]), (1, 900, 480))

    def test_billing_mode_and_bad_key(self):
        self.e.config('[ledger]\nbilling = "subscription"\n')
        _, out, _ = self.e.hsk("cost", "a")
        self.assertEqual(out["billing"], "subscription")
        self.assertIn("notional", self.e.hsk("cost", "a", "--text")[1])
        self.e.config('[ledger]\nbilling = "free"\n')
        self.assertEqual(self.e.hsk("cost", "a")[0], 2)
        self.e.config("")
        self.assertEqual(self.e.hsk("cost", "../x")[0], 1)


if __name__ == "__main__":
    unittest.main()


class LoginBilling(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, SCRIPTS)
        import kitconfig
        self.k = kitconfig
        self.root = tempfile.mkdtemp(prefix="hsk-bill-")
        self.addCleanup(shutil.rmtree, self.root)
        self.home = os.path.join(self.root, "claude")
        self.cwd = os.path.join(self.root, "repo")
        os.makedirs(self.cwd)
        self.addCleanup(setattr, kitconfig, "MANAGED_SETTINGS", kitconfig.MANAGED_SETTINGS)
        kitconfig.MANAGED_SETTINGS = (os.path.join(self.root, "managed.json"),)

    def bill(self, **env):
        return self.k.login_billing(env=dict(env, CLAUDE_CONFIG_DIR=self.home), cwd=self.cwd)

    def test_subscription_without_signs(self):
        self.assertEqual(self.bill(), "subscription")
        self.assertEqual(self.bill(CLAUDE_CODE_USE_BEDROCK="0", ANTHROPIC_API_KEY=""), "subscription")

    def test_api_key_gateway_token_and_cloud_providers(self):
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                  "CLAUDE_CODE_USE_FOUNDRY"):
            self.assertEqual(self.bill(**{k: "1"}), "api", k)

    def test_settings_files_and_console_login(self):
        cases = [(os.path.join(self.home, "settings.json"), {"apiKeyHelper": "~/bin/key"}),
                 (os.path.join(self.cwd, ".claude", "settings.local.json"), {"env": {"CLAUDE_CODE_USE_VERTEX": "1"}}),
                 (os.path.join(self.root, "managed.json"), {"env": {"ANTHROPIC_API_KEY": "sk"}}),
                 (os.path.join(self.home, ".claude.json"), {"primaryApiKey": "sk"})]
        for path, data in cases:
            write(path, json.dumps(data))
            self.assertEqual(self.bill(), "api", path)
            os.unlink(path)
        write(os.path.join(self.home, "settings.json"), json.dumps({"env": {"OTHER": "1"}}))
        self.assertEqual(self.bill(), "subscription")

    def test_config_wins(self):
        c = self.k.Config({"ledger": {"billing": "cursor"}})
        self.assertEqual(c.billing(), "cursor")
