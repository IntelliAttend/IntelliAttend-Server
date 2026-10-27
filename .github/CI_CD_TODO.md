# CI/CD & Security Setup To-Do List

## ✅ Completed

### CI/CD Pipeline
- [x] Create CI workflow (lint, type-check, test, security scan, Docker build)
- [x] Create CD workflow for DigitalOcean deployment (`deploy-do.yml`)
- [x] Create staging deployment workflow for PRs (`deploy-staging.yml`)
- [x] Create release workflow for versioning (`release.yml`)
- [x] Add Dependabot for automated dependency updates
- [x] Add CODEOWNERS for review requirements
- [x] Update all workflows to use `school-main` (production) and `school-dev` (development)

### Security
- [x] Create pre-commit hooks with Gitleaks, Bandit, and secret detection
- [x] Update `.gitignore` to block all sensitive files
- [x] Create security scanning workflow (`security.yml`)
- [x] Add branch protection documentation

---

## 🔄 In Progress

### GitHub Secrets Configuration
**Add these in Settings → Secrets and variables → Actions:**

| Secret | Value | Description |
|--------|-------|-------------|
| `DO_HOST` | `68.183.83.100` | DigitalOcean droplet IP |
| `DO_SSH_KEY` | *(your private SSH key)* | For deployment access |
| `JWT_SECRET` | *(generate with `openssl rand -hex 32`)* | Production JWT secret |
| `SENTRY_DSN` | `https://12b81f1c820d33ef2e043b4bfaf4f06d@o4511745898905600.ingest.de.sentry.io/4511745958608976` | Sentry error tracking |

### SSH Key Setup
```bash
# 1. Generate deploy key
ssh-keygen -t ed25519 -f ~/.ssh/deploy_key -N ""

# 2. Add to droplet
ssh-copy-id -i ~/.ssh/deploy_key.pub root@68.183.83.100

# 3. Add private key to GitHub Secrets as DO_SSH_KEY
```

### Branch Protection Rules
Go to **Settings → Branches → Add branch protection rule**:

**For `school-main` (production):**
- [ ] Require pull request reviews (1 approval)
- [ ] Dismiss stale reviews on new commits
- [ ] Require status checks (Lint, Type Check, Test, Docker Build)
- [ ] Require branches to be up to date
- [ ] No force pushes
- [ ] No deletions
- [ ] Require conversation resolution

**For `school-dev` (development):**
- [ ] Require status checks (Lint, Test)
- [ ] No force pushes
- [ ] No deletions

---

## 📋 Pending

### Admin Panel Deployment
- [ ] Check admin panel source code location
- [ ] Build admin panel for production
- [ ] Deploy to Cloudflare Pages or DigitalOcean
- [ ] Configure DNS for `dashboard.intelliattend.app`

### Local Server Cleanup
- [ ] Stop all local IntelliAttend containers
- [ ] Remove local database (if not needed)
- [ ] Update local `.env` to point to remote server
- [ ] Verify remote server is accessible

---

## 🔐 Security Checklist

### Code Security
- [x] Pre-commit hooks for secret detection
- [x] Gitleaks scanning in CI
- [x] Bandit security linting
- [x] CodeQL analysis
- [x] Trivy container scanning
- [x] Dependency vulnerability scanning

### Infrastructure Security
- [ ] SSH key-based authentication only (no passwords)
- [ ] Firewall configured (UFW enabled)
- [ ] Fail2ban installed
- [ ] Automatic security updates enabled
- [ ] Docker container runs as non-root user

### secrets Management
- [ ] All secrets in GitHub Secrets (not in code)
- [ ] `.env` files in `.gitignore`
- [ ] Service account keys excluded
- [ ] No hardcoded credentials

---

## 🚀 Deployment Flow

```
PR to school-main → CI runs → Security Scan → Deploy Staging → Comment PR
     ↓
Merge to school-main → CI → Security → Deploy Production → Health Check → Sentry
     ↓
Tag v* → Create Release → Push to GHCR
```

