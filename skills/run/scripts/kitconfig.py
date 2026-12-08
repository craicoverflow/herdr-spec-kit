"""The machine-local herdr-spec-kit config, read once by each script call.

Path: $HSK_CONFIG, else $XDG_CONFIG_HOME/herdr-spec-kit/config.toml, else
~/.config/herdr-spec-kit/config.toml. A missing file means every default. TOML needs Python
3.11+ (tomllib) or the tomli package; without either, a missing or empty file still works.
Standard library only, Python 3.9+.
"""

import os

EFFORTS = ("low", "medium", "high", "xhigh", "max")
ROLES = ("spec", "idea", "planner", "spec-review", "plan-review", "code-review", "triage", "worker")
BILLING = ("subscription", "api", "cursor")

DEFAULTS = {
    "agent_timeout_minutes": 60,
    "tiers": {"haiku": {"model": "haiku"}, "sonnet": {"model": "sonnet"}, "opus": {"model": "opus"}},
    "planner": {"model": "sonnet", "effort": "high"},
    "triage": {"model": "sonnet", "effort": "low"},
    "spec": {"model": "opus", "effort": "medium"},
    # The idea agent of relay.md: not a config table of its own yet.
    "idea": {"model": "sonnet", "effort": "high"},
    "review": {"argv": ["claude", "--model", "sonnet", "--effort", "medium"]},
    "workers": {"extra_args": []},
    "layout": {"agent_tabs": True},
    "gates": {"pr": {"timeout_minutes": 120}},
    "ledger": {"billing": "api"},
    "lean": {"connectors": False, "skill_budget": 1500, "exclude_dynamic": True, "strict_mcp": False},
}


class ConfigError(Exception):
    pass


def config_path():
    if os.environ.get("HSK_CONFIG"):
        return os.path.expanduser(os.environ["HSK_CONFIG"])
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "herdr-spec-kit", "config.toml")


def config_dir():
    return os.path.dirname(config_path())


def load(path=None):
    """The parsed config, or {} when there is no file."""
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
    def __init__(self, data=None):
        self.data = load() if data is None else data

    def get(self, *path):
        """The value at path, else the default, else None."""
        for source in (self.data, DEFAULTS):
            cur = source
            for key in path:
                if not isinstance(cur, dict) or key not in cur:
                    cur = None
                    break
                cur = cur[key]
            if cur is not None:
                return cur
        return None

    def role_model(self, role):
        """(model, effort) for a role agent the kit starts."""
        table = {"spec": "spec", "idea": "idea", "planner": "planner", "triage": "triage"}[role]
        effort = self.get(table, "effort")
        if effort is not None and effort not in EFFORTS:
            raise ConfigError("[%s] effort must be one of %s" % (table, ", ".join(EFFORTS)))
        return self.get(table, "model"), effort

    def tier_model(self, tier):
        return self.get("tiers", tier, "model") or tier

    def billing(self):
        b = self.get("ledger", "billing")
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
        per = top.get(role)
        if isinstance(per, dict):
            out.update(per)
        for key in ("connectors", "exclude_dynamic", "strict_mcp"):
            if not isinstance(out.get(key), bool):
                raise ConfigError("[lean] %s must be true or false" % key)
        budget = out.get("skill_budget")
        if isinstance(budget, bool) or not isinstance(budget, int) or budget < 0:
            raise ConfigError("[lean] skill_budget must be a whole number (0: leave it unset)")
        return out

    def agent_tabs(self):
        return self.get("layout", "agent_tabs") is not False

    def timeout_minutes(self):
        v = self.get("agent_timeout_minutes")
        return v if isinstance(v, (int, float)) and v > 0 else 60
