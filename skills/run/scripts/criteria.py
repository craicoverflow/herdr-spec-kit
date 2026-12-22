"""A worker's own result for each acceptance criterion of its brief: `hsk finish --criteria` records them and
`hsk report` shows them. They are self-reports: no gate, review, merge or verify reads them.

Kept in `<handoffs>/.T<n>.criteria.json` as {"attempt", "time", "results": [{"text", "result", "evidence"}]}. A
result counts only for the attempt that wrote it and only while the brief still has its text; every other
criterion is `not_checked`, never `pass`. Standard library only, Python 3.9+.
"""

import json
import os
import re

RESULTS = ("pass", "fail", "not_checked")
NOT_CHECKED = "not_checked"
EVIDENCE_MAX = 500  # characters: every report carries it

SECTION = re.compile(r"^##\s+Acceptance criteria\s*$", re.I)
ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(\S.*)$")


class Invalid(ValueError):
    """The worker's results do not fit its brief; the message says what to change."""


def parse(brief):
    """The text of each criterion in a brief, in order, or None when it has no such section. A criterion is a
    top-level list item, its indented lines (a nested list too) being part of it."""
    items, inside, fence = None, False, False
    for line in brief.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            continue
        if not fence and re.match(r"^#{1,2}\s", line):
            if inside:
                break
            inside = bool(SECTION.match(line))
            if inside:
                items = []
            continue
        if not inside or not line.strip():
            continue
        m = None if fence else ITEM.match(line)
        if m:
            items.append(m.group(1).strip())
        elif items and line[:1].isspace():
            items[-1] += " " + line.strip()
    return items


def path(tf, t):
    return os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.criteria.json" % t.id)


def attempt(t):
    value = t.get("attempts")
    return len(value.split(">")) if value else 0


def check(data, texts):
    """The worker's list as stored results. Raises Invalid when it does not fit the brief's criteria."""
    if texts is None:
        raise Invalid("the brief has no '## Acceptance criteria' section; run finish without --criteria")
    if not isinstance(data, list):
        raise Invalid('--criteria must hold a JSON list: [{"n": 1, "result": "pass", "evidence": "..."}]')
    out, seen = [], set()
    for entry in data:
        if not isinstance(entry, dict):
            raise Invalid("--criteria: %r is not an object with n, result and evidence" % (entry,))
        n, result, evidence = entry.get("n"), entry.get("result"), entry.get("evidence")
        if type(n) is not int or not 1 <= n <= len(texts):
            raise Invalid("--criteria: n is %r; the brief has criteria 1 to %d" % (n, len(texts)))
        if n in seen:
            raise Invalid("--criteria: criterion %d is listed twice" % n)
        seen.add(n)
        if result not in RESULTS:
            raise Invalid("--criteria: criterion %d: result is %r, not one of %s" % (n, result, ", ".join(RESULTS)))
        if evidence is not None and not isinstance(evidence, str):
            raise Invalid("--criteria: criterion %d: evidence must be text" % n)
        evidence = " ".join((evidence or "").split())
        if len(evidence) > EVIDENCE_MAX:
            raise Invalid("--criteria: criterion %d: evidence has %d characters; at most %d"
                          % (n, len(evidence), EVIDENCE_MAX))
        out.append({"text": texts[n - 1], "result": result, "evidence": evidence or None})
    return out


def load(source, texts):
    """check() of the JSON file `source`."""
    try:
        with open(source, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        raise Invalid("cannot read --criteria %s: %s" % (source, e.strerror))
    except ValueError as e:
        raise Invalid("--criteria %s is not JSON: %s" % (source, e))
    return check(data, texts)


def record(t, results, time):
    """What to write at path()."""
    return json.dumps({"attempt": attempt(t), "time": time, "results": results}, indent=1) + "\n"


def report(tf, t, brief):
    """The criteria of a task for `hsk report`: [{"text", "result", "evidence"}], or None without a section."""
    texts = parse(brief) if brief is not None else None
    if texts is None:
        return None
    try:
        with open(path(tf, t), encoding="utf-8") as f:
            data = json.load(f)
        stored = [r for r in data["results"] if r["result"] in RESULTS] if data["attempt"] == attempt(t) else []
    except (OSError, ValueError, KeyError, TypeError):
        stored = []
    out = []
    for text in texts:
        # By text, so an edited criterion loses its result and a moved one keeps it.
        found = next((r for r in stored if r.get("text") == text), None)
        if found:
            stored.remove(found)
        out.append({"text": text, "result": found["result"] if found else NOT_CHECKED,
                    "evidence": found.get("evidence") if found else None})
    return out
