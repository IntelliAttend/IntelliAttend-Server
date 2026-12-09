# Developer Workflow — IntelliAttend-Server

**Read this before you write code.** It is the exact path from your computer to production.
Follow the steps in order. Do not improvise.

> This is the Server-specific guide. Cross-repo rules live in
> `~/IntelliAttend/CTO/02 Standards & Workflow/README.md`.
> Related tracked work: INT-73 (CI/CD trust repair), INT-72 (deploy isolation),
> INT-24 (blocking CI gates). Link to them — do not duplicate them.

---

## 1. The map

```
YOUR LAPTOP
    |
    |  local_ci.sh must be GREEN
    v
feature/<your-work>  ── PR ──> school-dev
                                   |
                                   | staging deploy + smoke
                                   v
                              STAGING (isolated droplet, :8001, synthetic data)
                                   |
                                   | smoke must be GREEN
                                   v
                              school-main ──> PRODUCTION (real users, real data)
```

There are **two long-lived branches**:

| Branch | Meaning | Who may push directly |
|---|---|---|
| `school-dev` | integration; all feature work lands here first | nobody — PR only |
| `school-main` | production | nobody — PR only, except a documented `(#hotfix)` emergency |

**Staging is not a branch.** It is a separate server deployed from `school-dev`.
Do not create a `staging` branch.

---

## 2. The golden rule

**Nothing leaves your computer until `./scripts/local_ci.sh` is green.**

GitHub Actions is currently blocked by a billing/spending-limit problem. Every
job fails in a few seconds with *"The job was not started because recent account
payments have failed or your spending limit needs to be increased."* Until that
is fixed, the local script is the **only** automated gate you have. Treat it as
the real gate, not as a courtesy.

---

## 3. First-time setup (once per machine)

```bash
cd ~/Dev/IntelliAttend-Codebase/IntelliAttend-Server

# Python environment with the same dependencies CI uses
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt

# Secret scan (macOS)
brew install gitleaks

# Production-image canary needs a Docker daemon. On a Mac without Docker
# Desktop (which needs a sudo password), this works without sudo:
brew install docker colima && colima start

# RLS rehearsal needs a disposable local database, never your dev database:
#   createdb -h /tmp intelliattend_rls_local
export LOCAL_CI_RLS_DSN="postgresql://postgres@localhost:5432/intelliattend_rls_local"
```

If you cannot install Docker/gitleaks/PostgreSQL yet, use `./scripts/local_ci.sh --fast`
only while experimenting. It prints **"NOT A GREEN GATE"** — never report that as passed.

---

## 4. Develop a feature — exact steps

Do these **in order**, every time.

1. **Refresh your base.** Never branch from a stale local branch.
   ```bash
   git fetch origin
   git switch school-dev
   git pull --ff-only origin school-dev
   ```

2. **Create your branch.**
   ```bash
   git switch -c feature/<short-name>
   ```
   Examples: `feature/time-kernel`, `fix/session-expiry`, `docs/api-contract`,
   `chore/env-separation`.

3. **Write code and tests.** Small commits. Use a clear subject:
   `feat: ...`, `fix: ...`, `docs: ...`, `chore: ...`.

4. **Run the local gate.**
   ```bash
   ./scripts/local_ci.sh
   ```
   It checks, in this order: ruff → mypy (advisory) → pytest → tenant-isolation
   baseline → RLS rehearsal → Docker build → gitleaks → environment audit.

   - `RESULT: GREEN` — continue.
   - `RESULT: RED` or `INCOMPLETE` — fix before pushing. No exceptions.

5. **Push.**
   ```bash
   git push -u origin feature/<short-name>
   ```

6. **Open a PR into `school-dev`.** Never push to `school-dev` directly.
   The `integration-guard` CI job rejects direct pushes when Actions works.
   While Actions is down, this rule is human — follow it anyway.

7. **Review.** At least one other contributor reviews before merge.

8. **Merge into `school-dev`.** After merge, the staging workflow deploys to the
   isolated staging droplet (when Actions works) and runs the smoke suite.
   The smoke result is the promotion gate. If it fails, fix it before step 9.

---

## 5. Promote to production — exact steps

1. Confirm the staging smoke suite is green.
2. Open a PR: **base `school-main` ← compare `school-dev`**.
3. When Actions works, the heavy final gate runs: full build, gitleaks,
   environment audit, RLS rehearsal. The production deploy waits for it.
4. Only after green, merge the PR. Deploy is automatic.
5. Production migrations are **manual and deliberate**. Run them in the prod
   container after the deploy succeeds:
   ```bash
   alembic upgrade head
   ```
   Never run migrations against production from your laptop.

### While GitHub Actions is down (manual path)

Production still ships, but with a **human checklist**. Do all of it:

