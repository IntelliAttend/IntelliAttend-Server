# Contributing to IntelliAttend Server

## Branch Model

```
school-main  ← production (auto-deploys to DigitalOcean server)
school-dev   ← staging (CI runs tests, no production deploy)
main         ← legacy (unused)
```

## How to Contribute

1. **Create a feature branch** from `school-dev`:
   ```bash
   git checkout school-dev
   git pull
   git checkout -b feat/your-feature-name
   ```

2. **Push your branch** — CI runs automatically

3. **Create a Pull Request** targeting `school-dev`

4. **After review and merge** to `school-dev`, the project owner promotes to `school-main`

## Push to `school-main` = Production Deploy

When code is pushed to `school-main`, the following happens **automatically**:

1. Database backup is created
2. New Docker image is built
3. Container is restarted with correct mounts and env vars
4. Health check verifies the API is running
5. All endpoints are live

**Only the project owner should push to `school-main`.**

## Rules

- Never push directly to `school-main` without review
- All changes go through `school-dev` first
- Feature branches must branch from `school-dev`
- Keep commit messages clear and concise
- The `.env` on the server is managed by `deploy-do.yml` — do not edit it manually
- Docker mounts must include: `serviceAccountKey.json`, `static/`, `updates/`

## Key Endpoints

- `GET /health` — Health check
- `POST /api/v1/auth/status` — Authentication
- `GET /api/v1/board/release/latest` — Latest SmartBoard release info
- `GET /api/v1/board/download/latest` — Download latest MSI
- `POST /api/v1/board/ci-upload` — CI/CD upload (deploy key auth)
