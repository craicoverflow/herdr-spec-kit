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
# No role gets Agent (sub-agents go through hc run), AskUserQuestion (questions go through hsk ask),
# Skill (hsk names skill files by path) or timers. The advisor is a server tool and needs no entry.
WRITE_TOOLS = ("Bash", "Read", "Edit", "Write", "Glob", "Grep", "ToolSearch")
READ_TOOLS = ("Bash", "Read", "Glob", "Grep", "ToolSearch")
ROLE_TOOLS = {
    "worker": WRITE_TOOLS, "spec": WRITE_TOOLS, "idea": WRITE_TOOLS, "planner": WRITE_TOOLS,
    "spec-review": READ_TOOLS, "plan-review": READ_TOOLS, "code-review": READ_TOOLS, "triage": READ_TOOLS,
    # The person's own session: runs hsk and relays text. config asks with a numbered list.
    "coordinator": ("Bash", "Read", "Write", "Edit"),
}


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


def role_tools(role, lean):
    """The --tools list for a role, or None for no flag. lean["tools"]: True is the role's default
    list (none for a role without one), False is no flag, a list replaces the default."""
    t = lean.get("tools", True)
    if t is True:
        t = ROLE_TOOLS.get(role)
    if not t:
        return None
    return ",".join(t)


def lean_parts(role, lean):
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
    tools = role_tools(role, lean)
    if tools:
        flags += ["--tools", tools]
    if lean["strict_mcp"]:
        flags.append("--strict-mcp-config")
    return env, flags, settings


def build(base, role, prompt, *, session=None, effort=None, lean=None, env=(), settings=None,
          extra_args=(), placeholder="{prompt}", resume=None):
    """The full argv: `env` with the kit's variables, the program with its effort, session id, lean
    flags and one --settings JSON (Claude only), extra args, then the prompt (in place of
    `{prompt}` when the base has it, else last).

    Returns (argv, info) where info says what was applied."""
    if not base or not isinstance(base, list):
        raise AdapterError("empty argv")
    prog = program_of(base)
    ad = adapter(prog)
    argv = apply_effort(base, effort)
    envs = list(env)
    applied = {"program": prog, "session_id": False, "lean": False}
    if prog == "claude":
        if argv[0] == "claude":
            argv[0] = claude_path()
        all_settings = dict(settings or {})
        flags = []
        if lean is not None:
            e, flags, s = lean_parts(role, lean)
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
        if all_settings:
            argv += ["--settings", json.dumps(all_settings, separators=(",", ":"))]
        tools = None
        if "--tools" in flags:
            i = flags.index("--tools")
            tools, flags = flags[i:i + 2], flags[:i] + flags[i + 2:]
        argv += [f for f in flags if f not in argv]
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
