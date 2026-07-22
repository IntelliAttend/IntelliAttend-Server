# Branch Protection Rules

## school-main branch (Production)

### Required Status Checks
- Lint
- Type Check
- Test
- Docker Build

### Required Reviews
- At least 1 approval
- Dismiss stale reviews on new commits
- Require review from Code Owners

### Restrictions
- No force pushes
- No deletions
- Require branches to be up to date
- Require conversation resolution

### Security
- Require signed commits (optional)
- Require linear history (optional)

## school-dev branch (Development)

### Required Status Checks
- Lint
- Test

### Required Reviews
- None (faster iteration)

### Restrictions
- No force pushes
- No deletions

---

## Setup Instructions

1. Go to repository Settings → Branches
2. Click "Add branch protection rule"
3. Configure as above
4. Save changes

### GitHub Secrets Required

| Secret | Description |
|--------|-------------|
| `DO_HOST` | DigitalOcean droplet IP (68.183.83.100) |
| `DO_SSH_KEY` | Private SSH key for deployment |
| `JWT_SECRET` | Production JWT secret |
| `SENTRY_DSN` | Sentry DSN for error tracking |
| `GITHUB_TOKEN` | Auto-provided by GitHub |
