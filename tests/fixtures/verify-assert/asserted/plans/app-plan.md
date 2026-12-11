---
type: plan
title: Deploy app x
status: draft
created: 2026-12-11
spec: "[[app-spec]]"
tasks: "[[app-tasks]]"
---

# Plan: Deploy app x

## Overview
One task adds the Deployment manifest; the existing CI job applies it on merge.

## Architecture decisions
- The existing CI job on `main` does the rollout, so the task changes only `k8s/`.

## Tasks
| ID | Title | Needs | Worker | Repo | Size | Tier | Gate |
|---|---|---|---|---|---|---|---|
| [[app-briefs/T1\|T1]] | Add the Deployment for app x | none | - | `../app` | XS | haiku:medium | pr |

## Coverage
| Spec acceptance criterion | Task |
|---|---|
| After merge, a pod labelled `app=x` exists | T1 |

## Risks and mitigations
| Risk | Impact | Mitigation |
|---|---|---|
| The image cannot be pulled | The rollout fails | The CI job fails and the task blocks |

## Open questions
- None.
