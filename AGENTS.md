# AGENTS.md

Context for AI coding agents working in this repository.

## Skills and the website

The skills live in one provider-neutral folder, `skills/<name>/SKILL.md`, following the
[Agent Skills](https://agentskills.io) standard (frontmatter `name` must equal the folder name). Provider
packages are thin manifests that point at it and must never hold a copy of a skill:

```text
skills/                       common skills (SKILL.md, scripts/, reference files)
.claude-plugin/               Claude Code: plugin.json, marketplace.json
.codex-plugin/plugin.json     Codex
.antigravity-plugin/plugin.json  Antigravity
plugin.json                   Agent Plugins 1.0 (Mistral Vibe; skills/ auto-discovered)
                              DeepSeek: no plugin format, README documents copying skills/
site/index.html               website
```

When adding a provider or bumping the version, keep the `version` in every manifest in step.
The project website is `site/index.html` (served at skills.phelanenda.com).

Any change to the skill set must also update the website in the same change. That means adding,
removing or renaming a skill, and changing the behaviour or description of a skill. Update the skill
list (the `SKILLS` array and the skill count in the "Skills" section), the lifecycle stage text, the
install steps and commands, and any other copy that describes the changed skill. Keep `README.md` in
step too.
