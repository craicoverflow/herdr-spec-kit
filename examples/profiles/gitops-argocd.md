---
type: profile
tags: [argocd, gitops]
description: GitOps with Argo CD across app, config and platform repos
---

# GitOps with Argo CD

This is an example. Copy it to `~/.config/herdr-spec-kit/profiles/` or a `profiles/` folder beside `specs/` and adapt it; the kit never loads it from `examples/`.

## Spec

Add these sections to the spec. Each may be `n/a: <why>`.

1. **Topology.** Argo CD instance(s) and AppProjects; Applications and ApplicationSets with their generators; clusters and namespaces.
2. **Repos and paths.** A table of repo, role, paths, envs and PR order. Typically three roles: an app repo (code and image), a config repo (Helm values or Kustomize overlays per env), a platform repo (ApplicationSets, AppProjects, add-ons).
3. **Promotion and rollout.** The order of environments; who bumps image tags (a CI PR, Image Updater or Kargo); the sync policy (automatic or manual, prune, selfHeal); sync waves and hooks; Argo Rollouts analysis, if used.
4. **Blast radius.** Which apps change when a shared base, library chart or ApplicationSet template changes.
5. **Rollback.** The revert path under the sync policy; any irreversible steps, such as data changes or CRD removals.
6. **Secrets and access.** Which mechanism (External Secrets, Sealed Secrets, SOPS or a vault plugin); any RBAC or AppProject changes.
7. **Versions.** Kubernetes version per cluster; CRD, API and chart versions.
8. **Verification.** What is checked offline, at the PR, and after sync.

## Review

| Id | Check | Blocker when |
|----|-------|--------------|
| G1 | Topology | An env, cluster, Application or ApplicationSet that changes is not named with its repo path. |
| G2 | Promotion order | The order across repos and envs is missing; or prod could change before lower envs; or config could change before the image exists (use `needs T<n>@merged`). |
| G3 | Blast radius | A shared base, library chart or ApplicationSet template changes and the affected apps are not listed. |
| G4 | Rollback | There is no rollback path, or the path will not work under the sync policy. Argo CD will not roll back an app with automated sync, so the path is a git revert. |
| G5 | Verifiable | Criteria lack an offline check (render, schema, policy, diff) and a post-sync check (Synced + Healthy, or a named resource condition), each with a command. |
| G6 | Safety | There are plaintext secrets; prune or deletion behaviour is not stated; or CRD, AppProject, RBAC or sync-policy changes are not under "Ask first". |
| G7 | Versions | apiVersions, CRD versions or chart versions are unpinned, or not valid for each target cluster's Kubernetes version. |

## Plan

- One PR per repo per environment, in the spec's promotion order. A config change that needs a new image `needs` the app task `@merged`.
- Gates, cheapest first. Prefer the repo's own target, such as `make validate ENV=<env>`, when it has one.

| Stage | Command | Needs a cluster? | Notes |
|-------|---------|------------------|-------|
| `cmd:` render | `kustomize build overlays/<env>` or `helm template` | no | Fail on any error. Never print the whole render into the agent's context. |
| `cmd:` schema | `... \| kubeconform -strict -summary` with CRD schemas | no | |
| `cmd:` policy | `conftest test` or `kyverno apply` | no | Write house rules as policy: agents do not reliably follow rules written as prose. |
| `cmd:` deprecations | `pluto detect-files` or kubepug | no | Run once per target Kubernetes version. |
| `cmd:` rendered diff | `argocd-diff-preview` (Docker) | no cluster needed (a throwaway kind cluster with Argo CD, about 60-90 s) | Renders main and the branch with Argo CD itself. Supports ApplicationSets, Helm, Kustomize and multi-source apps. Writes `output/diff.md`. |
| `pr` | CI checks | no | Add a PR-comment bot such as kubechecks if the team runs one. |
| after merge | `argocd app wait -l <selector> --sync --health --timeout 900` | yes, read-only | Add `--hydrated` with the source hydrator. Use `kubectl argo rollouts status <rollout> --timeout 15m` for canaries. Never `argocd app sync` or `rollback` from an agent. |

- After each env's merge, add a `verify cmd:` on the task (the kit's post-merge verify segment) with the `argocd app wait` line above. It needs a read-only Argo CD login.
- A check you will reuse can be a check card (`verify check:<card> <args>`) instead. `config.example.toml` has commented `[kb] deny` patterns that stop a `kubectl` script printing secret values: copy them into your config. They are a heuristic, not a guarantee.
- Code review reads the rendered diff, not the template. For config-repo PRs the reviewer gets `output/diff.md` and the brief; trim a large diff to a per-app summary first. A one-line change to a shared base can touch dozens of apps: the rendered diff shows that, the source diff hides it.
- Task kinds: `image-bump`, `values-change`, `overlay-add`, `promotion`, `appset-change`, `crd-upgrade`, `rbac-change`, `secret-wiring`, `sync-policy`.
- Risk for the sizing card: R=2 for prod paths, CRDs, AppProjects and RBAC. At least R=1 for paths that fan out: shared bases, ApplicationSets and library charts.
- Sizing starting points, until the ledger has data (the card still raises effort for risk and weak detection):
  - `image-bump`, `values-change`, `promotion`: `haiku:medium` with a render-and-diff gate.
  - `appset-change`: `sonnet:high` with an Opus advisor.
  - `crd-upgrade`: `opus:medium`.

  Apply them in a brief as `override: profile gitops-argocd.md: <hint>`.

## Build

Rules for briefs in config and platform repos.

- **Always:** render and validate every overlay or values file you touch; put the rendered-diff summary in the handoff; follow the spec's promotion order.
- **Ask first:** anything under prod paths; ApplicationSet templates or generators (they fan out); AppProjects, RBAC and CRDs; sync policy, sync waves, hooks and `ignoreDifferences`; deleting resources (prune).
- **Never:** `kubectl apply/edit/delete` against a cluster; `argocd app sync`, `rollback` or `delete`; committing plaintext Secrets or decrypted SOPS files; turning off selfHeal or prune, or adding `ignoreDifferences`, to make a diff go away.
- **Least privilege:** run workers without a writable kube context, for example with `KUBECONFIG` pointing at an empty file; give the post-merge check a read-only Argo CD account; if you use the Argo CD MCP server, set `MCP_READ_ONLY=true`; prefer the CLI anyway.
