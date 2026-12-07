import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "skills", "run", "scripts", "statusline.py")

# FULL follows the status-line documentation. LIVE is a real payload captured from a Haiku worker on
# Claude Code 2.1.337 (T29), trimmed: it confirms `effort.level`, `fast_mode` and `prompt_cache.warm`.
FULL = {
    "session_id": "abc-123",
    "model": {"id": "claude-sonnet-5-5", "display_name": "Sonnet 5.5"},
    "effort": {"level": "medium"},
    "cost": {"total_cost_usd": 1.2345},
    "context_window": {
        "total_input_tokens": 50000,
        "used_percentage": 25.2,
        "current_usage": {"input_tokens": 10, "cache_creation_input_tokens": 5, "cache_read_input_tokens": 900},
    },
}


LIVE = {
    "session_id": "4ff4eb17-5150-42a6-b00a-d93efd934dcb",
    "effort": {"level": "medium"},
    "model": {"id": "claude-haiku-5-5", "display_name": "Haiku 5.5"},
    "cost": {"total_cost_usd": 0.015135200000000003},
    "context_window": {
        "total_input_tokens": 64310,
        "current_usage": {"input_tokens": 2, "cache_creation_input_tokens": 754, "cache_read_input_tokens": 63554},
        "used_percentage": 16,
    },
    "prompt_cache": {"warm": True, "ttl": "1h", "misses": 0},
    "fast_mode": False,
}


def run(payload, state):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    env = dict(os.environ, XDG_STATE_HOME=state)
    p = subprocess.run([sys.executable, SCRIPT], input=text, capture_output=True, text=True, env=env)
    return p.returncode, p.stdout


class StatusLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def session_file(self, sid="abc-123"):
        return os.path.join(self.state, "herdr-spec-kit", "sessions", sid + ".json")

    def test_full(self):
        code, out = run(FULL, self.state)
        self.assertEqual(code, 0)
        self.assertEqual(out, "Sonnet 5.5:medium · $1.23 · ctx 25% · cache warm\n")
        with open(self.session_file()) as fh:
            rec = json.load(fh)
        self.assertEqual(set(rec), {"model", "effort", "cost", "context_pct", "context_tokens", "cache", "fast", "updated"})
        self.assertEqual(rec["cache"], "warm")
        self.assertEqual(rec["context_tokens"], 50000)
        self.assertIs(rec["fast"], False)
        self.assertRegex(rec["updated"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_live_payload(self):
        code, out = run(LIVE, self.state)
        self.assertEqual((code, out), (0, "Haiku 5.5:medium · $0.02 · ctx 16% · cache warm\n"))
        fast = dict(LIVE, fast_mode=True)
        self.assertEqual(run(fast, self.state)[1], "Haiku 5.5:medium · $0.02 · ctx 16% · cache warm · FAST\n")

    def test_prompt_cache_field_wins(self):
        cold = dict(LIVE, prompt_cache={"warm": False})
        self.assertIn("cache cold", run(cold, self.state)[1])

    def test_bad_json(self):
        for text in ("not json", "", "[1]"):
            code, out = run(text, self.state)
            self.assertEqual((code, out), (0, "?\n"))

    def test_empty_object(self):
        code, out = run({}, self.state)
        self.assertEqual(code, 0)
        self.assertEqual(out, "?:? · ? · ctx ? · cache ?\n")
        self.assertFalse(os.path.exists(self.session_file()))

    def test_fast(self):
        code, out = run(dict(FULL, fast_mode=True), self.state)
        self.assertTrue(out.strip().endswith(" · FAST"))

    def test_cold(self):
        p = json.loads(json.dumps(FULL))
        p["context_window"]["current_usage"]["cache_read_input_tokens"] = 0
        self.assertIn("cache cold", run(p, self.state)[1])

    def test_haiku_over_80k(self):
        p = json.loads(json.dumps(FULL))
        p["model"] = {"id": "claude-haiku-5-5", "display_name": "Haiku 5.5"}
        p["context_window"]["total_input_tokens"] = 90000
        self.assertTrue(run(p, self.state)[1].strip().endswith(" · >80k"))

    def test_sonnet_over_80k_no_flag(self):
        p = json.loads(json.dumps(FULL))
        p["context_window"]["total_input_tokens"] = 90000
        self.assertNotIn(">80k", run(p, self.state)[1])

    def test_missing_session_id(self):
        p = {k: v for k, v in FULL.items() if k != "session_id"}
        code, out = run(p, self.state)
        self.assertEqual(code, 0)
        self.assertIn("Sonnet 5.5", out)
        self.assertFalse(os.path.exists(os.path.join(self.state, "herdr-spec-kit")))

    def test_write_error_still_prints(self):
        blocker = os.path.join(self.state, "file")
        with open(blocker, "w") as fh:
            fh.write("x")
        code, out = run(FULL, blocker)
        self.assertEqual(code, 0)
        self.assertIn("Sonnet 5.5", out)


if __name__ == "__main__":
    unittest.main()
