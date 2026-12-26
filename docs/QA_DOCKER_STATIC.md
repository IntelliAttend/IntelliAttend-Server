# Docker static verification (no daemon)

Docker daemon is unavailable on this machine (`/Users/bijjalasrisai/.colima/default/docker.sock: no such file or directory`). No image was built or started.

## Static checks performed
- `backend/Dockerfile` reviewed:
  - runtime-only `requirements.txt` (no dev/test tools), exact pins via `pip-compile`
  - system deps installed and apt lists removed in the same layer
  - non-root `appuser`
  - `HEALTHCHECK` on `/api/v1/health`
  - `uvicorn --host 0.0.0.0 --port 8000 --workers 4` with WS ping/timeout
- `docker compose config` results:
  - OK: `docker-compose.yml`, `docker-compose.local.yml`, `docker-compose.prod.yml`, `docker-compose.school-dev.yml`, `docker-compose.school-main.yml`
  - FAIL (expected local setup gaps, not code defects):
    - `docker-compose.dev.yml`: `.env.dev` missing
    - `docker-compose.local.host.yml`: `postgres` service has neither `image` nor `build`
    - `docker-compose.staging.yml`: `backend/.env.staging` missing (`POSTGRES_PASSWORD`, `REDIS_PASSWORD`)

`hadolint` is not installed; no image lint was run.

## Still unverified
- backend/frontend image build success
- container start and health inside the image
- dependency resolution from a clean image layer
- env-file injection and volume mounts at runtime
- compose network/DNS between api, db and redis

These require a running Docker daemon and the relevant env files.
