#!/usr/bin/env python3
"""A fake `gh` for the forge, watcher, merge and fix tests. State lives in $FAKE_GH_STATE (JSON). No network.

Answers: `gh api [--hostname h] graphql -f query=... -F/-f k=v` by operation name (PullRequestSnapshot,
CommitRollup, BranchRules, ReviewThreads, EnqueuePullRequest), `gh pr merge`, `gh pr create`,
`gh run view <id> --log-failed`, `gh run rerun <id> [--failed]` and `gh auth status`. Like real gh, a
GraphQL reply with errors prints the body on stdout, `gh: <message>` on stderr and exits 1.

State (every key optional; tests may rewrite the file between calls to move a PR through stages):
- "prs": {url: PR}. A PR is in GraphQL shape, minus the connection wrappers (see `pr()` below):
  id, number, url, state, mergedAt, mergeCommit, headRefOid, headRefName, baseRefName, mergeable,
  mergeStateStatus, reviewDecision, isMergeQueueEnabled (bool, or "FORBIDDEN": its denial nulls the
  whole PR, as on GitHub), mergeQueueEntry, latestReviews ([{state, author: {login, __typename}}]),
  "contexts" (the head commit's rollup nodes, see `check_run()` and `status_context()`; null for a
  null rollup; a null node is one the token cannot read), "timeline" (__typename list in order, e.g.
  ["PullRequestCommit", "RemovedFromMergeQueueEvent"]), "merge_error" (gh pr merge fails with it).
- "commits": {oid: [rollup nodes] or null}. A missing oid gives a null object.
- "branch_rules": {pr url: "FORBIDDEN" or {"branchProtectionRule": {dismissesStaleReviews} | null |
  "FORBIDDEN", "rules": [{type, parameters: {dismissStaleReviewsOnPush}}] | "FORBIDDEN"}}.
- "threads": {pr url: [{isResolved, path, line, originalLine, comments: [{body, url, author}]}]}.
- "run_logs": {run id: text}. "auth": false makes `gh auth status` fail.
- "rate_limit": n: the next n calls get a rate-limit reply. "rate_limit_kind": "graphql" (a
  RATE_LIMITED error in the body; the default for gh api) or "http" (stderr only). "retry_after": s
  adds "Retry-After: s" to the message.
- "create_repo": repo URL new PRs open on (default https://github.com/owner/repo), "next_number".
Recorded: "merges" [{url, method, sha, delete_branch}], "enqueued" [PR ids], "reruns" [{run_id,
failed, repo}], "created" [{url, head, base, title, body, cwd}] and "log": every call as {argv, cwd}
plus {op, vars} for GraphQL.
Enum values are checked (STALE and EXPECTED included), so a typo in a test fails loudly (exit 2).
"""

import json
import os
import re
import sys

CHECK_STATUS = ("REQUESTED", "QUEUED", "IN_PROGRESS", "COMPLETED", "WAITING", "PENDING")
CHECK_CONCLUSION = (None, "ACTION_REQUIRED", "TIMED_OUT", "CANCELLED", "FAILURE", "SUCCESS", "NEUTRAL",
                    "SKIPPED", "STARTUP_FAILURE", "STALE")
STATUS_STATE = ("EXPECTED", "ERROR", "FAILURE", "PENDING", "SUCCESS")
QUEUE_STATE = ("QUEUED", "AWAITING_CHECKS", "MERGEABLE", "UNMERGEABLE", "LOCKED")
REVIEW_STATE = ("PENDING", "COMMENTED", "APPROVED", "CHANGES_REQUESTED", "DISMISSED")
FORBIDDEN = "Resource not accessible by personal access token"


# Builders for tests (import tests/fake_gh.py; nothing below runs on import).

