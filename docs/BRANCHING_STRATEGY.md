# Branching Strategy

## Branches

| Branch | Purpose | Deploys To |
|---|---|---|
| `main` | Production — stable, tested, release-ready | Linux server (Docker Compose) via `intelliattend.balaseetharamanjaneyulu.com` |
| `dev` | Integration — feature work merged here first, then promoted to `main` | Mac localhost:8000 via `api-dev.balaseetharamanjaneyulu.com` |

## Workflow

```
feature/xxx  ──→  dev  ──→  main
                      ↑
                fix/xxx
```

1. Create feature/fix branches off `dev`
2. Open a PR into `dev` for review
3. After testing on `dev`, open a PR from `dev` → `main`
4. Only merge to `main` when stable

## Naming

- `feature/<short-description>` — new features
- `fix/<short-description>` — bug fixes
- `chore/<short-description>` — tooling, CI, maintenance

## Rules

- No direct commits to `main` — all changes go through PRs
- `main` should be protected in GitHub Settings (require PR review)
- Delete feature branches after merging