- [ ] `./scripts/local_ci.sh` is green (strict mode, no `--fast`).
- [ ] Staging smoke run manually or explicitly acknowledged as skipped.
- [ ] `alembic upgrade head` tested against the local dev DB first.
- [ ] On the Linux production server:
  ```bash
  cd ~/IntelliAttend-Server
  git fetch origin && git checkout school-main && git pull --ff-only origin school-main
  docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
  docker compose -f docker-compose.prod.yml ps
  curl -I https://intelliattend.balaseetharamanjaneyulu.com/api/v1/health
  ```
- [ ] Rollback known: previous commit SHA + migration down-step.
- [ ] Record the deploy in the release checklist / Linear work item.

> An **empty** database cannot reach head with `alembic upgrade head` alone —
> `0001` is a no-op baseline. Bootstrap the structure snapshot first with
> `python backend/scripts/bootstrap_empty_db.py`, then let Alembic own the DB.

---

## 6. Fix a production bug (hotfix) — exact steps

Use this only when production is broken and cannot wait for a full staging cycle.

1. Branch from **`school-main`**, after fetching it fresh:
   ```bash
   git fetch origin school-main
   git switch -c hotfix/<short-name> origin/school-main
   ```
2. Make the **smallest possible fix**. Run the local gate.
3. Commit with the marker in the **subject**:
   ```bash
   git commit -m "fix: correct session expiry (#hotfix)"
   ```
4. Open the PR into `school-main`. The deploy guard accepts a single-parent
   commit only when `(#hotfix)` is in the subject.
5. **Port the fix back to `school-dev` immediately.**
   When Actions works, the `backport` job opens the reconciliation PR for you —
   review and merge it. While Actions is down, do it by hand:
   ```bash
   git fetch origin school-dev
   git switch school-dev
   git pull --ff-only origin school-dev
   git cherry-pick <hotfix-sha>
   git push origin school-dev
   ```
   Finish this the same day. A hotfix stranded only in production will be lost
   on the next normal promotion.

---

## 7. Never do these

| Never | Why |
|---|---|
| Push directly to `school-dev` | No review, no guard; broken code reaches staging |
| Push directly to `school-main` | Production integrity; only `(#hotfix)` exception exists |
| Create a `staging` branch | Staging is a server, not a branch |
| Commit `.env`, service-account keys, dumps or credentials | Secrets must never enter Git history |
| Copy a production key or DB dump into dev/staging | Environment separation rule |
| Branch from your stale local `school-main` | It is behind `origin/school-main` |
| Merge a half-finished time-engine migration | It auto-deploys to staging |
| Add a module or capability without updating `backend/tests/governance/fixtures/ui_contract.json` | The UI gate silently drifts from the catalog |
| Call `delete_board(..., purge_firebase=True)` as cleanup | It bricks the physical device |
| Report `local_ci.sh --fast` as "CI green" | It skipped three gates |

---

## 8. Time rules (the kernel)

There is one clock per tenant. Do not invent another.

```python
from app.core import time as time_mod
from app.core.timekernel import context_clock

now_local = time_mod.now()          # tenant-local, tz-aware
today = time_mod.today()            # tenant-local date
clock = context_clock()             # injectable, for services
```

Never write `datetime.now()`, `date.today()`, `datetime.utcnow()`, or a fixed
`+05:30` in business code. The lint gate is being added to enforce this.
Store instants in UTC; keep class times and dates tenant-local.

---

## 9. When something fails

| Failure | What to do |
|---|---|
| `local_ci.sh` red | Fix it locally. Do not push and hope GitHub is kinder. |
| `RESULT: INCOMPLETE` | Install the missing tool or set `LOCAL_CI_RLS_DSN`; fast mode is not a gate. |
| Staging smoke red | Fix on a new branch off `school-dev`; promote again. Never skip to `school-main`. |
| `integration-guard` red | You pushed directly to `school-dev`. Open a PR instead. |
| Production guard red | You pushed directly to `school-main` without `(#hotfix)`. |
| GitHub jobs fail in seconds with a billing message | Billing/spending limit, not code. Use the manual path above and report it. |

---

## 10. Quick command card

```bash
# Start work
git fetch origin && git switch school-dev && git pull --ff-only origin school-dev
git switch -c feature/<name>

# Before every push
./scripts/local_ci.sh

# Push + PR
git push -u origin feature/<name>      # PR -> school-dev

# Promote
# PR school-dev -> school-main (staging smoke green first)

# Hotfix
git switch -c hotfix/<name> origin/school-main
git commit -m "fix: ... (#hotfix)"
```

---

_Source of truth: this file for Server; `~/IntelliAttend/CTO/02 Standards & Workflow/`
for all repos. If they disagree, escalate — do not silently pick one._
