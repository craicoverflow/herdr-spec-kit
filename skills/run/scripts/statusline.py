#!/usr/bin/env python3
"""Claude Code status-line command for herdr-spec-kit workers.

Reads the status-line JSON on stdin and prints one line:

    <model>:<effort> · $<cost> · ctx <n>% · cache warm|cold|?   (plus ` · FAST`, ` · >80k`)

`FAST` is added when fast mode is on. `>80k` is added when the model is a Haiku and the context
passes 80,000 tokens. Unknown fields print `?`. It also writes the same fields to
$XDG_STATE_HOME/herdr-spec-kit/sessions/<session_id>.json (default ~/.local/state/...), atomically,
for `tasks.py board`. No file is written without a session id.

Standard library only, Python 3.9+. Exit code: always 0 (bad input prints `?`, write errors are ignored).
"""

import datetime
import json
import os
import sys
import tempfile

HAIKU_LIMIT = 80000


def dig(obj, *path):
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def first(obj, *paths):
    for path in paths:
        value = dig(obj, *path)
        if value is not None:
            return value
    return None


def num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def parse(data):
    model_id = first(data, ("model", "id")) or ""
    model = first(data, ("model", "display_name"), ("model", "id"))
    if isinstance(data.get("model"), str):
        model = model_id = data["model"]
    effort = first(data, ("effort", "level"), ("effort",), ("model", "effort"), ("reasoning_effort",))
    if not isinstance(effort, str):
        effort = None
    usage = dig(data, "context_window", "current_usage")
    cache = None
    if isinstance(usage, dict):
        read = num(usage.get("cache_read_input_tokens"))
        if read is not None:
            cache = "warm" if read > 0 else "cold"
    # Claude Code 2.1.337 reports the cache itself (live capture, T29); prefer it to the guess above.
    warm = dig(data, "prompt_cache", "warm")
    if isinstance(warm, bool):
        cache = "warm" if warm else "cold"
    tokens = num(first(data, ("context_window", "total_input_tokens"), ("context_window", "tokens")))
    if isinstance(usage, dict):
        parts = [num(usage.get(k)) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
        if tokens is None and any(parts):
            tokens = sum(parts)
    pct = num(first(data, ("context_window", "used_percentage"), ("context_window", "percent_used")))
    fast = first(data, ("fast_mode",), ("fast",), ("model", "fast"))
    return {
        "model": model if isinstance(model, str) else None,
        "model_id": model_id if isinstance(model_id, str) else "",
        "effort": effort,
        "cost": num(dig(data, "cost", "total_cost_usd")),
        "context_pct": pct,
        "context_tokens": tokens,
        "cache": cache,
        "fast": fast is True,
    }


def render(f):
    cost = "?" if f["cost"] is None else "$%.2f" % f["cost"]
    pct = "?" if f["context_pct"] is None else "%d%%" % round(f["context_pct"])
    cache = "?" if f["cache"] is None else f["cache"]
    line = "%s:%s · %s · ctx %s · cache %s" % (f["model"] or "?", f["effort"] or "?", cost, pct, cache)
    if f["fast"]:
        line += " · FAST"
    haiku = "haiku" in (f["model_id"] + (f["model"] or "")).lower()
    if haiku and (f["context_tokens"] or 0) > HAIKU_LIMIT:
        line += " · >80k"
    return line


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "herdr-spec-kit", "sessions")


def write_session(session, f):
    folder = state_dir()
    os.makedirs(folder, exist_ok=True)
    record = {k: f[k] for k in ("model", "effort", "cost", "context_pct", "context_tokens", "cache", "fast")}
    record["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    with os.fdopen(fd, "w") as fh:
        json.dump(record, fh)
    os.replace(tmp, os.path.join(folder, session + ".json"))


def main():
    try:
        data = json.loads(sys.stdin.read())
        if not isinstance(data, dict):
            raise ValueError
    except Exception:
        print("?")
        return 0
    try:
        f = parse(data)
        print(render(f))
    except Exception:
        print("?")
        return 0
    session = data.get("session_id")
    if isinstance(session, str) and session and "/" not in session and not session.startswith("."):
        try:
            write_session(session, f)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
