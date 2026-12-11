"""What the kit asks a forge, behind one small interface, and its GitHub implementation over `gh`.

Interface (`ForgeAdapter`; every method returns plain JSON-ready dicts, lists, strings or None):
- `pr(url)`: a snapshot of a pull request: `id`, `number`, `url`, `state` (OPEN, CLOSED, MERGED),
  `merged_at`, `merge_sha`, `head_sha`, `head_ref`, `base_ref`, `mergeable`, `merge_state`,
  `review_decision` (may be empty), `reviews` ([{login, state, bot, commit, body, url}], latest per
  reviewer), `all_reviews` (chronological reviews in the same shape), `reviews_error` (one-line reason
  when review data is unreadable, else None), `contexts` (the head commit's
  checks, see below), `queue` ({state, position, estimated_time_to_merge} or None), `dequeued` (the PR
  left the merge queue after its last push) and `queue_enabled` (None when unreadable).
- `commit_rollup(repo_url, oid)`: the contexts of one commit's check rollup (`required` is None), []
  when it has none.
- `cleared_by_push(url)`: whether a push dismisses approvals on the PR's base branch; None when the
  login cannot read the branch rules.
- `review_threads(url)`: unresolved review threads: [{path, line, author, bot, body, url}] (the
  thread's first comment).
- `enqueue(pr_id)`: add the PR (by node ID) to its merge queue; returns the queue entry or None.
- `merge(url, method, sha, delete_branch=False)`: merge only if the head is still `sha`. `method` is
  merge, squash or rebase. Never an admin override, never auto-merge.
- `rerun_failed(run_id, repo_url=None)`, `failed_log(run_id, repo_url=None)`: re-run a CI run's failed
  jobs; the text of their logs. `run_id(check_url)`: the run ID in a check URL, or None.
- `create_pr(repo_dir, head, base, title, body)`: open a PR, return its URL.

A context is {type: "CheckRun"|"StatusContext"|None, name, status, conclusion, state, required, url}.
A CheckRun has status and conclusion (state None); a StatusContext has state (status and conclusion
None). A node the login cannot read comes back with every field None, so a caller never mistakes it
for a pass.

`forge_for(url)` returns the adapter for a PR or repo URL (`https://<host>/<owner>/<repo>[/pull/<n>]`),
or None for an unknown shape. Failed calls raise `ForgeError` (one line); a rate limit raises
`RateLimited` with `retry_after` in seconds. Fields a fine-grained token is denied come back None
(docs/spike-results.md, "Autonomous-runs probes"). Standard library only.
"""

import json
import re
import subprocess

TIMEOUT = 120
METHODS = ("merge", "squash", "rebase")
URL_RE = re.compile(r"^https://([^/\s]+)/([^/\s]+)/([^/\s]+?)(?:\.git)?(?:/pull/(\d+))?/?$")
RUN_RE = re.compile(r"/actions/runs/(\d+)")
RATE_RE = re.compile(r"rate limit|was submitted too quickly", re.I)
RETRY_RE = re.compile(r"retry[- ]after\D{0,3}(\d+)|(?:try again|wait) in (\d+) ?s", re.I)


class ForgeError(Exception):
    pass


class RateLimited(ForgeError):
    def __init__(self, msg, retry_after=60):
        super().__init__(msg)
        self.retry_after = retry_after


def parse_url(url):
    """(host, owner, repo, number or None) for a PR or repo URL, else None."""
    m = URL_RE.match((url or "").strip())
    if not m or m.group(2) in ("orgs", "users", "settings"):
        return None
    host, owner, repo, num = m.groups()
    return host, owner, repo, int(num) if num else None


def forge_for(url):
    p = parse_url(url)
    return GitHub(p[0]) if p else None


class ForgeAdapter:
    """What the kit asks a forge. See the module docstring for each method's return shape."""

    def pr(self, url):
        raise NotImplementedError

    def commit_rollup(self, repo_url, oid):
        raise NotImplementedError

    def cleared_by_push(self, url):
        raise NotImplementedError

    def review_threads(self, url):
        raise NotImplementedError

    def enqueue(self, pr_id):
        raise NotImplementedError

    def merge(self, url, method, sha, delete_branch=False):
        raise NotImplementedError

    def rerun_failed(self, run_id, repo_url=None):
        raise NotImplementedError

    def failed_log(self, run_id, repo_url=None):
        raise NotImplementedError

    def run_id(self, check_url):
        raise NotImplementedError

    def create_pr(self, repo_dir, head, base, title, body):
        raise NotImplementedError


CONTEXT_FIELDS = """__typename
          ... on CheckRun { name status conclusion detailsUrl%s }
          ... on StatusContext { context state targetUrl%s }"""
REQUIRED = " isRequired(pullRequestNumber: $number)"

