# Staging droplet — isolation and operations

Staging runs on its **own DigitalOcean droplet**, completely separate from production.

| Property | Value |
|---|---|
| Droplet | `intelliattend-staging` |
| Public IP | `165.22.208.135` |
| Region / size | `blr1` / `s-1vcpu-2gb` |
| SSH | key-only, root; firewall allows TCP 22 **only** from the operator IP |
| Firewall | `intelliattend-staging-ssh-only` (SSH in; TCP all + UDP/53 out) |
| UFW | default deny incoming, allow SSH from operator IP |
| API | `http://127.0.0.1:8001` **on the staging droplet only** (reach via SSH tunnel) |
| Firebase | `intelliattend-a2564` (dev-only, shared with development by decision) |
| Database | `intelliattend_school_staging` inside the isolated compose stack |
| Data | empty/synthetic only — never a production dump |

## Secrets (GitHub Actions, Server repo)

| Secret | Purpose |
|---|---|
| `STAGING_HOST` / `STAGING_USER` / `STAGING_SSH_KEY` | SSH to the staging droplet |
| `ENV_FILE_STAGING` | staging `.env` (random secrets, never production) |
| `FIREBASE_CREDENTIALS_STAGING` | dev/staging Firebase service-account key |

## Deploy

Push to `school-dev` (backend paths) → `deploy-staging.yml` rsyncs code, writes
env/key, builds the stack, runs `alembic upgrade head`, then health + smoke
checks. The run must be green before a `school-main` promotion.

## Security notes

- The DigitalOcean API token used to provision the droplet was shared in chat;
  **rotate it** after provisioning and remove it from `doctl` config.
- The legacy Firebase project still contains real user accounts — dev/staging
  data must be test-only; purge legacy accounts when no longer needed.
- The API port is intentionally **not** exposed publicly; use
  `ssh -L 8001:127.0.0.1:8001 root@165.22.208.135` to reach it locally.
