---
type: spec
jira:
title:
status: draft
tags: []
created:
plan: "[[<name>-plan]]"
tasks: "[[<name>-tasks]]"
overrides: "<the brief's Overrides string>"
---

<!-- A section that does not apply: one line, "n/a: <why>". Point to AGENTS.md rather than restating it. Leave the `overrides` line out when the brief has no `Overrides:` line. -->

# Spec: <title>

One or two lines: what this is and why.

## Objective

### Problem

- What is wrong or missing today.

### Users

Who benefits.

### What it does

1. The behaviour, in numbered points.

## Decisions

1. **<Name>.** What was decided, and why.

## Commands

```text
Build:
Test:
Lint:
Dev:
```

## Project structure

```text
src/    → what lives here
tests/  → where tests go
```

## Code style

One real snippet showing the style, plus key conventions.

## Testing strategy

Framework, where tests live, which levels cover which concerns.

## Acceptance criteria

- [ ] A specific, testable condition.

## Verifying it live

How we will know it worked once it is live: what to look at, and the value that means success.

## Boundaries

- **Always:**
- **Ask first:**
- **Never:**

## Open questions

- Anything unresolved that needs the user.

## Out of scope

- What we are explicitly not doing.
