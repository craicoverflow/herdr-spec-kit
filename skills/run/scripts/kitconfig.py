"""The machine-local herdr-spec-kit config, read once by each script call.

Path: $HSK_CONFIG, else $XDG_CONFIG_HOME/herdr-spec-kit/config.toml, else
~/.config/herdr-spec-kit/config.toml. A missing file means every default. TOML needs Python
3.11+ (tomllib) or the tomli package; without either, a missing or empty file still works.
Standard library only, Python 3.9+.
"""

import json
import os

EFFORTS = ("low", "medium", "high", "xhigh", "max")
ROLES = ("spec", "idea", "planner", "spec-review", "plan-review", "code-review", "triage", "worker")
CACHE_TTLS = ("5m", "1h")
# The person's own session, printed by `hsk coordinator`. It is not an agent the kit starts, so it is
# not in ROLES, but [lean.coordinator] overrides its lean start like any role's.
COORDINATOR = "coordinator"
# Lean defaults that differ for one role. They sit above [lean] and below [lean.<role>], because the
# config skill writes every [lean] key out. The coordinator keeps its skills list whole (the person
# types kit skills there) and its dynamic sections, and drops MCP servers.
ROLE_LEAN = {COORDINATOR: {"skill_budget": 0, "exclude_dynamic": False, "strict_mcp": True}}
BILLING = ("subscription", "api", "cursor")

DEFAULTS = {
    "cost": "balanced",  # PRESETS
    "agent_timeout_minutes": 60,
    "tiers": {"haiku": {"model": "haiku"}, "sonnet": {"model": "sonnet"}, "opus": {"model": "opus"}},
    # The person's own session. model unset: the haiku tier's.
    "coordinator": {"effort": "low"},
    "planner": {"model": "sonnet", "effort": "high"},
    "triage": {"model": "haiku", "effort": "medium"},
    "spec": {"model": "opus", "effort": "medium"},
    # The idea agent of relay.md: not a config table of its own yet.
    "idea": {"model": "sonnet", "effort": "high"},
    "review": {"argv": ["claude", "--model", "sonnet", "--effort", "medium"]},
    # code_mode: false (never), "task" (tasks whose line says `code on`), true (every worker, except
    # tasks whose line says `code off`). Claude Code's experimental Code Mode (docs/spike-code-mode.md).
    "workers": {"extra_args": [], "code_mode": False, "carry_max_pct": 55, "carry_max_tokens": 65000},
    "layout": {"agent_tabs": True},
    "gates": {"pr": {"timeout_minutes": 120}},
    # billing: no default here; Config.billing() reads it from the login (login_billing).
    "ledger": {},
    # tools: true is each role's default --tools list (adapters.ROLE_TOOLS), false no --tools flag, a
    # list of tool names replaces the list.
    "lean": {"connectors": False, "skill_budget": 1500, "exclude_dynamic": True, "strict_mcp": False,
             "tools": True},
    # The prompt cache lifetime each agent is started with (CLAUDE_CODE_PROMPT_CACHE_TTL), set on every
    # login: an hour for roles that wait on the person or a review round, 5 minutes for the rest.
    "cache": {"spec": "1h", "idea": "1h", "planner": "1h", "worker": "5m", "spec-review": "5m",
              "plan-review": "5m", "code-review": "5m", "triage": "5m"},
    # Bounds on an unattended run. stop_task_over_budget: end a worker at 3x its brief's budget instead of only
    # saying so; idle_hours: how long a run may sit unchanged before tick stops watching it.
    "run": {"stop_task_over_budget": False, "idle_hours": 24, "max_dynamic_tasks": 5, "use_gh_events": False},
}

# The command of each reviewer CLI the person can pick, unless [review.commands] names another.
REVIEW_COMMANDS = {
    "claude": ["claude", "--model", "{model}"],
    "agy": ["agy", "--model", "{model}", "--prompt-interactive", "{prompt}"],
    "agent": ["agent", "--model", "{model}"],
}

