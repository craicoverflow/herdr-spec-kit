"""Tests for a worker's result per acceptance criterion: hsk finish --criteria, and criteria in hsk report."""

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "skills", "run", "scripts"))
import criteria  # noqa: E402
import test_hsk_run  # noqa: E402  (the module, so its tests are not collected again here)
from test_hsk import write  # noqa: E402

LINE = "repo . · tier haiku · effort low · gate cmd:true · status running · attempts haiku:low"
DONE = test_hsk_run.DONE.format(n=1)
SECTION = "\n## Acceptance criteria\n- [ ] An older brief still reports\n- [ ] The pane shows\n  the verdicts\n\n## Verification\n- [ ] `make test`: passes\n"
OLD, PANE = "An older brief still reports", "The pane shows the verdicts"


class Parse(unittest.TestCase):
    def test_the_items_of_the_section_only(self):
        self.assertEqual(criteria.parse("# T1: x\n- [ ] no\n" + SECTION), [OLD, PANE])

    def test_no_section_is_none_and_an_empty_one_is_not(self):
        self.assertIsNone(criteria.parse("# T1: x\n\n## Scope\n- a\n"))
        self.assertEqual(criteria.parse("## Acceptance criteria\n\n## Scope\n- a\n"), [])

    def test_ticked_plain_numbered_and_nested_items(self):
        text = "## Acceptance criteria\n- [x] a\n* b\n1. c\n   - [ ] part of c\n### More\n- [ ] d\n"
        self.assertEqual(criteria.parse(text), ["a", "b", "c - [ ] part of c", "d"])

    def test_a_section_inside_a_code_fence_is_not_one(self):
        self.assertIsNone(criteria.parse("```\n## Acceptance criteria\n- [ ] a\n```\n"))
        self.assertEqual(criteria.parse("## Acceptance criteria\n- [ ] a\n```\n## x\n- [ ] no\n```\n- [ ] b\n"), ["a", "b"])


class Finish(unittest.TestCase):
    setUp = test_hsk_run.Run.setUp
    rules = test_hsk_run.Run.rules
    tasksfile = test_hsk_run.Run.tasksfile
    hsk = test_hsk_run.Run.hsk

    def start(self, section=SECTION, line=LINE):
        self.tasksfile([line])
        self.brief = os.path.join(self.plans, "p-briefs", "T1.md")
        with open(self.brief, encoding="utf-8") as f:
            self.base = f.read()
        write(self.brief, self.base + section)
        self.source = os.path.join(self.handoffs, "T1-results.json")

    def finish(self, data, *extra, status="done", ok=True):
        write(self.source, data if isinstance(data, str) else json.dumps(data))
        text = DONE.replace("** done", "** " + status)
        code, _, err = self.e.hsk("finish", self.tasks, "T1", "--status", status, "--criteria", self.source, *extra,
                                  stdin=text)
        self.assertEqual(code, 0 if ok else 1, err)
        return err

    def reported(self):
        got = self.hsk("report", self.tasks)["tasks"][0]["criteria"]
        return None if got is None else [(c["text"], c["result"], c["evidence"]) for c in got]

    def test_results_are_stored_and_reported(self):
        self.start()
        self.assertEqual(self.reported(), [(OLD, "not_checked", None), (PANE, "not_checked", None)])
        self.finish([{"n": 1, "result": "pass", "evidence": "test_old_brief\n passes"},
                     {"n": 2, "result": "not_checked", "evidence": "needs the live app"}])
        self.assertEqual(self.reported(), [(OLD, "pass", "test_old_brief passes"),
                                           (PANE, "not_checked", "needs the live app")])

    def test_a_criterion_left_out_is_not_checked(self):
        self.start()
        self.finish([{"n": 2, "result": "fail", "evidence": "blank"}], status="blocked")
        self.assertEqual(self.reported(), [(OLD, "not_checked", None), (PANE, "fail", "blank")])

    def test_a_fail_does_not_refuse_done(self):
        self.start()
        self.finish([{"n": 1, "result": "fail", "evidence": "x"}])

    def test_no_section_is_null(self):
        self.start(section="")
        self.assertIsNone(self.reported())
        self.assertIn("no '## Acceptance criteria'", self.finish([], ok=False))

    def test_finish_without_criteria_works_as_before(self):
        self.start()
        self.hsk("finish", self.tasks, "T1", "--status", "done", stdin=DONE)
        self.assertEqual([r for _, r, _ in self.reported()], ["not_checked", "not_checked"])

    def test_bad_results_are_refused_and_nothing_is_reported(self):
        self.start()
        for data, why in (([{"n": 3, "result": "pass"}], "criteria 1 to 2"), ([{"n": True, "result": "pass"}], "n is True"),
                          ([{"n": 1, "result": "ok"}], "not one of"), ({"n": 1}, "JSON list"), ("nope", "not JSON"),
                          ([{"n": 1, "result": "pass"}] * 2, "twice"), ([1], "not an object"),
                          ([{"n": 1, "result": "pass", "evidence": "x" * 501}], "at most 500"),
                          ([{"n": 1, "result": "pass", "evidence": 5}], "must be text")):
            self.assertIn(why, self.finish(data, ok=False))
        self.assertFalse(os.path.exists(os.path.join(self.handoffs, "T1.md")))
        self.assertFalse(os.path.exists(os.path.join(self.handoffs, ".T1.report")))
        self.assertFalse(os.path.exists(os.path.join(self.handoffs, ".T1.criteria.json")))
        code, _, err = self.e.hsk("finish", self.tasks, "T1", "--gate", "pass", "--criteria", self.source, stdin="x")
        self.assertEqual((code, "goes with --status" in err), (1, True))

    def test_a_new_attempt_resets_the_results(self):
        self.start()
        self.finish([{"n": 1, "result": "pass", "evidence": "x"}])
        with open(self.tasks, encoding="utf-8") as f:
            text = f.read()
        write(self.tasks, text.replace("attempts haiku:low", "attempts haiku:low>haiku:medium"))
        self.assertEqual(self.reported()[0], (OLD, "not_checked", None))

    def test_edited_text_loses_its_result_and_moved_text_keeps_it(self):
        self.start()
        self.finish([{"n": 1, "result": "pass", "evidence": "x"}, {"n": 2, "result": "pass", "evidence": "y"}])
        write(self.brief, self.base + "\n## Acceptance criteria\n- [ ] The pane shows the verdicts\n- [ ] Edited\n")
        self.assertEqual(self.reported(), [(PANE, "pass", "y"), ("Edited", "not_checked", None)])

    def test_a_broken_results_file_reads_as_not_checked(self):
        self.start()
        for text in ("{", "[]", '{"attempt": 1, "results": [3]}', '{"attempt": 1}'):
            write(os.path.join(self.handoffs, ".T1.criteria.json"), text)
            self.assertEqual([r for _, r, _ in self.reported()], ["not_checked", "not_checked"])


if __name__ == "__main__":
    unittest.main()
