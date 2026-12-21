"""How each agent CLI is started: one table instead of rules in prose.

Facts for `claude` come from probes (docs/spike-results.md). Facts for the Cursor CLI (`agent`) come
only from what review/code.md (once review/SKILL.md) says (effort is the model-ID suffix, never --effort); nothing
else about it is verified, so every other cell for it is None (unknown) and nothing is added to its
argv. Codex: the README's `--no-daemon` rule; everything else unknown. Standard library only.
"""

import json
import os
import re
import shutil

# effort:        "flag" (--effort <level>), "suffix" (swap the --model ID's -low/-medium suffix), None (leave it)
# session_id:    True: --session-id <uuid> names the transcript. None: unknown [verify].
# lean:          the lean-start flags below apply.
# slash:         /clear and /effort sent with hc send work. None: unknown [verify].
# cost:          "transcript": exact tokens from its transcript. None: unpriced.
# billed_by:     shown on an unpriced line.
# reports_to_hc: its status reaches hc, so `hc wait` sees the turn end. None: unknown [verify].
ADAPTERS = {
    "claude": {"effort": "flag", "session_id": True, "lean": True, "slash": True, "cost": "transcript",
               "billed_by": None, "reports_to_hc": True},
    # Cursor's agent CLI. [verify] at work: chat id, local usage records, slash commands, hc status.
    "agent": {"effort": "suffix", "session_id": None, "lean": False, "slash": None, "cost": None,
              "billed_by": "Cursor", "reports_to_hc": None},
    # Codex needs --no-daemon, or its commands run outside hc (README). [verify] the rest.
    "codex": {"effort": None, "session_id": None, "lean": False, "slash": None, "cost": None,
              "billed_by": "OpenAI", "reports_to_hc": None},
}
UNKNOWN = {"effort": None, "session_id": None, "lean": False, "slash": None, "cost": None,
           "billed_by": None, "reports_to_hc": None}
SUFFIX_RE = re.compile(r"-(none|low|medium)$")
# Reviewers and triage never need a slash command and read their skill by path.
NO_SLASH_ROLES = ("spec-review", "plan-review", "code-review", "triage")
# --tools per role, for `claude` only. Tool definitions are most of an agent's prompt: a lean worker sent
# 44.6k tokens per request with every tool and about 11k with its list (measured on Haiku 5.5). ToolSearch keeps MCP tools usable but deferred.
# No role gets Agent (sub-agents go through hc run), Skill (hsk names skill files by path) or timers.
# No role the kit starts gets AskUserQuestion (their questions go through hsk ask). The coordinator, the
# person's own session, does: it asks for confirmation before it starts the spec agent or the planner.
# The advisor is a server tool and needs no entry.
WRITE_TOOLS = ("Bash", "Read", "Edit", "Write", "Glob", "Grep", "ToolSearch")
READ_TOOLS = ("Bash", "Read", "Glob", "Grep", "ToolSearch")
ROLE_TOOLS = {
    "worker": WRITE_TOOLS, "spec": WRITE_TOOLS, "idea": WRITE_TOOLS, "planner": WRITE_TOOLS,
    "spec-review": READ_TOOLS, "plan-review": READ_TOOLS, "code-review": READ_TOOLS, "triage": READ_TOOLS,
    # The person's own session: runs hsk and relays text. The skills still fall back to a numbered
    # list when AskUserQuestion is missing.
    "coordinator": ("Bash", "Read", "Write", "Edit", "AskUserQuestion"),
}


# permissions.deny per role, for `claude` only (probed on Claude Code 2.1.354: each form below was refused
# even under bypassPermissions). Every role has Bash, so a tool list alone does not make a
# reviewer read-only. A rule matches the command as Claude writes it: `/usr/bin/git push` or
# `sh -c '...'` still passes, so this stops the usual form and is not a sandbox. The hsk rules name each
# way the kit's prompts spell the command, with no leading wildcard: `*merge*` would also match a review
# whose heredoc mentions a merge.
HSK_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hsk.py")
GH_MERGE = "Bash(gh pr merge *)"
HSK_MERGE = tuple("Bash(python3 %s merge *)" % x for x in ('"$HSK"', "$HSK", HSK_PY))
READ_DENY = ("Bash(git push *)", "Bash(git -C * push)", "Bash(git -C * push *)", GH_MERGE) + HSK_MERGE
ROLE_DENY = {
    "worker": (GH_MERGE,) + HSK_MERGE,
    "spec-review": READ_DENY, "plan-review": READ_DENY, "code-review": READ_DENY, "triage": READ_DENY,
}