# `cost`: one word for the models and efforts of the agents the kit starts. An explicit key beats it; it
# leaves out workers (the planner sizes each task), the tiers and the coordinator. balanced is DEFAULTS.
PRESETS = {
    "lean": {"planner": {"model": "sonnet", "effort": "medium"}, "spec": {"model": "sonnet", "effort": "medium"},
             "idea": {"model": "sonnet", "effort": "medium"},
             "review": {"argv": ["claude", "--model", "sonnet", "--effort", "low"]}},
    "balanced": {},
    "quality": {"planner": {"model": "opus", "effort": "high"}, "spec": {"model": "opus", "effort": "high"},
                "idea": {"model": "opus", "effort": "high"}, "triage": {"model": "sonnet", "effort": "medium"},
                "review": {"argv": ["claude", "--model", "opus", "--effort", "medium"]}},
}
DEPTHS = ("low", "medium", "high", "xhigh", "max")  # how deep the spec agent interviews


# Signs that Claude Code bills by the token: an API key, a gateway token or a cloud provider.
API_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
           "CLAUDE_CODE_USE_FOUNDRY")
MANAGED_SETTINGS = ("/etc/claude-code/managed-settings.json",
                    "/Library/Application Support/ClaudeCode/managed-settings.json")


def _json(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _on(value):
    return str(value or "").strip().lower() not in ("", "0", "false", "no", "off")


def login_billing(env=None, cwd=None):
    """`api` when Claude Code bills by the token here, else `subscription`.

    `api` signs: one of API_ENV set in the environment or in a settings file's `env`, an
    `apiKeyHelper` in a settings file, or a Console API key saved by /login (`primaryApiKey`).
    Settings files: the user's, the project's (cwd) and the managed ones."""
    env = os.environ if env is None else env
    if any(_on(env.get(k)) for k in API_ENV):
        return "api"
    home = env.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    cwd = cwd or os.getcwd()
    files = [os.path.join(home, "settings.json"), os.path.join(cwd, ".claude", "settings.json"),
             os.path.join(cwd, ".claude", "settings.local.json")] + list(MANAGED_SETTINGS)
    for path in files:
        d = _json(path)
        if d.get("apiKeyHelper"):
            return "api"
        e = d.get("env") if isinstance(d.get("env"), dict) else {}
        if any(_on(e.get(k)) for k in API_ENV):
            return "api"
    state = os.path.join(home, ".claude.json") if env.get("CLAUDE_CONFIG_DIR") else os.path.expanduser("~/.claude.json")
    if _json(state).get("primaryApiKey"):
        return "api"
    return "subscription"


def claude_state_path(env=None):
    """Claude Code's own state file (~/.claude.json, or .claude.json in CLAUDE_CONFIG_DIR)."""
    env = os.environ if env is None else env
    if env.get("CLAUDE_CONFIG_DIR"):
        return os.path.join(env["CLAUDE_CONFIG_DIR"], ".claude.json")
    return os.path.expanduser("~/.claude.json")


# The key Claude Code writes once the person picks "Yes, turn on Code Mode" (2.1.341, spike probe 1).
CODE_MODE_CONSENT = "codeModeCaveatsAcceptedV1"


def code_mode_accepted(env=None):
    """Whether the person has accepted Code Mode's opt-in dialog. Until they have, every Code Mode start
    opens that dialog, which hc cannot see (status null, not blocked) and whose default is No. Read only:
    the kit never writes this file."""
    return _json(claude_state_path(env)).get(CODE_MODE_CONSENT) is True


class ConfigError(Exception):
    pass


OVERRIDE_ROLES = ("spec", "planner", "idea")


def parse_overrides(text):
    """{role: (model, effort)} for OVERRIDE_ROLES from `key=value` pairs; None for what is not set.

    `effort=<e>` sets every role's effort; `<role>=<effort>|<model>|<model>:<effort>` sets one role and
    beats `effort=`. A repeated key: the last one wins."""
    every, per = None, {}
    for pair in text.split():
        key, eq, value = pair.partition("=")
        model, colon, effort = value.partition(":")
        if not colon and model in EFFORTS:
            model, effort = None, model
        if not eq:
            why = "not key=value"
        elif key != "effort" and key not in OVERRIDE_ROLES:
            why = "the key must be effort, %s" % " or ".join(OVERRIDE_ROLES)
        elif key == "effort" and value not in EFFORTS:
            why = "effort must be one of %s" % ", ".join(EFFORTS)
        elif not value or model == "" or (colon and not effort):
            why = "empty model or effort"
        elif colon and effort not in EFFORTS:
            why = "effort must be one of %s" % ", ".join(EFFORTS)
        else:
            why = None
        if why:
            raise ConfigError("bad override %s: %s" % (pair, why))
        if key == "effort":
            every = value
        else:
            per[key] = (model, effort or None)
    out = {}
    for role in OVERRIDE_ROLES:
        model, effort = per.get(role, (None, None))
        out[role] = (model, effort or every)
    return out


def config_path():
    if os.environ.get("HSK_CONFIG"):
        return os.path.expanduser(os.environ["HSK_CONFIG"])
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "herdr-spec-kit", "config.toml")


