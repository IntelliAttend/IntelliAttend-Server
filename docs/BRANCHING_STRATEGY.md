# Branching Strategy — IntelliAttend-Server

> The full, step-by-step workflow is in
> [`DEVELOPER_WORKFLOW.md`](./DEVELOPER_WORKFLOW.md). This file is the short
> contract. Cross-repo rules: `~/IntelliAttend/CTO/02 Standards & Workflow/`.

## Branches

| Branch | Purpose | Deploys to |
|---|---|---|
| `school-dev` | Integration. **PR-only.** All feature work lands here first. | Staging droplet (isolated, `:8001`, synthetic data) |
| `school-main` | Production. **PR-only** except documented `(#hotfix)` emergency. | Production droplet (Docker Compose) |
| `feature/*`, `fix/*`, `docs/*`, `chore/*`, `hotfix/*` | Short-lived work branches off `school-dev` (hotfix off `school-main`) | nothing directly |

**There is no `staging` branch.** Staging is an *environment* deployed from
`school-dev` by `.github/workflows/deploy-staging.yml`. Its smoke suite is the
promotion gate before `school-main`.

## Flow

```
feature/* ──PR──> school-dev ──PR──> school-main
                      │                  │
                 staging deploy      production deploy
                 + smoke gate        (waits for final CI)
                                          │
                                    backport PR ──> school-dev
```

## Rules

1. Always `git fetch origin` and pull `school-dev` before creating a branch.
   Your local `school-main` is often behind — never branch from it.
2. Run `./scripts/local_ci.sh` before every push. Green = push; red = fix.
3. Open a PR into `school-dev`. No direct pushes (`integration-guard` rejects
   them when GitHub Actions is working; while it is down, this is human discipline).
4. Staging smoke must be green before the PR to `school-main`.
5. Never push directly to `school-main`.
   Genuine emergency: put `(#hotfix)` **in the commit subject**, then port the
   fix back to `school-dev` the same day (bot does it when Actions works).
6. Migrations: local dev DB first; production upgrade is a manual step after deploy.
7. Merge feature branches are deleted after merging.

## Naming

`feature/<short-description>` · `fix/<short-description>` ·
`docs/<short-description>` · `chore/<short-description>` ·
`hotfix/<short-description>`

## Current exception: GitHub Actions billing

Actions jobs currently fail in seconds with a billing/spending-limit message.
There is no native branch protection on GitHub Free private repos — the guards
are CI jobs, so they are also down. Until billing is restored, use the manual
deploy + manual backport checklist in
[`DEVELOPER_WORKFLOW.md`](./DEVELOPER_WORKFLOW.md) and treat the human rules
above as the gate.

## Related tracked work

INT-73 (CI/CD trust repair), INT-72 (isolate production deploys),
INT-24 (make CI gates blocking). Link to these; do not duplicate them here.