# Code Mode (experimental, docs/spike-code-mode.md): Claude writes JavaScript (the REPL tool) that makes
# several tool calls in one step. Workers only, opt-in. It starts only with REPL in --tools (probe 2) and
# only on these models; the kit passes the full ID, since an alias can pick an older model on some providers.
CODE_MODE_ENV = "CLAUDE_CODE_EXPERIMENTAL_CODE_MODE"
CODE_MODE_TOOL = "REPL"
CODE_MODE_MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5",
                    "fable": "claude-fable-5-2"}


def code_mode_model(model):
    """The full model ID Code Mode runs on for `model` (an alias or a full ID), or None if it cannot."""
    if not model:
        return None
    m = model.strip().lower()
    if m in CODE_MODE_MODELS:
        return CODE_MODE_MODELS[m]
    return m if m in CODE_MODE_MODELS.values() else None


class AdapterError(Exception):
    pass


def program_index(argv):
    """The index of the program in an argv, skipping a leading `env NAME=value...`."""
    i = 0
    if argv and os.path.basename(argv[0]) == "env":
        i = 1
        while i < len(argv) and "=" in argv[i] and not argv[i].startswith("-"):
            i += 1
    return i


def program_of(argv):
    """The program name of an argv, skipping a leading `env NAME=value...`."""
    i = program_index(argv)
    return os.path.basename(argv[i]) if i < len(argv) else ""


def adapter(program):
    a = dict(ADAPTERS.get(program, UNKNOWN))
    if a["billed_by"] is None and program != "claude":
        a["billed_by"] = program or "unknown"
    return a


def option(argv, name):
    """The value after `name` in argv, or None."""
    for i, a in enumerate(argv[:-1]):
        if a == name:
            return argv[i + 1]
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return None


def without(argv, name):
    """argv without `name <value>` (or `name=value`)."""
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a == name:
            skip = True
            continue
        if a.startswith(name + "="):
            continue
        out.append(a)
    return out


def with_model(argv, model):
    """argv with `--model <model>` in place of the model it names, right after the program. No model:
    argv unchanged."""
    if not model:
        return list(argv)
    out = without(argv, "--model")
    p = program_index(out) + 1
    return out[:p] + ["--model", model] + out[p:]


def apply_effort(argv, effort):
    """argv with the effort applied the program's way. No effort: argv unchanged."""
    if not effort:
        return list(argv)
    prog = program_of(argv)
    how = adapter(prog)["effort"]
    if how == "flag":
        return without(argv, "--effort") + ["--effort", effort]
    if how == "suffix":
        out = list(argv)
        for i, a in enumerate(out[:-1]):
            if a == "--model":
                out[i + 1] = SUFFIX_RE.sub("", out[i + 1]) + "-" + effort
                return out
        raise AdapterError("%s argv has no --model to carry the effort suffix" % prog)
    return list(argv)


def claude_path():
    """The absolute claude path: the hc core's PATH may not have it (spawn_failed in the T29 live run)."""
    return shutil.which("claude") or "claude"


def role_tools(role, lean, code_mode=False):
    """The --tools list for a role, or None for no flag. lean["tools"]: True is the role's default
    list (none for a role without one), False is no flag, a list replaces the default. Code Mode adds
    REPL to a list (no flag means every tool, REPL included)."""
    t = lean.get("tools", True)
    if t is True:
        t = ROLE_TOOLS.get(role)
    if not t:
        return None
    t = list(t)
    if code_mode and CODE_MODE_TOOL not in t:
        t.append(CODE_MODE_TOOL)
    return ",".join(t)


def with_deny(settings, rules):
    """settings with `rules` added to permissions.deny, keeping any deny rules and permissions it has."""
    if not rules:
        return settings
    perms = settings.get("permissions") or {}
    have = perms.get("deny") if isinstance(perms, dict) else None
    if not isinstance(perms, dict) or not isinstance(have or [], list):
        raise AdapterError("the configured --settings has a malformed permissions.deny")
    deny = list(have or [])
    return dict(settings, permissions=dict(perms, deny=deny + [r for r in rules if r not in deny]))


def lean_parts(role, lean, code_mode=False):
    """(env, flags, settings) for a Claude agent's lean start.

    Connectors off (ENABLE_CLAUDEAI_MCP_SERVERS=false and disableClaudeAiConnectors) unless kept;
    SLASH_COMMAND_TOOL_CHAR_BUDGET caps the skills list (built-in /clear and /effort still work, probe 1);
    --exclude-dynamic-system-prompt-sections for all; --disable-slash-commands for reviewers and
    triage only (it breaks /clear and /effort, probe V2); --strict-mcp-config only when asked;
    --tools <the role's list> (role_tools). A resume gets the same list: tools come first in the cache."""
    env, flags, settings = [], [], {}
    if not lean["connectors"]:
        env.append("ENABLE_CLAUDEAI_MCP_SERVERS=false")
        settings["disableClaudeAiConnectors"] = True
    if lean["skill_budget"]:
        env.append("SLASH_COMMAND_TOOL_CHAR_BUDGET=%d" % lean["skill_budget"])
    if lean["exclude_dynamic"]:
        flags.append("--exclude-dynamic-system-prompt-sections")
    if role in NO_SLASH_ROLES:
        flags.append("--disable-slash-commands")
    tools = role_tools(role, lean, code_mode)
    if tools:
        flags += ["--tools", tools]
    if lean["strict_mcp"]:
        flags.append("--strict-mcp-config")
    return env, flags, settings