def config_dir():
    return os.path.dirname(config_path())


ENV_JSON = "HSK_CONFIG_JSON"


def load(path=None):
    """The parsed config, or {} when there is no file.

    An agent the kit started gets the coordinator's parsed config in HSK_CONFIG_JSON, so commands run
    inside it need no TOML reader (Python 3.9 and 3.10 have none built in)."""
    if path is None and os.environ.get(ENV_JSON):
        try:
            data = json.loads(os.environ[ENV_JSON])
        except ValueError:
            raise ConfigError("%s is not JSON" % ENV_JSON)
        if not isinstance(data, dict):
            raise ConfigError("%s is not a JSON object" % ENV_JSON)
        return data
    path = path or config_path()
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise ConfigError("cannot read %s: %s" % (path, e.strerror))
    if not data.strip():
        return {}
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            raise ConfigError("reading %s needs Python 3.11+ or the tomli package" % path)
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError("cannot read %s: %s" % (path, e))


class Config:
    """The config, read on first use: commands that never ask for a value never read the file."""

    def __init__(self, data=None):
        self._data = data

    @property
    def data(self):
        if self._data is None:
            self._data = load()
        return self._data

    def get(self, *path):
        """The value at path, else the `cost` preset's, else the default, else None."""
        for source in (self.data, self.preset(), DEFAULTS):
            cur = source
            for key in path:
                if not isinstance(cur, dict) or key not in cur:
                    cur = None
                    break
                cur = cur[key]
            if cur is not None:
                return cur
        return None

    def preset(self):
        cost = self.data.get("cost", "balanced")
        if not isinstance(cost, str) or cost not in PRESETS:
            raise ConfigError("cost must be one of %s" % ", ".join(PRESETS))
        return PRESETS[cost]

    def spec_depth(self, effort=None):
        """The interview depth the spec agent recommends: [spec] depth, else the effort given for this start,
        else [spec] effort (what set the depth before the two had names of their own), else medium. A preset
        sets thinking only, so its effort does not count."""
        table = self.data.get("spec")
        table = table if isinstance(table, dict) else {}
        for value in (table.get("depth"), effort, table.get("effort")):
            if value is not None:
                if value not in DEPTHS:
                    raise ConfigError("[spec] depth must be one of %s" % ", ".join(DEPTHS))
                return value
        return "medium"

    def role_model(self, role):
        """(model, effort) for a role agent the kit starts."""
        table = {"spec": "spec", "idea": "idea", "planner": "planner", "triage": "triage",
                 COORDINATOR: COORDINATOR}[role]
        effort = self.get(table, "effort")
        if effort is not None and effort not in EFFORTS:
            raise ConfigError("[%s] effort must be one of %s" % (table, ", ".join(EFFORTS)))
        return self.get(table, "model"), effort

    def planner_argv(self):
        """[planner] argv: the command that starts the planner on another agent CLI, or None (claude)."""
        argv = self.get("planner", "argv")
        if argv is None:
            return None
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
            raise ConfigError("[planner] argv must be a non-empty list of strings")
        if sum(a.count("{prompt}") for a in argv) > 1:
            raise ConfigError("[planner] argv may hold {prompt} at most once")
        return list(argv)

    def worker_argv(self):
        """[workers] argv: the command that starts workers on another agent CLI, or None (claude)."""
        workers = self.data.get("workers", {})
        if not isinstance(workers, dict):
            raise ConfigError("[workers] must be a table")
        argv = self.get("workers", "argv")
        if argv is None:
            return None
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
            raise ConfigError("[workers] argv must be a non-empty list of strings")
        if sum(a.count("{prompt}") for a in argv) > 1:
            raise ConfigError("[workers] argv may hold {prompt} at most once")
        return list(argv)

    def review_table(self, name):
        """[review.<name>] as written, {} when absent."""
        review = self.data.get("review", {})
        if not isinstance(review, dict):
            raise ConfigError("[review] must be a table")
        table = review.get(name, {})
        if not isinstance(table, dict):
            raise ConfigError("[review.%s] must be a table" % name)
        return table

    def review_commands(self):
        """{CLI: command} for the person's reviewers: the built-ins, then [review.commands]."""
        out = {cli: list(argv) for cli, argv in REVIEW_COMMANDS.items()}
        for cli, argv in self.review_table("commands").items():
            if not cli:
                raise ConfigError("[review.commands] holds an empty CLI name")
            if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
                raise ConfigError("[review.commands] %s must be a non-empty list of strings" % cli)
            if sum(a.count("{prompt}") for a in argv) > 1:
                raise ConfigError("[review.commands] %s may hold {prompt} at most once" % cli)
            if "{model}" in argv[0]:
                raise ConfigError("[review.commands] %s: the program cannot be {model}" % cli)
            out[cli] = list(argv)
        return out

    def review_entries(self):
        """[(row, model, effort)] of [review.models], in config order. Only claude's entries name an
        effort, as `<model>:<effort>`; any other CLI's entry is its model as written."""
        commands, out = self.review_commands(), []
        for cli, entries in self.review_table("models").items():
            if not cli or "/" in cli:
                raise ConfigError("[review.models] %r: a CLI name is not empty and holds no /" % cli)
            if cli not in commands:
                raise ConfigError("[review.models] %s: unknown CLI; give its command in [review.commands]" % cli)
            if not isinstance(entries, list) or not all(isinstance(e, str) and e for e in entries):
                raise ConfigError("[review.models] %s must be a list of non-empty strings" % cli)
            for i, entry in enumerate(entries):
                if entry in entries[:i]:
                    raise ConfigError("[review.models] %s lists %s twice" % (cli, entry))
                model, effort = entry, None
                if cli == "claude" and ":" in entry:
                    model, _, effort = entry.rpartition(":")
                    if effort not in EFFORTS:
                        raise ConfigError("[review.models] claude %s: effort must be one of %s"
                                          % (entry, ", ".join(EFFORTS)))
                    if not model:
                        raise ConfigError("[review.models] claude %s names no model" % entry)
                out.append(({"id": "%s/%s" % (cli, entry), "cli": cli, "label": entry}, model, effort))
        return out

    def review_models(self):
        """[{id, cli, label}] the person can pick a reviewer from; [] without [review.models]."""
        return [row for row, _, _ in self.review_entries()]

    def load_review_models(self):
        """(review_models(), None), or ([], why) so that a bad list never fails `hsk report`."""
        try:
            return self.review_models(), None
        except ConfigError as e:
            return [], str(e)

    def resolve_review_model(self, model_id):
        """The row of `model_id` with its model, effort and argv; {prompt} is left in for the caller.
        A person picks it, so any effort goes."""
        for row, model, effort in self.review_entries():
            if row["id"] == model_id:
                argv = [a.replace("{model}", model) for a in self.review_commands()[row["cli"]]]
                if effort:
                    argv += ["--effort", effort]
                return dict(row, model=model, effort=effort, argv=argv)
        raise ConfigError("%s is not in [review.models]" % model_id)

    def default_review_label(self):
        """`<program> <model>` of [review] argv, or just the program when it names no model."""
        argv = self.get("review", "argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
            raise ConfigError("[review] argv must be a non-empty list of strings")
        model = None
        for i, a in enumerate(argv):
            if a == "--model" and i + 1 < len(argv):
                model = argv[i + 1]
            elif a.startswith("--model="):
                model = a[len("--model="):]
        program = os.path.basename(argv[0])
        return "%s %s" % (program, model) if model else program

    def tier_model(self, tier):
        return self.get("tiers", tier, "model") or tier

    def billing(self):
        """`[ledger] billing` if set, else what the login says (login_billing)."""
        b = self.get("ledger", "billing")
        if b is None:
            return login_billing()
        if b not in BILLING:
            raise ConfigError("[ledger] billing must be one of %s" % ", ".join(BILLING))
        return b

    def lean(self, role):
        """The lean-start settings for a role: [lean], then [lean.<role>] on top."""
        out = dict(DEFAULTS["lean"])
        top = self.data.get("lean") if isinstance(self.data.get("lean"), dict) else {}
        for k, v in top.items():
            if not isinstance(v, dict):
                out[k] = v
        out.update(ROLE_LEAN.get(role, {}))
        per = top.get(role)
        if isinstance(per, dict):
            out.update(per)
        for key in ("connectors", "exclude_dynamic", "strict_mcp"):
            if not isinstance(out.get(key), bool):
                raise ConfigError("[lean] %s must be true or false" % key)
        budget = out.get("skill_budget")
        if isinstance(budget, bool) or not isinstance(budget, int) or budget < 0:
            raise ConfigError("[lean] skill_budget must be a whole number (0: leave it unset)")
        tools = out.get("tools")
        if not isinstance(tools, bool):
            if (not isinstance(tools, list) or not tools
                    or not all(isinstance(t, str) and t and not any(c in t for c in ", \t") for t in tools)):
                raise ConfigError("[lean] tools must be true (the role's list), false (no --tools) or a non-empty "
                                  "list of tool names such as [\"Bash\", \"Read\"]")
        return out

    def cache_ttl(self, role):
        """The prompt cache lifetime a role's agent starts with: [cache] <role>, else the default."""
        table = self.data.get("cache", {})
        if not isinstance(table, dict):
            raise ConfigError("[cache] must be a table of role = \"5m\" or \"1h\"")
        for k, v in table.items():
            if k not in ROLES:
                raise ConfigError("[cache] %s: not a role (roles: %s)" % (k, ", ".join(ROLES)))
            if v not in CACHE_TTLS:
                raise ConfigError("[cache] %s must be \"5m\" or \"1h\"" % k)
        return table.get(role) or DEFAULTS["cache"][role]

    def code_mode(self):
        """[workers] code_mode: False, True or "task"."""
        workers = self.data.get("workers", {})
        if not isinstance(workers, dict):
            raise ConfigError("[workers] must be a table")
        v = self.get("workers", "code_mode")
        if not isinstance(v, bool) and v != "task":
            raise ConfigError("[workers] code_mode must be false, true or \"task\"")
        return v

    def carry_limits(self):
        """([workers] carry_max_pct, [workers] carry_max_tokens): when a worker-group hand-over clears context."""
        workers = self.data.get("workers", {})
        if not isinstance(workers, dict):
            raise ConfigError("[workers] must be a table")
        pct = self.get("workers", "carry_max_pct")
        if isinstance(pct, bool) or not isinstance(pct, int) or not (1 <= pct <= 100):
            raise ConfigError("[workers] carry_max_pct must be a whole number from 1 to 100")
        tokens = self.get("workers", "carry_max_tokens")
        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens <= 0:
            raise ConfigError("[workers] carry_max_tokens must be a positive whole number")
        return pct, tokens

    def run(self, key):
        """A [run] value, type-checked: a number for idle_hours (>= 0), a whole number for max_dynamic_tasks
        (>= 0), true or false for the rest."""
        table = self.data.get("run", {})
        if not isinstance(table, dict):
            raise ConfigError("[run] must be a table")
        v = self.get("run", key)
        if key == "idle_hours":
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                raise ConfigError("[run] %s must be a number, 0 or more" % key)
            return float(v)
        if key == "max_dynamic_tasks":
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                raise ConfigError("[run] max_dynamic_tasks must be a whole number, 0 or more")
            return v
        if key in ("stop_task_over_budget", "use_gh_events"):
            if not isinstance(v, bool):
                raise ConfigError("[run] %s must be true or false" % key)
            return v
        raise KeyError(key)

    def agent_tabs(self):
        return self.get("layout", "agent_tabs") is not False

    def timeout_minutes(self):
        v = self.get("agent_timeout_minutes")
        return v if isinstance(v, (int, float)) and v > 0 else 60
