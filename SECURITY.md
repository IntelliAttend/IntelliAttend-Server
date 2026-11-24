# Security Policy

## Reporting a vulnerability

Do **not** open a public issue. Contact the repository owner directly
(@BalaSeethaRamanjaneyulu) with:
- a description and impact,
- steps to reproduce,
- any relevant logs (redact credentials).

## Credential handling

**Never commit credentials.** The following are gitignored and must stay that way:

```
*credentials*.json
serviceAccountKey.json
.env
*.pem / *.p12 / *.jks
```

Production secrets live in **GitHub Actions repository secrets** and are written to the
deploy target at deploy time. See `.github/workflows/deploy-do.yml`:

| Secret | Purpose |
|---|---|
| `SERVICE_ACCOUNT_KEY` | Firebase service account, written to `/opt/intelliattend/backend/serviceAccountKey.json` |
| `JWT_SECRET`, `QR_SECRET_KEY`, `RESET_TOKEN_SECRET` | Token signing |
| `DATABASE_URL`, `POSTGRES_PASSWORD` | Database |
| `REDIS_PASSWORD` | Redis auth |
| `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_ACCOUNT_ID` | Object storage |
| `DO_SSH_KEY`, `DO_HOST`, `DO_USER` | Deployment target |

Locally, use `.env.dev.example` / `.env.example` as templates. Never copy production
values into a working tree.

---

## ⚠️ Known history exposure — action required

A Firebase **service-account private key** was committed in this repository's history:

- File: `backend/firebase-credentials.json`
- Added: `04a96beb`, removed from the tree: `89cea8c2` (2026-06-11)
- Project: `intelliattend-a2564`
- Key id: `7f2846438cb144735e1e266d0cb4d626697f2548`
- Status: **disabled**; the exposed admin key `0692e0bc...` was also revoked in 2026-11. Production now uses `intelliattend-3745-prod`.

The file is gone from `HEAD` and is gitignored, **but it remains in git history**.
Anyone with repository access — now or in the future — can recover it.

**Required action (owner):** confirm this key has been **revoked/rotated** in Google
Cloud IAM. If it has not been, revoke it and issue a new one, then update the
`SERVICE_ACCOUNT_KEY` repository secret.

This matters most before ever changing repository visibility. Making a repository
public publishes its entire history permanently and irrevocably — including this file.

The same applies to several `.env` files present in early commits
(`VITE_FIREBASE_*` values). Those are Firebase *client* config (public by design) and
are lower risk; they are not credentials.

### If history must be rewritten

Removing the blob requires `git filter-repo` across all branches and tags, then a
force-push, and **every clone must be re-cloned**. Treat rotating the credential as the
primary fix; history rewriting is secondary hygiene.

---

## Branch protection

Branch protection and repository rulesets require **GitHub Pro/Team** for private
repositories. This organization is on the **free** plan, so neither is enabled.

As a compensating control, every deploying repository verifies `school-main` pushes by
**git ancestry** rather than commit-message text:

```
merge commit must contain origin/school-dev   -> allowed
single-parent commit with (#hotfix) in SUBJECT -> allowed
anything else                                  -> rejected, deploy fails
```

This guard lives in the deploy workflow of each repository. It is the only server-side
control on `school-main` today. See `ENGINEERING_STANDARD.md` in the workspace root for
the full rationale.

---

## Secrets scanning

- `gitleaks` runs as a pre-commit hook in this repository.
- GitHub secret scanning / push protection requires a paid plan for private repos.
- CI runs `bandit` (Python SAST) and `pip-audit` / Trivy (dependency and container
  scanning). Findings that are fixable now block the `Security Gate` job.