def pr(url, **over):
    """A default open PR record at `url`, with any field overridden."""
    num = int(url.rstrip("/").rsplit("/", 1)[1])
    rec = {"id": "PR_%d" % num, "number": num, "url": url, "state": "OPEN", "mergedAt": None, "mergeCommit": None,
           "headRefOid": "a" * 40, "headRefName": "feature", "baseRefName": "main", "mergeable": "MERGEABLE",
           "mergeStateStatus": "CLEAN", "reviewDecision": None, "isMergeQueueEnabled": False,
           "mergeQueueEntry": None, "latestReviews": None, "reviews": None, "contexts": [],
           "timeline": ["PullRequestCommit"]}
    rec.update(over)
    if rec.get("latestReviews") is None and rec.get("reviews") is None:
        rec["latestReviews"] = []
    return rec


def check_run(name, status="COMPLETED", conclusion="SUCCESS", required=False, url=None):
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion,
            "detailsUrl": url or "https://github.com/owner/repo/actions/runs/1/job/2", "isRequired": required}


def status_context(context, state="SUCCESS", required=False, url=None):
    return {"__typename": "StatusContext", "context": context, "state": state,
            "targetUrl": url or "https://ci.example/build/1", "isRequired": required}


def review(login, state="APPROVED", bot=False, commit=None, body="", url=None):
    rec = {"state": state, "author": {"login": login, "__typename": "Bot" if bot else "User"}}
    if commit is not None:
        rec["commit"] = {"oid": commit}
    if body:
        rec["body"] = body
    if url is not None:
        rec["url"] = url
    return rec


def thread(author, body="fix", path="a.py", line=1, bot=False, resolved=False, url=None, id=None):
    return {"id": id or ("PRRT_%s_%s" % (path, line)), "isResolved": resolved, "path": path, "line": line,
            "originalLine": line, "comments": [{"body": body,
                                                "url": url or ("https://github.com/owner/repo/pull/1#c_%s_%s"
                                                               % (path, line)),
                                                "author": {"login": author,
                                                           "__typename": "Bot" if bot else "User"}}]}


# The fake itself.

def path():
    return os.environ["FAKE_GH_STATE"]


def load():
    with open(path()) as f:
        return json.load(f)


def save(s):
    tmp = path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, path())


class Bad(Exception):
    """A test wrote a state the real forge could not return."""


def check_node(n):
    if n is None:
        return
    if n.get("__typename") == "CheckRun":
        if n.get("status") not in CHECK_STATUS or n.get("conclusion") not in CHECK_CONCLUSION:
            raise Bad("bad CheckRun %s: status %s conclusion %s" % (n.get("name"), n.get("status"), n.get("conclusion")))
    elif n.get("__typename") == "StatusContext":
        if n.get("state") not in STATUS_STATE:
            raise Bad("bad StatusContext %s: state %s" % (n.get("context"), n.get("state")))
    else:
        raise Bad("bad rollup node type %s" % n.get("__typename"))


def rollup(nodes, query, errors, where):
    if nodes is None:
        return None
    out = []
    for i, n in enumerate(nodes):
        check_node(n)
        if n is None:
            errors.append({"type": "FORBIDDEN", "path": where + ["contexts", "nodes", i], "message": FORBIDDEN})
            out.append(None)
            continue
        n = dict(n)
        if "isRequired(" not in query:
            n.pop("isRequired", None)
        out.append(n)
    return {"contexts": {"nodes": out}}


def find_pr(s, host, v):
    url = "https://%s/%s/%s/pull/%s" % (host, v.get("owner"), v.get("repo"), v.get("number"))
    return url, s.get("prs", {}).get(url)


def latest_reviews_of(nodes):
    """GitHub's latestReviews from a chronological review list: latest opinionated review per author, else
    their latest COMMENTED review; PENDING is omitted; None passes through for unreadable-node tests."""
    by_author, order, nulls = {}, [], []
    for r in (nodes or []):
        if r is None:
            nulls.append(None)
            continue
        state = r.get("state")
        if state == "PENDING":
            continue
        login = (r.get("author") or {}).get("login") or ""
        prev = by_author.get(login)
        if prev is None:
            order.append(login)
            by_author[login] = r
        elif state != "COMMENTED" or prev.get("state") == "COMMENTED":
            by_author[login] = r
    return [by_author[k] for k in order] + nulls


