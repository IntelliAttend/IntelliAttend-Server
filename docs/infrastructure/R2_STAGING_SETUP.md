# Cloudflare R2 — Staging Setup & Verification

Staging and production are **separate worlds**: no shared bucket, no shared R2
API token, and no shared storage secret. The application fails closed when a
staging/production process is missing R2 configuration or resolves to the local
storage adapter.

## Naming convention

Buckets follow `intelliattend-<environment>-<purpose>` (lowercase letters,
digits, hyphens; 3–63 chars):

| Environment | Bucket | R2 API token | GitHub secrets |
|---|---|---|---|
| Staging | `intelliattend-staging-assets` | staging-only, scoped to this bucket | `STAGING_R2_ACCOUNT_ID`, `STAGING_R2_ACCESS_KEY_ID`, `STAGING_R2_SECRET_ACCESS_KEY`, `STAGING_R2_BUCKET_NAME` |
| Production | `intelliattend-assets` today; target name `intelliattend-production-assets` at the production cutover | production-only, scoped to the production bucket | `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_NAME` (written by `deploy-do.yml` / production CI) |
| Local dev | none | none | explicit `STORAGE_ADAPTER=local` in `backend/.env` |

Staging must never use a production bucket or a production token.
`scripts/staging_render_env.py` requires `intelliattend-staging-<purpose>`, and
`backend/app/core/config.py` rejects `STORAGE_ADAPTER=local` in staging and
production, rejects production bucket names in staging, and rejects
`intelliattend-staging-*` buckets in production.

## 1. Staging bucket (provisioned)

Bucket `intelliattend-staging-assets` exists in Cloudflare (APAC, Standard).
CORS is tracked in [`docs/infrastructure/r2/staging-cors.json`](r2/staging-cors.json)
and allows only the staging AdminPanel origin to `GET`/`HEAD` presigned URLs.

To recreate or verify it with an authenticated `wrangler`:

```bash
wrangler whoami
wrangler r2 bucket list
wrangler r2 bucket info intelliattend-staging-assets
wrangler r2 bucket create intelliattend-staging-assets --location apac
wrangler r2 bucket cors set intelliattend-staging-assets \
  --file docs/infrastructure/r2/staging-cors.json --force
wrangler r2 bucket cors list intelliattend-staging-assets
```

## 2. Staging R2 API token (bucket-scoped)

Create a token scoped **only** to `intelliattend-staging-assets` in the
Cloudflare dashboard: **R2 Object Storage → Overview → Manage R2 API Tokens →
Create API Token**, permission **Object Read & Write**, bucket scope
`intelliattend-staging-assets` (do not choose "all buckets"). Copy the Access
Key ID and Secret Access Key; the secret is shown once. Never reuse the
production token.

## 3. GitHub secrets for staging

Set these four repository secrets on `IntelliAttend/IntelliAttend-Server`
(they are referenced only by `.github/workflows/deploy-staging.yml`):

| Secret | Value |
|---|---|
| `STAGING_R2_ACCOUNT_ID` | Cloudflare account ID (same account, staging bucket scope) |
| `STAGING_R2_BUCKET_NAME` | `intelliattend-staging-assets` |
| `STAGING_R2_ACCESS_KEY_ID` | staging-only token access key ID |
| `STAGING_R2_SECRET_ACCESS_KEY` | staging-only token secret access key |

```bash
gh secret set STAGING_R2_ACCOUNT_ID --repo IntelliAttend/IntelliAttend-Server
gh secret set STAGING_R2_BUCKET_NAME --repo IntelliAttend/IntelliAttend-Server
gh secret set STAGING_R2_ACCESS_KEY_ID --repo IntelliAttend/IntelliAttend-Server
gh secret set STAGING_R2_SECRET_ACCESS_KEY --repo IntelliAttend/IntelliAttend-Server
```

`ENV_FILE_STAGING` no longer needs R2 values; if it contains any, the deploy
renderer replaces them with the secrets above and always emits
`STORAGE_ADAPTER=r2`.

## 4. Deploy and verify

`Deploy to Staging` runs these gates before smoke tests:

1. **Validate staging R2 secrets** — `scripts/staging_render_env.py --check`
   fails immediately if any `STAGING_R2_*` secret is missing or the bucket is
   not a staging-only `intelliattend-staging-*` bucket.
2. **Install staging env** — injects `STORAGE_ADAPTER=r2` and the staging R2
   values into `/opt/intelliattend-staging/backend/.env.staging`.
3. **Verify Cloudflare R2 round-trip on staging** — runs inside the live
   `api-staging` container:
   `python scripts/verify_r2_storage.py --expect-environment staging`.
   It asserts the adapter is `R2Store` and performs a real
   put → head → get → presigned HTTPS GET → delete → head(absent) round-trip.
   Credentials, account ID and signed URLs are never printed.

Manual check on the staging droplet:

```bash
docker exec intelliattend-api-staging \
  python scripts/verify_r2_storage.py --expect-environment staging
```

Expected output:

```text
R2 VERIFICATION PASSED: env=staging bucket=intelliattend-staging-assets checks=put,head,get,presigned_get,delete,head_absent
```

The platform storage status endpoint (`GET /api/v1/platform/storage/r2/status`,
super-admin only) should report `configured: true` and `status: ok`.

## 5. Production cutover (later, after staging is proven)

Keep production on its existing bucket until a deliberate migration:

1. Create the convention-named production bucket `intelliattend-production-assets`
   and production-only scoped token; migrate existing objects and update the
   production secret/env atomically.
2. Add the same `verify_r2_storage.py --expect-environment production` gate to
   the production deploy workflow.
3. Never copy staging credentials or staging objects into production.
