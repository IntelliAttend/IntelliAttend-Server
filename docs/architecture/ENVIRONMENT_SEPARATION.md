# Environment separation (dev / staging / production)

Firebase projects, service-account keys, database names, data, and secrets are
**environment-scoped**. No artifact is shared between environments.

| Dimension | Local dev | Staging | Production |
|---|---|---|---|
| Firebase project | `intelliattend-a2564` (dev) | `intelliattend-a2564` (shared non-prod, by decision) | **`intelliattend-3745-prod`** |
| Firebase admin key | dev service account | staging service account | production service account |
| Postgres database | `intelliattend_school_dev` / `intelliattend_dev` | `intelliattend_school_staging` | `intelliattend_school` |
| Data | synthetic only | synthetic only | real |
| API base URL | `localhost` / `api-dev` | staging host | `api.intelliattend.app` |
| Secrets source | local `.env` (gitignored) | `ENV_FILE_STAGING` GitHub secret | `ENV_FILE_PROD` GitHub secret |
| Backups | none committed | none committed | `/root/db-backups` on the droplet |
| Host | local Mac | dedicated staging droplet (SSH-only, API :8001) | production droplet |

## Rules

1. **Never copy a production Firebase service-account key to a laptop or to
   staging.** Dev/staging keys come from their own Firebase projects.
2. **Never restore a production database dump into local or staging.** Both
   start empty; apply migrations and seed synthetic data only.
3. Production credentials stay in GitHub Actions secrets and on the droplet.
   No credential value belongs in a tracked file, including docs.
4. `FIREBASE_PROJECT_ID` is supplied only by configuration. Code must not
   fall back to a hardcoded production project.
5. The deploy workflow stores backups **outside** `/opt/intelliattend`
   (`rsync --delete` wipes that tree), mode `0600`, verified with `gzip -t`.
6. Rotate the Firebase admin key on a schedule and immediately after any
   suspected exposure.

## Enforcement

`python3 scripts/audit_environment_separation.py` runs in CI on every PR and
push to `school-dev` / `school-main`. It fails when dev-facing configs contain
the production Firebase project or DB name, or when a service-account key or
database dump is tracked by Git.

Items requiring manual verification (not CI-enforceable): key file permissions
on the droplet (`0600`), Firebase project membership, and the absence of real
rows in dev/staging databases.