PR_QUERY = """query PullRequestSnapshot($owner: String!, $repo: String!, $number: Int!, $queue: Boolean!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      id number url state mergedAt mergeCommit { oid } headRefOid headRefName baseRefName
      mergeable mergeStateStatus reviewDecision
      isMergeQueueEnabled @include(if: $queue)
      latestReviews(first: 100) { nodes { state body url commit { oid } author { login __typename } } }
      reviews(last: 100) { nodes { state body url commit { oid } author { login __typename } } }
      mergeQueueEntry { state position estimatedTimeToMerge }
      commits(last: 1) { nodes { commit { oid statusCheckRollup { contexts(first: 100) { nodes {
          %s
      } } } } } }
      timelineItems(last: 100, itemTypes: [PULL_REQUEST_COMMIT, HEAD_REF_FORCE_PUSHED_EVENT,
                                           REMOVED_FROM_MERGE_QUEUE_EVENT]) { nodes { __typename } }
    }
  }
}""" % (CONTEXT_FIELDS % (REQUIRED, REQUIRED))

ROLLUP_QUERY = """query CommitRollup($owner: String!, $repo: String!, $oid: GitObjectID!) {
  repository(owner: $owner, name: $repo) {
    object(oid: $oid) { ... on Commit { statusCheckRollup { contexts(first: 100) { nodes {
          %s
    } } } } }
  }
}""" % (CONTEXT_FIELDS % ("", ""))

RULES_QUERY = """query BranchRules($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) { baseRef {
      branchProtectionRule { dismissesStaleReviews }
      rules(first: 100) { nodes { type parameters { ... on PullRequestParameters { dismissStaleReviewsOnPush } } } }
    } }
  }
}"""

THREADS_QUERY = """query ReviewThreads($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) { reviewThreads(first: 100) { nodes {
      isResolved path line originalLine
      comments(first: 1) { nodes { body url author { login __typename } } }
    } } }
  }
}"""

ENQUEUE_MUTATION = """mutation EnqueuePullRequest($id: ID!) {
  enqueuePullRequest(input: {pullRequestId: $id}) { mergeQueueEntry { state position estimatedTimeToMerge } }
}"""

PUSHES = ("PullRequestCommit", "HeadRefForcePushedEvent")


def one_line(text):
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return lines[-1] if lines else ""


def is_bot(author):
    author = author or {}
    login = author.get("login") or ""
    return bool(author.get("isBot") or author.get("__typename") == "Bot" or login.endswith("[bot]"))


def review_item(r):
    author = r.get("author") or {}
    commit = r.get("commit") if isinstance(r.get("commit"), dict) else {}
    return {"login": author.get("login"), "state": r.get("state"), "bot": is_bot(author),
            "commit": commit.get("oid"), "body": r.get("body") or "", "url": r.get("url")}


def parse_reviews(conn, field, errors):
    """(items, error_or_None). Any null connection, null node or GraphQL error on `field` fails closed."""
    field_errs = [e.get("message") for e in (errors or []) if field in (e.get("path") or []) and e.get("message")]
    if field_errs:
        return [], one_line(field_errs[0])
    if not isinstance(conn, dict) or not isinstance(conn.get("nodes"), list):
        return [], "unreadable %s" % field
    nodes = conn["nodes"]
    if any(not isinstance(r, dict) for r in nodes):
        return [], "unreadable review node in %s" % field
    return [review_item(r) for r in nodes], None


def context(node, required=True):
    """One rollup node in the kit's shape."""
    if not isinstance(node, dict):
        return {"type": None, "name": None, "status": None, "conclusion": None, "state": None,
                "required": None, "url": None}
    req = node.get("isRequired") if required else None
    if node.get("__typename") == "StatusContext":
        return {"type": "StatusContext", "name": node.get("context"), "status": None, "conclusion": None,
                "state": node.get("state"), "required": req, "url": node.get("targetUrl")}
    return {"type": "CheckRun", "name": node.get("name"), "status": node.get("status"),
            "conclusion": node.get("conclusion"), "state": None, "required": req, "url": node.get("detailsUrl")}


def contexts(rollup, required=True):
    if not rollup:
        return []
    return [context(n, required) for n in ((rollup.get("contexts") or {}).get("nodes") or [])]


def queue_entry(e):
    if not e:
        return None
    return {"state": e.get("state"), "position": e.get("position"),
            "estimated_time_to_merge": e.get("estimatedTimeToMerge")}


def forbidden(errors):
    return any(e.get("type") == "FORBIDDEN" or "not accessible" in (e.get("message") or "") for e in errors)