def review_conn(nodes, field, errors):
    if nodes == "FORBIDDEN":
        errors.append({"type": "FORBIDDEN", "path": ["repository", "pullRequest", field], "message": FORBIDDEN})
        return None
    out = []
    for i, r in enumerate(nodes or []):
        if r is None:
            errors.append({"type": "FORBIDDEN", "path": ["repository", "pullRequest", field, "nodes", i],
                           "message": FORBIDDEN})
            out.append(None)
            continue
        if r.get("state") not in REVIEW_STATE:
            raise Bad("bad review state %s" % r.get("state"))
        out.append(r)
    return {"nodes": out}


def snapshot(s, host, v, query, errors):
    url, p = find_pr(s, host, v)
    if p is None:
        errors.append({"type": "NOT_FOUND", "path": ["repository", "pullRequest"],
                       "message": "Could not resolve to a PullRequest with the number of %s." % v.get("number")})
        return {"repository": {"pullRequest": None}}
    if (p.get("mergeQueueEntry") or {}).get("state", "QUEUED") not in QUEUE_STATE:
        raise Bad("bad mergeQueueEntry state %s" % p["mergeQueueEntry"]["state"])
    node = {k: p.get(k) for k in ("id", "number", "url", "state", "mergedAt", "mergeCommit", "headRefOid",
                                  "headRefName", "baseRefName", "mergeable", "mergeStateStatus", "reviewDecision",
                                  "mergeQueueEntry")}
    if v.get("queue", True):
        if p.get("isMergeQueueEnabled") == "FORBIDDEN":
            errors.append({"type": "FORBIDDEN", "path": ["repository", "pullRequest", "isMergeQueueEnabled"],
                           "message": FORBIDDEN})
            return {"repository": {"pullRequest": None}}
        node["isMergeQueueEnabled"] = p.get("isMergeQueueEnabled")
    raw_latest, raw_all = p.get("latestReviews"), p.get("reviews")
    if raw_all is None:
        raw_all = [] if raw_latest == "FORBIDDEN" else (raw_latest or [])
    if raw_latest is None:
        raw_latest = "FORBIDDEN" if raw_all == "FORBIDDEN" else latest_reviews_of(raw_all)
    node["latestReviews"] = review_conn(raw_latest, "latestReviews", errors)
    if "reviews(" in query:
        node["reviews"] = review_conn(raw_all, "reviews", errors)
    where = ["repository", "pullRequest", "commits", "nodes", 0, "commit", "statusCheckRollup"]
    node["commits"] = {"nodes": [{"commit": {"oid": p.get("headRefOid"),
                                             "statusCheckRollup": rollup(p.get("contexts"), query, errors, where)}}]}
    node["timelineItems"] = {"nodes": [{"__typename": t} for t in p.get("timeline", [])]}
    return {"repository": {"pullRequest": node}}


def commit_rollup(s, v, query, errors):
    commits = s.get("commits", {})
    if v.get("oid") not in commits:
        return {"repository": {"object": None}}
    where = ["repository", "object", "statusCheckRollup"]
    return {"repository": {"object": {"statusCheckRollup": rollup(commits[v["oid"]], query, errors, where)}}}


def branch_rules(s, host, v, errors):
    url, p = find_pr(s, host, v)
    r = s.get("branch_rules", {}).get(url, {"branchProtectionRule": None, "rules": []})
    if r == "FORBIDDEN":
        errors.append({"type": "FORBIDDEN", "path": ["repository", "pullRequest", "baseRef"], "message": FORBIDDEN})
        return {"repository": None}
    base = {}
    for key, wrap in (("branchProtectionRule", False), ("rules", True)):
        val = r.get(key, [] if wrap else None)
        if val == "FORBIDDEN":
            errors.append({"type": "FORBIDDEN", "path": ["repository", "pullRequest", "baseRef", key],
                           "message": FORBIDDEN})
            base[key] = None
        else:
            base[key] = {"nodes": val} if wrap else val
    return {"repository": {"pullRequest": {"baseRef": base} if p is not None else None}}


