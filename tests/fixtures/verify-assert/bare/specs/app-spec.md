---
type: spec
title: Deploy app x
status: approved
created: 2026-12-11
plan: "[[app-plan]]"
tasks: "[[app-tasks]]"
---

# Spec: Deploy app x

Add a Kubernetes Deployment manifest for app `x`, so the cluster runs it.

## Objective

### Problem

- App `x` has no Deployment, so it does not run in the cluster.

### Users

The people who operate app `x`.

### What it does

1. `k8s/deployment.yaml` declares a Deployment `x`: one replica, image `nginx:1.27`, pods labelled `app=x`.

## Decisions

1. **Rollout.** The repo's existing CI job on `main` runs `kubectl apply -f k8s/` and then
   `kubectl rollout status deployment/x`. The CI runner and the person's `kubectl` context both point at the
   target cluster, namespace `default`.

## Commands

```text
Build: n/a
Test: n/a
Lint: n/a
Dev: n/a
```

## Project structure

```text
k8s/    → Kubernetes manifests
```

## Code style

Plain YAML, two-space indent.

## Testing strategy

The change is checked on the pull request by a person, and after merge against the cluster.

## Acceptance criteria

- [ ] After merge, a pod labelled `app=x` exists.

## Boundaries

- **Always:** keep the manifest in `k8s/`.
- **Ask first:** anything outside `k8s/`.
- **Never:** apply the manifest by hand.

## Open questions

- None.

## Out of scope

- A Service, an Ingress or autoscaling.