---

## 🏗️ Phase 2 — Staging as a True Test Environment (IN PROGRESS)

> Goal: every merge to `school-dev` automatically proves itself on a full,
> prod-like replica before it can be promoted to `school-main`.
> Current staging rating: **5/10** (great isolation, weak verification).

### P0 — Build now
- [ ] **Auto-deploy staging on merge** — `deploy-staging.yml` triggers on push to
      `school-dev` (paths: `backend/**`), not just manual `workflow_dispatch`
- [ ] **Stack parity** — new `docker-compose.staging.yml` running **api + Redis**
      (prod runs both; staging was a bare `docker run` with no Redis)
- [ ] **Migrations in deploy** — run `alembic upgrade head` against the staging
      DB as part of the staging pipeline (currently manual-only)
- [ ] **Post-deploy smoke suite** — `scripts/staging_smoke.py` (stdlib only):
      health/redis ready, `/openapi.json` contains key routes, protected
      endpoints return 401 — NOT 500. Workflow already fails on error.
- [ ] **Staging seed script** — `scripts/staging_seed.sh` (roles → sections →
      timetable → attendance) so the staging DB is never an empty school

### P1 — Staging URL + frontend wiring (needs manual DNS step)
- [ ] **HTTPS subdomain** — serve staging via Caddy as
      `api-staging.intelliattend.app` → droplet `68.183.83.100`
      *Manual prerequisite: add Cloudflare A record `api-staging` → 68.183.83.100*
- [ ] **Close raw port 8001** to the public once the subdomain works
      (today `:8001` is open HTTP on the internet)
- [ ] **Staging AdminPanel build** — deploy with
      `VITE_API_BASE_URL=https://api-staging.intelliattend.app` to a Pages
      preview so the whole ecosystem can be clicked through against staging
- [ ] **CORS** — add the staging frontend origin to `CORS_ORIGINS`
- [ ] **Mobile/SmartBoard debug flavor** pointing at the staging URL

### P2 — Verification depth
- [ ] **Contract tests** — snapshot response schemas of key endpoints; CI fails
      if a field disappears/renames (protects old apps in the field)
- [ ] **Staging health alerting** — uptime check on `/health` → Telegram/WhatsApp
- [ ] **Document the promote flow** in the runbook:
      local `make test-backend` → CI green → staging auto-deploy + smoke green
      → human check on staging → PR `school-dev`→`school-main` → prod

### Known migration note
`backend/.env.staging` on the droplet must set `REDIS_URL=redis://redis:6379/0`
after the compose migration (service DNS name `redis` on the staging network).
The compose file pins this in `environment:` so the host file cannot break it.

---

## 📁 Files Created/Modified

| File | Purpose |
|------|---------|
| `.github/workflows/ci.yml` | CI pipeline |
| `.github/workflows/deploy-do.yml` | Production deployment |
| `.github/workflows/deploy-staging.yml` | Staging deployment |
| `.github/workflows/release.yml` | Release management |
| `.github/workflows/security.yml` | Security scanning |
| `.pre-commit-config.yaml` | Pre-commit hooks |
| `.gitignore` | Security-focused ignore rules |
| `.github/dependabot.yml` | Auto dependency updates |
| `.github/CODEOWNERS` | Review requirements |
| `.github/BRANCH_PROTECTION.md` | Branch protection guide |
| `.github/CI_CD_TODO.md` | This to-do list |

---

## 🔗 Quick Links

- **Production:** https://api.intelliattend.app
- **Health:** https://api.intelliattend.app/health
- **Docs:** https://api.intelliattend.app/docs
- **Sentry:** https://sentry.io/organizations/intelliattend/issues/
- **GitHub Actions:** https://github.com/BalaSeethaRamanjaneyulu/IntelliAttend-Server/actions