def build(base, role, prompt, *, session=None, effort=None, lean=None, env=(), settings=None,
          extra_args=(), placeholder="{prompt}", resume=None, code_mode=False):
    """The full argv: `env` with the kit's variables, the program with its effort, session id, lean
    flags and one --settings JSON (Claude only, with the role's ROLE_DENY rules), extra args, then the
    prompt (in place of `{prompt}` when the base has it, else last).

    code_mode (Claude only): CODE_MODE_ENV=1 in the env, REPL in --tools and the full model ID. A
    resume must pass the same code_mode as the start: a Code Mode session resumed without it moves to
    the ordinary tools for good (probe 6).

    Returns (argv, info) where info says what was applied."""
    if not base or not isinstance(base, list):
        raise AdapterError("empty argv")
    prog = program_of(base)
    ad = adapter(prog)
    argv = apply_effort(base, effort)
    envs = list(env)
    applied = {"program": prog, "session_id": False, "lean": False, "code_mode": False}
    if code_mode and prog != "claude":
        raise AdapterError("Code Mode needs claude, not %s" % prog)
    if prog == "claude":
        if argv[0] == "claude":
            argv[0] = claude_path()
        all_settings = dict(settings or {})
        flags = []
        if code_mode:
            full = code_mode_model(option(argv, "--model"))
            if not full:
                raise AdapterError("Code Mode runs on %s only, not %s"
                                   % (", ".join(CODE_MODE_MODELS.values()), option(argv, "--model")))
            argv = [full if i > 0 and argv[i - 1] == "--model" else a for i, a in enumerate(argv)]
            argv = [a for a in argv if not a.startswith("--model=")]
            if option(argv, "--model") is None:
                argv[program_index(argv) + 1:program_index(argv) + 1] = ["--model", full]
            envs.append("%s=1" % CODE_MODE_ENV)
            applied["code_mode"] = True
        if lean is not None:
            e, flags, s = lean_parts(role, lean, code_mode)
            envs += e
            all_settings = dict(s, **all_settings)
            applied["lean"] = True
        if resume:
            # Probe 8: --resume <id> --effort <level> continues the conversation at the new effort,
            # in the same session id, and leaves the person's settings.json alone (unlike /effort).
            argv = without(without(argv, "--session-id"), "--resume") + ["--resume", resume]
            applied["session_id"] = True
        elif session:
            argv = without(argv, "--session-id") + ["--session-id", session]
            applied["session_id"] = True
        if option(argv, "--settings") is not None:
            # One --settings only: merge the configured one into ours.
            try:
                mine = json.loads(option(argv, "--settings"))
            except ValueError:
                raise AdapterError("the configured --settings is not JSON")
            all_settings = dict(mine, **all_settings)
            argv = without(argv, "--settings")
        all_settings = with_deny(all_settings, ROLE_DENY.get(role, ()))
        if all_settings:
            argv += ["--settings", json.dumps(all_settings, separators=(",", ":"))]
        tools = None
        if "--tools" in flags:
            i = flags.index("--tools")
            tools, flags = flags[i:i + 2], flags[:i] + flags[i + 2:]
        argv += [f for f in flags if f not in argv]
        given = option(argv, "--tools")
        if code_mode and given is not None and CODE_MODE_TOOL not in given.split(","):
            # A --tools in the configured argv wins, but Code Mode does not start without REPL in it.
            argv = [a + "," + CODE_MODE_TOOL if i > 0 and argv[i - 1] == "--tools" else a
                    for i, a in enumerate(argv)]
        if tools and option(argv, "--tools") is None:
            # Right after the program, never last: --tools takes every value up to the next option, so
            # a prompt after it is read as a tool name and claude exits (live check, 2.1.340). Kit
            # agents always have --model or --session-id after it. A --tools in the configured argv wins.
            p = program_index(argv) + 1
            argv[p:p] = tools
    argv += list(extra_args)
    if any(placeholder in a for a in argv):
        argv = [a.replace(placeholder, prompt) for a in argv]
    elif prompt is not None:
        argv.append(prompt)
    if envs:
        if os.path.basename(argv[0]) == "env":
            argv = argv[:1] + envs + argv[1:]
        else:
            argv = ["env"] + envs + argv
    applied["model"] = option(argv, "--model")
    applied["billed_by"] = ad["billed_by"]
    return argv, applied
