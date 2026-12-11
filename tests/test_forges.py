"""Tests for skills/run/scripts/forges.py against a fake gh (tests/fake_gh.py). No network.

Run from the repo root: python3 -m unittest discover -s tests -v
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TESTS)
sys.path.insert(0, os.path.join(os.path.dirname(TESTS), "skills", "run", "scripts"))
import fake_gh  # noqa: E402
import forges  # noqa: E402

FAKE = os.path.join(TESTS, "fake_gh.py")
URL = "https://github.com/owner/repo/pull/7"
REPO = "https://github.com/owner/repo"


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="forges-test-")
        self.addCleanup(shutil.rmtree, self.root)
        bindir = os.path.join(self.root, "bin")
        os.makedirs(bindir)
        os.chmod(FAKE, 0o755)
        os.symlink(FAKE, os.path.join(bindir, "gh"))
        self.fake = os.path.join(self.root, "fake.json")
        patcher = mock.patch.dict(os.environ, {"FAKE_GH_STATE": self.fake,
                                               "PATH": bindir + os.pathsep + os.environ.get("PATH", "")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.set({})
        self.gh = forges.GitHub()

    def set(self, state):
        with open(self.fake, "w") as f:
            json.dump(state, f)

    def state(self):
        with open(self.fake) as f:
            return json.load(f)

    def change(self, **kv):
        s = self.state()
        s.update(kv)
        self.set(s)

    def calls(self):
        return self.state().get("log", [])


class Snapshot(Base):
    def test_normalizes_checks_reviews_and_queue(self):
        p = fake_gh.pr(URL, reviewDecision="APPROVED", mergeCommit=None, isMergeQueueEnabled=True,
                       mergeQueueEntry={"state": "AWAITING_CHECKS", "position": 2, "estimatedTimeToMerge": 600},
                       latestReviews=[fake_gh.review("alice"), fake_gh.review("helper", "COMMENTED", bot=True),
                                      {"state": "COMMENTED", "author": {"login": "lint[bot]", "__typename": "User"}}],
                       contexts=[fake_gh.check_run("build", required=True,
                                                   url="https://github.com/owner/repo/actions/runs/55/job/9"),
                                 fake_gh.status_context("ci/ext", state="PENDING")])
        self.set({"prs": {URL: p}})
        snap = self.gh.pr(URL)
        self.assertEqual(snap["id"], "PR_7")
        self.assertEqual(snap["number"], 7)
        self.assertEqual(snap["state"], "OPEN")
        self.assertEqual(snap["head_sha"], "a" * 40)
        self.assertEqual((snap["head_ref"], snap["base_ref"]), ("feature", "main"))
        self.assertEqual((snap["mergeable"], snap["merge_state"]), ("MERGEABLE", "CLEAN"))
        self.assertIsNone(snap["merge_sha"])
        self.assertEqual(snap["review_decision"], "APPROVED")
        self.assertEqual(snap["reviews"], [
            {"login": "alice", "state": "APPROVED", "bot": False, "commit": None, "body": "", "url": None},
            {"login": "helper", "state": "COMMENTED", "bot": True, "commit": None, "body": "", "url": None},
            {"login": "lint[bot]", "state": "COMMENTED", "bot": True, "commit": None, "body": "", "url": None}])
        self.assertEqual(snap["all_reviews"], snap["reviews"])
        self.assertIsNone(snap["reviews_error"])
        self.assertEqual(snap["contexts"], [
            {"type": "CheckRun", "name": "build", "status": "COMPLETED", "conclusion": "SUCCESS", "state": None,
             "required": True, "url": "https://github.com/owner/repo/actions/runs/55/job/9"},
            {"type": "StatusContext", "name": "ci/ext", "status": None, "conclusion": None, "state": "PENDING",
             "required": False, "url": "https://ci.example/build/1"}])
        self.assertEqual(snap["queue"], {"state": "AWAITING_CHECKS", "position": 2, "estimated_time_to_merge": 600})
        self.assertIs(snap["queue_enabled"], True)
        self.assertIs(snap["dequeued"], False)
        json.dumps(snap)
        call = self.calls()[-1]
        self.assertEqual(call["argv"][:3], ["api", "graphql", "-f"])
        self.assertEqual(call["op"], "PullRequestSnapshot")
        self.assertEqual(call["vars"], {"owner": "owner", "repo": "repo", "number": 7, "queue": True})
        self.assertIn("isRequired(pullRequestNumber: $number)", call["argv"][3])

    def test_empty_review_decision_and_merged_pr(self):
        self.set({"prs": {URL: fake_gh.pr(URL, state="MERGED", mergedAt="2026-12-11T00:00:00Z",
                                          mergeCommit={"oid": "b" * 40})}})
        snap = self.gh.pr(URL)
        self.assertEqual(snap["review_decision"], "")
        self.assertEqual((snap["state"], snap["merge_sha"], snap["merged_at"]),
                         ("MERGED", "b" * 40, "2026-12-11T00:00:00Z"))
        self.assertIsNone(snap["queue"])

    def test_stale_and_expected_pass_through(self):
        self.set({"prs": {URL: fake_gh.pr(URL, contexts=[fake_gh.check_run("old", conclusion="STALE"),
                                                         fake_gh.status_context("ext", state="EXPECTED")])}})
        ctx = self.gh.pr(URL)["contexts"]
        self.assertEqual(ctx[0]["conclusion"], "STALE")
        self.assertEqual(ctx[1]["state"], "EXPECTED")

    def test_unreadable_queue_flag_is_none(self):
        self.set({"prs": {URL: fake_gh.pr(URL, isMergeQueueEnabled="FORBIDDEN",
                                          contexts=[fake_gh.check_run("build")])}})
        snap = self.gh.pr(URL)
        self.assertIsNone(snap["queue_enabled"])
        self.assertEqual(snap["contexts"][0]["name"], "build")
        self.assertEqual([c["vars"]["queue"] for c in self.calls()], [True, False])

    def test_unreadable_check_node_is_never_a_pass(self):
        self.set({"prs": {URL: fake_gh.pr(URL, contexts=[fake_gh.check_run("build"), None])}})
        ctx = self.gh.pr(URL)["contexts"]
        self.assertEqual(len(ctx), 2)
        self.assertEqual(ctx[1], {"type": None, "name": None, "status": None, "conclusion": None, "state": None,
                                  "required": None, "url": None})

    def test_dequeued_only_after_the_last_push(self):
        self.set({"prs": {URL: fake_gh.pr(URL, timeline=["PullRequestCommit", "RemovedFromMergeQueueEvent"])}})
        self.assertIs(self.gh.pr(URL)["dequeued"], True)
        s = self.state()
        s["prs"][URL]["timeline"] += ["HeadRefForcePushedEvent"]
        self.set(s)
        self.assertIs(self.gh.pr(URL)["dequeued"], False)

    def test_null_rollup_gives_no_contexts(self):
        self.set({"prs": {URL: fake_gh.pr(URL, contexts=None)}})
        self.assertEqual(self.gh.pr(URL)["contexts"], [])

    def test_missing_pr_raises(self):
        with self.assertRaises(forges.ForgeError) as cm:
            self.gh.pr(URL)
        self.assertNotIn("\n", str(cm.exception))

    def test_state_changes_between_calls(self):
        self.set({"prs": {URL: fake_gh.pr(URL)}})
        self.assertEqual(self.gh.pr(URL)["state"], "OPEN")
        s = self.state()
        s["prs"][URL].update(state="CLOSED")
        self.set(s)
        self.assertEqual(self.gh.pr(URL)["state"], "CLOSED")

    def test_Enterprise_and_chronological_reviews_with_commits(self):
        sha1, sha2 = "1" * 40, "2" * 40
        p = fake_gh.pr(URL, headRefOid=sha2, reviews=[
            fake_gh.review("review-bot", "CHANGES_REQUESTED", bot=True, commit=sha1, body="fix bug", url=URL + "#r1"),
            fake_gh.review("review-bot", "COMMENTED", bot=True, commit=sha2, body="lgtm", url=URL + "#r2"),
            fake_gh.review("alice", "APPROVED", commit=sha2)])
        self.set({"prs": {URL: p}})
        snap = self.gh.pr(URL)
        self.assertIsNone(snap["reviews_error"])
        # latestReviews keeps GitHub's opinionated review on sha1, while all_reviews holds both commits' reviews.
        self.assertEqual([(r["login"], r["state"], r["commit"]) for r in snap["reviews"]],
                         [("review-bot", "CHANGES_REQUESTED", sha1), ("alice", "APPROVED", sha2)])
        self.assertEqual([(r["login"], r["state"], r["commit"], r["body"]) for r in snap["all_reviews"]],
                         [("review-bot", "CHANGES_REQUESTED", sha1, "fix bug"),
                          ("review-bot", "COMMENTED", sha2, "lgtm"),
                          ("alice", "APPROVED", sha2, "")])

    def test_unreadable_reviews_set_reviews_error(self):
        for bad in ({"reviews": "FORBIDDEN"}, {"latestReviews": "FORBIDDEN"},
                    {"reviews": [fake_gh.review("alice"), None]}):
            self.set({"prs": {URL: fake_gh.pr(URL, **bad)}})
            snap = self.gh.pr(URL)
            self.assertTrue(snap["reviews_error"], bad)

    def test_enterprise_host_passes_hostname(self):
        url = "https://git.example.com/owner/repo/pull/7"
        self.set({"prs": {url: fake_gh.pr(url)}})
        forges.forge_for(url).pr(url)
        argv = self.calls()[-1]["argv"]
        self.assertEqual(argv[:4], ["api", "--hostname", "git.example.com", "graphql"])
        self.set({"prs": {URL: fake_gh.pr(URL)}})
        self.gh.pr(URL)
        self.assertNotIn("--hostname", self.calls()[-1]["argv"])


class Rollup(Base):
    def test_null_rollup_is_empty(self):
        self.set({"commits": {"c" * 40: None}})
        self.assertEqual(self.gh.commit_rollup(REPO, "c" * 40), [])
        self.assertEqual(self.calls()[-1]["op"], "CommitRollup")

    def test_missing_commit_is_empty(self):
        self.assertEqual(self.gh.commit_rollup(REPO, "d" * 40), [])

    def test_contexts_have_no_required(self):
        self.set({"commits": {"c" * 40: [fake_gh.check_run("deploy", required=True),
                                         fake_gh.status_context("ext", state="FAILURE")]}})
        ctx = self.gh.commit_rollup(REPO, "c" * 40)
        self.assertEqual([(c["type"], c["name"], c["required"]) for c in ctx],
                         [("CheckRun", "deploy", None), ("StatusContext", "ext", None)])
        self.assertEqual(self.calls()[-1]["vars"]["oid"], "c" * 40)


class BranchRules(Base):
    def rules(self, rules):
        self.set({"prs": {URL: fake_gh.pr(URL)}, "branch_rules": {URL: rules}})

    def test_unreadable_is_none(self):
        self.rules("FORBIDDEN")
        self.assertIsNone(self.gh.cleared_by_push(URL))
        self.assertEqual(self.calls()[-1]["op"], "BranchRules")

    def test_unreadable_rules_is_none(self):
        self.rules({"branchProtectionRule": None, "rules": "FORBIDDEN"})
        self.assertIsNone(self.gh.cleared_by_push(URL))

    def test_classic_rule(self):
        self.rules({"branchProtectionRule": {"dismissesStaleReviews": True}, "rules": []})
        self.assertIs(self.gh.cleared_by_push(URL), True)

    def test_ruleset_even_when_classic_rule_is_denied(self):
        self.rules({"branchProtectionRule": "FORBIDDEN",
                    "rules": [{"type": "PULL_REQUEST", "parameters": {"dismissStaleReviewsOnPush": True}}]})
        self.assertIs(self.gh.cleared_by_push(URL), True)

    def test_readable_and_off(self):
        self.rules({"branchProtectionRule": {"dismissesStaleReviews": False},
                    "rules": [{"type": "PULL_REQUEST", "parameters": {"dismissStaleReviewsOnPush": False}},
                              {"type": "DELETION", "parameters": None}]})
        self.assertIs(self.gh.cleared_by_push(URL), False)


class Threads(Base):
    def test_unresolved_only(self):
        self.set({"prs": {URL: fake_gh.pr(URL)}, "threads": {URL: [
            {"isResolved": False, "path": "a.py", "line": 3, "originalLine": 3,
             "comments": [{"body": "fix", "url": URL + "#c1", "author": {"login": "rev", "__typename": "Bot"}},
                          {"body": "reply", "url": URL + "#c2", "author": {"login": "me", "__typename": "User"}}]},
            {"isResolved": True, "path": "b.py", "line": 1, "comments": [{"body": "done", "url": URL + "#c3",
                                                                          "author": {"login": "x"}}]},
            {"isResolved": False, "path": "c.py", "line": None, "originalLine": 9,
             "comments": [{"body": "old", "url": URL + "#c4", "author": {"login": "sam", "__typename": "User"}}]}]}})
        self.assertEqual(self.gh.review_threads(URL), [
            {"path": "a.py", "line": 3, "author": "rev", "bot": True, "body": "fix", "url": URL + "#c1"},
            {"path": "c.py", "line": 9, "author": "sam", "bot": False, "body": "old", "url": URL + "#c4"}])
        self.assertEqual(self.calls()[-1]["op"], "ReviewThreads")

    def test_unreadable_threads_fail_closed(self):
        for bad in ("FORBIDDEN", [None], [{"isResolved": False, "path": "a.py", "line": 1, "comments": "FORBIDDEN"}],
                    [{"isResolved": False, "path": "a.py", "line": 1, "comments": []}]):
            self.set({"prs": {URL: fake_gh.pr(URL)}, "threads": {URL: bad}})
            with self.assertRaises(forges.ForgeError, msg=repr(bad)):
                self.gh.review_threads(URL)

    def test_resolve_thread_mutation_in_fake(self):
        th = fake_gh.thread("rev", "fix", path="a.py", line=7, bot=True, id="PRRT_7")
        self.set({"prs": {URL: fake_gh.pr(URL)}, "threads": {URL: [th]}})
        self.assertEqual(len(self.gh.review_threads(URL)), 1)
        self.gh.graphql("mutation ResolveReviewThread($id: ID!) { resolveReviewThread(input: {threadId: $id}) { "
                        "thread { id isResolved } } }", id="PRRT_7")
        self.assertEqual(self.gh.review_threads(URL), [])
        self.assertEqual(self.state()["resolved_threads"], ["PRRT_7"])


class Writes(Base):
    def test_merge_matches_head_and_never_overrides(self):
        self.set({"prs": {URL: fake_gh.pr(URL)}})
        self.assertEqual(self.gh.merge(URL, "squash", "a" * 40, delete_branch=True),
                         {"url": URL, "method": "squash", "sha": "a" * 40})
        argv = self.calls()[-1]["argv"]
        self.assertEqual(argv, ["pr", "merge", URL, "--squash", "--match-head-commit", "a" * 40, "--delete-branch"])
        self.assertNotIn("--admin", argv)
        self.assertNotIn("--auto", argv)
        s = self.state()
        self.assertEqual(s["merges"], [{"url": URL, "method": "squash", "sha": "a" * 40, "delete_branch": True}])
        self.assertEqual(self.gh.pr(URL)["state"], "MERGED")

    def test_merge_refuses_a_moved_head(self):
        self.set({"prs": {URL: fake_gh.pr(URL)}})
        with self.assertRaises(forges.ForgeError) as cm:
            self.gh.merge(URL, "merge", "f" * 40)
        self.assertIn("Head branch was modified", str(cm.exception))
        self.assertNotIn("merges", self.state())

    def test_merge_needs_a_known_method_and_sha(self):
        for method, sha in (("queue", "a" * 40), ("auto", "a" * 40), ("squash", "")):
            with self.assertRaises(forges.ForgeError):
                self.gh.merge(URL, method, sha)
        self.assertEqual(self.calls(), [])

    def test_enqueue_sends_the_node_id(self):
        self.set({"prs": {URL: fake_gh.pr(URL, id="PR_kwNODE", isMergeQueueEnabled=True)}})
        self.assertEqual(self.gh.enqueue("PR_kwNODE"), {"state": "QUEUED", "position": 1,
                                                        "estimated_time_to_merge": None})
        call = self.calls()[-1]
        self.assertEqual(call["op"], "EnqueuePullRequest")
        self.assertEqual(call["vars"], {"id": "PR_kwNODE"})
        self.assertIn("enqueuePullRequest(input: {pullRequestId: $id})", call["argv"][3])
        self.assertEqual(self.state()["enqueued"], ["PR_kwNODE"])
        self.assertEqual(self.gh.pr(URL)["queue"]["state"], "QUEUED")

    def test_enqueue_without_a_queue_raises(self):
        self.set({"prs": {URL: fake_gh.pr(URL, id="PR_x", isMergeQueueEnabled=False)}})
        with self.assertRaises(forges.ForgeError):
            self.gh.enqueue("PR_x")

    def test_rerun_log_and_run_id(self):
        self.set({"run_logs": {"55": "build\tstep\terror: boom\n"}})
        self.assertEqual(self.gh.run_id("https://github.com/owner/repo/actions/runs/55/job/9"), "55")
        self.assertIsNone(self.gh.run_id("https://ci.example/build/1"))
        self.assertIsNone(self.gh.run_id(None))
        self.assertEqual(self.gh.failed_log("55", REPO), "build\tstep\terror: boom\n")
        self.assertEqual(self.calls()[-1]["argv"], ["run", "view", "55", "--log-failed", "-R", "github.com/owner/repo"])
        self.gh.rerun_failed("55")
        self.assertEqual(self.state()["reruns"], [{"run_id": "55", "failed": True, "repo": None}])
        with self.assertRaises(forges.ForgeError):
            self.gh.failed_log("56")

    def test_create_pr(self):
        repo_dir = os.path.join(self.root, "repo")
        os.makedirs(repo_dir)
        url = self.gh.create_pr(repo_dir, "feat", "main", "T1: x", "body\nlines")
        self.assertEqual(url, "https://github.com/owner/repo/pull/100")
        created = self.state()["created"][0]
        self.assertEqual((created["head"], created["base"], created["title"], created["body"]),
                         ("feat", "main", "T1: x", "body\nlines"))
        self.assertEqual(os.path.realpath(created["cwd"]), os.path.realpath(repo_dir))


class Errors(Base):
    def test_graphql_rate_limit(self):
        self.set({"prs": {URL: fake_gh.pr(URL)}, "rate_limit": 1})
        with self.assertRaises(forges.RateLimited) as cm:
            self.gh.pr(URL)
        self.assertEqual(cm.exception.retry_after, 60)
        self.assertEqual(self.gh.pr(URL)["number"], 7)

    def test_http_rate_limit_with_retry_after(self):
        self.set({"prs": {URL: fake_gh.pr(URL)}, "rate_limit": 1, "rate_limit_kind": "http", "retry_after": 30})
        with self.assertRaises(forges.RateLimited) as cm:
            self.gh.pr(URL)
        self.assertEqual(cm.exception.retry_after, 30)
        self.assertIsInstance(cm.exception, forges.ForgeError)

    def test_rate_limit_on_a_cli_call_and_on_branch_rules(self):
        self.set({"prs": {URL: fake_gh.pr(URL)}, "rate_limit": 2})
        with self.assertRaises(forges.RateLimited):
            self.gh.merge(URL, "squash", "a" * 40)
        with self.assertRaises(forges.RateLimited):
            self.gh.cleared_by_push(URL)

    def test_auth_status_in_the_fake(self):
        import subprocess
        self.assertEqual(subprocess.run(["gh", "auth", "status"], capture_output=True).returncode, 0)
        self.change(auth=False)
        self.assertEqual(subprocess.run(["gh", "auth", "status"], capture_output=True).returncode, 1)

    def test_fake_rejects_bad_enum_values(self):
        self.set({"prs": {URL: fake_gh.pr(URL, contexts=[fake_gh.check_run("x", conclusion="PASSED")])}})
        with self.assertRaises(forges.ForgeError):
            self.gh.pr(URL)


class ForgeFor(unittest.TestCase):
    def test_github_shaped_urls(self):
        self.assertEqual(forges.forge_for(URL).host, "github.com")
        self.assertEqual(forges.forge_for(REPO).host, "github.com")
        self.assertEqual(forges.forge_for(REPO + ".git").host, "github.com")
        self.assertEqual(forges.forge_for("https://git.example.com/o/r/pull/3").host, "git.example.com")
        self.assertIsInstance(forges.forge_for(URL), forges.ForgeAdapter)

    def test_other_shapes_are_none(self):
        for url in ("https://gitlab.example.com/group/sub/proj/-/merge_requests/1", "git@github.com:o/r.git",
                    "http://github.com/o/r", "https://github.com/o", "not a url", "", None,
                    "https://github.com/o/r/issues/4"):
            self.assertIsNone(forges.forge_for(url), url)

    def test_interface_is_abstract(self):
        with self.assertRaises(NotImplementedError):
            forges.ForgeAdapter().pr(URL)


if __name__ == "__main__":
    unittest.main()