class GitHub(ForgeAdapter):
    def __init__(self, host="github.com"):
        self.host = host

    # Calls.

    def gh(self, args, cwd=None):
        """(exit code, stdout, stderr) of one gh call; RateLimited when gh reports a rate limit."""
        try:
            p = subprocess.run(["gh"] + args, capture_output=True, text=True, cwd=cwd, timeout=TIMEOUT,
                               stdin=subprocess.DEVNULL)
        except FileNotFoundError:
            raise ForgeError("gh is not on PATH")
        except subprocess.TimeoutExpired:
            raise ForgeError("gh %s: timed out after %ds" % (args[0], TIMEOUT))
        if p.returncode != 0 and RATE_RE.search(p.stderr):
            self.rate_limited(p.stderr)
        return p.returncode, p.stdout, p.stderr

    @staticmethod
    def rate_limited(text):
        m = RETRY_RE.search(text)
        raise RateLimited(one_line(text) or "rate limited", int(m.group(1) or m.group(2)) if m else 60)

    def run(self, args, cwd=None):
        """stdout of a gh command that must succeed."""
        code, out, err = self.gh(args, cwd)
        if code != 0:
            raise ForgeError("gh %s: %s" % (" ".join(args[:2]), one_line(err) or "exit %d" % code))
        return out

    def graphql(self, document, **variables):
        """(data, errors). Raises ForgeError when there is no data at all."""
        args = ["api"]
        if self.host != "github.com":
            args += ["--hostname", self.host]
        args += ["graphql", "-f", "query=" + document]
        for k, v in variables.items():
            if isinstance(v, bool):
                args += ["-F", "%s=%s" % (k, "true" if v else "false")]
            elif isinstance(v, int):
                args += ["-F", "%s=%d" % (k, v)]
            else:
                args += ["-f", "%s=%s" % (k, v)]
        code, out, err = self.gh(args)
        name = document.split("(", 1)[0].split()[-1]
        try:
            body = json.loads(out) if out.strip() else {}
        except ValueError:
            body = {}
        errors = body.get("errors") or [] if isinstance(body, dict) else []
        for e in errors:
            if e.get("type") == "RATE_LIMITED" or RATE_RE.search(e.get("message") or ""):
                self.rate_limited(e.get("message") or "rate limited")
        data = body.get("data") if isinstance(body, dict) else None
        if data is None:
            msg = (errors[0].get("message") if errors else None) or one_line(err) or "exit %d" % code
            raise ForgeError("%s: %s" % (name, one_line(msg)))
        return data, errors

    def where(self, url, need_number=True):
        p = parse_url(url)
        if not p or (need_number and p[3] is None):
            raise ForgeError("not a pull request URL: %s" % url)
        return p

    def repo_flag(self, repo_url):
        if not repo_url:
            return []
        host, owner, repo, _ = self.where(repo_url, need_number=False)
        return ["-R", "%s/%s/%s" % (host, owner, repo)]

    # Reads.

    def pr(self, url):
        _, owner, repo, number = self.where(url)
        queue = True
        data, errors = self.graphql(PR_QUERY, owner=owner, repo=repo, number=number, queue=True)
        node = (data.get("repository") or {}).get("pullRequest")
        if node is None and forbidden(errors):
            # isMergeQueueEnabled is non-null, so its denial nulls the whole PR: ask again without it.
            queue = False
            data, errors = self.graphql(PR_QUERY, owner=owner, repo=repo, number=number, queue=False)
            node = (data.get("repository") or {}).get("pullRequest")
        if node is None:
            msg = errors[0].get("message") if errors else "not found"
            raise ForgeError("PullRequestSnapshot: %s: %s" % (url, one_line(msg)))
        commits = (node.get("commits") or {}).get("nodes") or []
        rollup = ((commits[-1] or {}).get("commit") or {}).get("statusCheckRollup") if commits else None
        timeline = [(n or {}).get("__typename") for n in ((node.get("timelineItems") or {}).get("nodes") or [])]
        last_push = max([i for i, t in enumerate(timeline) if t in PUSHES], default=-1)
        reviews, latest_err = parse_reviews(node.get("latestReviews"), "latestReviews", errors)
        if "reviews" in node:
            all_reviews, all_err = parse_reviews(node.get("reviews"), "reviews", errors)
        else:
            all_reviews, all_err = list(reviews), None
        reviews_error = latest_err or all_err
        return {
            "id": node.get("id"), "number": node.get("number"), "url": node.get("url") or url,
            "state": node.get("state"), "merged_at": node.get("mergedAt"),
            "merge_sha": (node.get("mergeCommit") or {}).get("oid"), "head_sha": node.get("headRefOid"),
            "head_ref": node.get("headRefName"), "base_ref": node.get("baseRefName"),
            "mergeable": node.get("mergeable"), "merge_state": node.get("mergeStateStatus"),
            "review_decision": node.get("reviewDecision") or "", "reviews": reviews,
            "all_reviews": all_reviews, "reviews_error": reviews_error,
            "contexts": contexts(rollup), "queue": queue_entry(node.get("mergeQueueEntry")),
            "dequeued": any(t == "RemovedFromMergeQueueEvent" for t in timeline[last_push + 1:]),
            "queue_enabled": node.get("isMergeQueueEnabled") if queue else None,
        }

    def commit_rollup(self, repo_url, oid):
        _, owner, repo, _ = self.where(repo_url, need_number=False)
        data, _ = self.graphql(ROLLUP_QUERY, owner=owner, repo=repo, oid=oid)
        obj = (data.get("repository") or {}).get("object") or {}
        return contexts(obj.get("statusCheckRollup"), required=False)

    def cleared_by_push(self, url):
        _, owner, repo, number = self.where(url)
        try:
            data, errors = self.graphql(RULES_QUERY, owner=owner, repo=repo, number=number)
        except RateLimited:
            raise
        except ForgeError:
            return None
        base = ((data.get("repository") or {}).get("pullRequest") or {}).get("baseRef")
        if base is None:
            return None
        if (base.get("branchProtectionRule") or {}).get("dismissesStaleReviews"):
            return True
        for rule in ((base.get("rules") or {}).get("nodes") or []):
            if ((rule or {}).get("parameters") or {}).get("dismissStaleReviewsOnPush"):
                return True
        if errors or base.get("rules") is None:
            return None  # a denied rule could still dismiss approvals
        return False

    def review_threads(self, url):
        _, owner, repo, number = self.where(url)
        data, errors = self.graphql(THREADS_QUERY, owner=owner, repo=repo, number=number)
        node = (data.get("repository") or {}).get("pullRequest")
        if node is None:
            msg = (errors[0].get("message") if errors else None) or "not found"
            raise ForgeError("ReviewThreads: %s: %s" % (url, one_line(msg)))
        rt = node.get("reviewThreads")
        if errors or not isinstance(rt, dict) or not isinstance(rt.get("nodes"), list):
            msg = (errors[0].get("message") if errors else None) or "unreadable review threads"
            raise ForgeError("ReviewThreads: %s: %s" % (url, one_line(msg)))
        out = []
        for t in rt["nodes"]:
            if not isinstance(t, dict):
                raise ForgeError("ReviewThreads: %s: unreadable thread node" % url)
            if t.get("isResolved"):
                continue
            comments = t.get("comments")
            cnodes = comments.get("nodes") if isinstance(comments, dict) else None
            if not isinstance(cnodes, list) or not cnodes or not isinstance(cnodes[0], dict):
                raise ForgeError("ReviewThreads: %s: unreadable thread comments" % url)
            first = cnodes[0]
            author = first.get("author")
            if author is not None and not isinstance(author, dict):
                raise ForgeError("ReviewThreads: %s: unreadable thread author" % url)
            author = author or {}
            out.append({"path": t.get("path"), "line": t.get("line") or t.get("originalLine"),
                        "author": author.get("login"), "bot": is_bot(author), "body": first.get("body"),
                        "url": first.get("url")})
        return out

    # Writes.

    def enqueue(self, pr_id):
        data, errors = self.graphql(ENQUEUE_MUTATION, id=pr_id)
        if errors:
            raise ForgeError("EnqueuePullRequest: %s" % one_line(errors[0].get("message") or "failed"))
        return queue_entry((data.get("enqueuePullRequest") or {}).get("mergeQueueEntry"))

    def merge(self, url, method, sha, delete_branch=False):
        if method not in METHODS:
            raise ForgeError("merge method must be one of %s, not %r" % (", ".join(METHODS), method))
        if not sha:
            raise ForgeError("merge needs the head SHA to match")
        self.where(url)
        args = ["pr", "merge", url, "--" + method, "--match-head-commit", sha]
        if delete_branch:
            args.append("--delete-branch")
        self.run(args)
        return {"url": url, "method": method, "sha": sha}

    def rerun_failed(self, run_id, repo_url=None):
        self.run(["run", "rerun", str(run_id), "--failed"] + self.repo_flag(repo_url))
        return {"run_id": str(run_id)}

    def failed_log(self, run_id, repo_url=None):
        return self.run(["run", "view", str(run_id), "--log-failed"] + self.repo_flag(repo_url))

    def run_id(self, check_url):
        m = RUN_RE.search(check_url or "")
        return m.group(1) if m else None

    def create_pr(self, repo_dir, head, base, title, body):
        out = self.run(["pr", "create", "--head", head, "--base", base, "--title", title, "--body", body],
                       cwd=repo_dir)
        urls = [l.strip() for l in out.splitlines() if l.strip().startswith("https://")]
        if not urls:
            raise ForgeError("gh pr create: no PR URL in its output")
        return urls[-1]