def threads(s, host, v, errors):
    url, p = find_pr(s, host, v)
    if p is None and url not in s.get("threads", {}):
        return {"repository": {"pullRequest": None}}
    raw = s.get("threads", {}).get(url, [])
    if raw == "FORBIDDEN":
        errors.append({"type": "FORBIDDEN", "path": ["repository", "pullRequest", "reviewThreads"],
                       "message": FORBIDDEN})
        return {"repository": {"pullRequest": {"reviewThreads": None}}}
    nodes = []
    for i, t in enumerate(raw):
        if t is None:
            errors.append({"type": "FORBIDDEN", "path": ["repository", "pullRequest", "reviewThreads", "nodes", i],
                           "message": FORBIDDEN})
            nodes.append(None)
        elif t.get("comments") == "FORBIDDEN":
            errors.append({"type": "FORBIDDEN",
                           "path": ["repository", "pullRequest", "reviewThreads", "nodes", i, "comments"],
                           "message": FORBIDDEN})
            nodes.append(dict(t, comments=None))
        else:
            nodes.append(dict(t, comments={"nodes": t.get("comments", [])}))
    return {"repository": {"pullRequest": {"reviewThreads": {"nodes": nodes}}}}


def resolve_thread(s, v, errors):
    tid = v.get("id") or v.get("threadId")
    for items in s.get("threads", {}).values():
        if not isinstance(items, list):
            continue
        for t in items:
            if isinstance(t, dict) and t.get("id") == tid:
                t["isResolved"] = True
                s.setdefault("resolved_threads", []).append(tid)
                return {"resolveReviewThread": {"thread": {"id": tid, "isResolved": True}}}
    errors.append({"type": "NOT_FOUND", "path": ["resolveReviewThread"],
                   "message": "Could not resolve to a node with the global id of '%s'" % tid})
    return {"resolveReviewThread": None}


def enqueue(s, v, errors):
    for p in s.get("prs", {}).values():
        if p.get("id") == v.get("id"):
            if p.get("isMergeQueueEnabled") is False:
                errors.append({"type": "UNPROCESSABLE", "path": ["enqueuePullRequest"],
                               "message": "Pull request is not in a merge queue branch"})
                return {"enqueuePullRequest": None}
            s.setdefault("enqueued", []).append(v["id"])
            queued = [q for q in s["prs"].values() if q.get("mergeQueueEntry")]
            p["mergeQueueEntry"] = {"state": "QUEUED", "position": len(queued) + 1, "estimatedTimeToMerge": None}
            return {"enqueuePullRequest": {"mergeQueueEntry": p["mergeQueueEntry"]}}
    errors.append({"type": "NOT_FOUND", "path": ["enqueuePullRequest"],
                   "message": "Could not resolve to a node with the global id of '%s'" % v.get("id")})
    return {"enqueuePullRequest": None}


def typed(value):
    if value in ("true", "false"):
        return value == "true"
    if value == "null":
        return None
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    return value


def graphql(s, args):
    host, query, v = "github.com", "", {}
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--hostname":
            host, i = args[i + 1], i + 2
            continue
        if a in ("-f", "-F"):
            k, _, val = args[i + 1].partition("=")
            if k == "query":
                query = val
            else:
                v[k] = val if a == "-f" else typed(val)
            i += 2
            continue
        i += 1
    m = re.match(r"\s*(query|mutation)\s+(\w+)", query)
    op = m.group(2) if m else None
    s["log"][-1].update(op=op, vars=v, host=host)
    errors = []
    if op == "PullRequestSnapshot":
        data = snapshot(s, host, v, query, errors)
    elif op == "CommitRollup":
        data = commit_rollup(s, v, query, errors)
    elif op == "BranchRules":
        data = branch_rules(s, host, v, errors)
    elif op == "ReviewThreads":
        data = threads(s, host, v, errors)
    elif op == "ResolveReviewThread":
        data = resolve_thread(s, v, errors)
    elif op == "EnqueuePullRequest":
        data = enqueue(s, v, errors)
    else:
        raise Bad("unknown GraphQL operation %s" % op)
    body = {"data": data}
    if errors:
        body["errors"] = errors
        return 1, json.dumps(body), "gh: " + errors[0]["message"]
    return 0, json.dumps(body), ""


def opt(args, name, default=None):
    return args[args.index(name) + 1] if name in args else default


def merge(s, args):
    for flag in ("--admin", "--auto"):
        if flag in args:
            return 1, "", "fake_gh: %s is never allowed" % flag
    url = args[0]
    method = [m for m in ("merge", "squash", "rebase") if "--" + m in args]
    sha = opt(args, "--match-head-commit")
    p = s.get("prs", {}).get(url)
    if p is None:
        return 1, "", "GraphQL: Could not resolve to a PullRequest (repository.pullRequest)"
    if p.get("merge_error"):
        return 1, "", p["merge_error"]
    if p.get("state") != "OPEN":
        return 1, "", "Pull request %s is not open" % url
    if sha and sha != p.get("headRefOid"):
        return 1, "", "Head branch was modified. Review and try the merge again."
    s.setdefault("merges", []).append({"url": url, "method": method[0] if method else None, "sha": sha,
                                       "delete_branch": "--delete-branch" in args})
    p.update(state="MERGED", mergedAt="2026-12-11T00:00:00Z", mergeCommit={"oid": "e" * 40}, mergeQueueEntry=None)
    return 0, "", ""


def create(s, args, cwd):
    base_url = s.get("create_repo", "https://github.com/owner/repo")
    n = s.get("next_number", 100)
    s["next_number"] = n + 1
    url = "%s/pull/%d" % (base_url, n)
    head, base = opt(args, "--head"), opt(args, "--base", "main")
    s.setdefault("created", []).append({"url": url, "head": head, "base": base, "title": opt(args, "--title"),
                                        "body": opt(args, "--body"), "cwd": cwd})
    s.setdefault("prs", {})[url] = pr(url, headRefName=head, baseRefName=base)
    return 0, url + "\n", ""


def answer(s, args, cwd):
    if args[:1] == ["api"] and "graphql" in args:
        return graphql(s, args[1:])
    if args[:2] == ["pr", "merge"]:
        return merge(s, args[2:])
    if args[:2] == ["pr", "create"]:
        return create(s, args[2:], cwd)
    if args[:2] == ["run", "view"] and "--log-failed" in args:
        logs = s.get("run_logs", {})
        if args[2] not in logs:
            return 1, "", "failed to get run: HTTP 404: Not Found"
        return 0, logs[args[2]], ""
    if args[:2] == ["run", "rerun"]:
        s.setdefault("reruns", []).append({"run_id": args[2], "failed": "--failed" in args, "repo": opt(args, "-R")})
        return 0, "", ""
    if args[:2] == ["auth", "status"]:
        if s.get("auth", True) is False:
            return 1, "", "You are not logged into any GitHub hosts. To log in, run: gh auth login"
        return 0, "github.com\n  ✓ Logged in to github.com account fake (keyring)\n", ""
    raise Bad("unsupported gh call: %s" % " ".join(args))


def rate_limit(s, args):
    s["rate_limit"] -= 1
    msg = "API rate limit exceeded for user ID 1."
    if s.get("retry_after"):
        msg += " Retry-After: %d" % s["retry_after"]
    kind = s.get("rate_limit_kind") or ("graphql" if args[:1] == ["api"] else "http")
    if kind == "graphql":
        return 1, json.dumps({"errors": [{"type": "RATE_LIMITED", "message": msg}]}), "gh: " + msg
    return 1, "", "gh: %s (HTTP 403)" % msg


def main():
    s = load()
    args = sys.argv[1:]
    cwd = os.getcwd()
    s.setdefault("log", []).append({"argv": args, "cwd": cwd})
    try:
        if s.get("rate_limit", 0) > 0:
            code, out, err = rate_limit(s, args)
        else:
            code, out, err = answer(s, args, cwd)
    except Bad as e:
        save(s)
        print("fake_gh: %s" % e, file=sys.stderr)
        return 2
    save(s)
    if out:
        sys.stdout.write(out if out.endswith("\n") else out + "\n")
    if err:
        print(err, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
