#!/usr/bin/env bash
# IntelliAttend-Server — LOCAL CI gate.
#
# Mirrors the checks that .github/workflows/ci.yml runs on GitHub. Run it
# BEFORE you push any branch. A green run here means GitHub should be green;
# a red run here means do not push.
#
#   ./scripts/local_ci.sh            # strict: every check must run and pass
#   ./scripts/local_ci.sh --fast     # quick iteration ONLY; NOT a green gate
#
# In a worktree, set LOCAL_CI_PYTHON to the main checkout's interpreter.
#
# Strict mode needs:
#   - .venv with backend/requirements-dev.txt installed
#   - Docker (production image canary)
#   - gitleaks (secret scan): brew install gitleaks
#   - LOCAL_CI_RLS_DSN pointing at a disposable local PostgreSQL database, e.g.
#       export LOCAL_CI_RLS_DSN="postgresql://postgres@localhost:5432/intelliattend_rls_local"
#
# `--fast` skips Docker, gitleaks and the RLS rehearsal. It prints a warning
# and is never evidence that CI is green. Use it only while iterating.
#
# Advisory check: mypy reports errors but does not fail the gate, matching
# `continue-on-error: true` in ci.yml.

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="$ROOT/.venv/bin/python"
# Worktrees can point at the virtualenv in the main checkout.
if [[ ! -x "$PY" && -x "$ROOT/../.venv/bin/python" ]]; then
  PY="$ROOT/../.venv/bin/python"
fi
if [[ -n "${LOCAL_CI_PYTHON:-}" ]]; then PY="$LOCAL_CI_PYTHON"; fi
FAST=0
if [[ "${1:-}" == "--fast" ]]; then FAST=1; fi

PASS=0
FAIL=0
SKIP=0

section() { printf '\n== %s ==\n' "$1"; }
ok()      { printf '  [OK]   %s\n' "$1"; PASS=$((PASS + 1)); }
bad()     { printf '  [FAIL] %s\n' "$1"; FAIL=$((FAIL + 1)); }
skip()    { printf '  [SKIP] %s\n' "$1"; SKIP=$((SKIP + 1)); }
info()    { printf '  [INFO] %s\n' "$1"; }

if [[ ! -x "$PY" ]]; then
  printf '[FAIL] No virtualenv at %s\n' "$PY"
  printf '       Create it: python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt\n'
  exit 1
fi

section "1/8 Lint (ruff)"
if (cd backend && "$PY" -m ruff check .); then ok "ruff check ."; else bad "ruff check ."; fi

section "2/8 Type check (mypy — advisory)"
if (cd backend && "$PY" -m mypy app); then
  info "mypy clean"
elif [[ $? -eq 1 ]]; then
  info "mypy findings are advisory in CI; gate unchanged"
else
  bad "mypy crashed (not the same as advisory findings)"
fi

section "3/8 Tests (SQLite, integration/performance deselected)"
if (cd backend && "$PY" -m pytest tests -m "not integration and not performance"); then
  ok "python -m pytest"
else
  bad "python -m pytest"
fi

section "4/8 Tenant isolation baseline"
if (cd backend && "$PY" scripts/audit_tenant_isolation.py --check-baseline); then
  ok "audit_tenant_isolation.py --check-baseline"
else
  bad "audit_tenant_isolation.py --check-baseline"
fi

section "5/9 Time clock baseline"
if (cd backend && "$PY" scripts/audit_time_clocks.py --check-baseline); then
  ok "audit_time_clocks.py --check-baseline"
else
  bad "audit_time_clocks.py --check-baseline"
fi

section "6/9 RLS cutover rehearsal (needs disposable PostgreSQL)"
if [[ -z "${LOCAL_CI_RLS_DSN:-}" ]]; then
  if [[ $FAST -eq 1 ]]; then
    skip "RLS rehearsal (no LOCAL_CI_RLS_DSN; see header for setup)"
  else
    bad "RLS rehearsal not run — set LOCAL_CI_RLS_DSN to a disposable dev DB"
  fi
else
  if (cd backend && "$PY" scripts/rehearse_rls_cutover.py \
        --dsn "$LOCAL_CI_RLS_DSN" --bootstrap-dev-schema --run-tests); then
    ok "RLS rehearsal + PostgreSQL suite"
  else
    bad "RLS rehearsal + PostgreSQL suite"
  fi
fi

section "7/9 Production image build (Docker)"
if ! command -v docker >/dev/null 2>&1; then
  if [[ $FAST -eq 1 ]]; then
    skip "docker build (Docker not installed)"
  else
    bad "docker build not run — install Docker, or use --fast (not a gate)"
  fi
elif docker build -f backend/Dockerfile backend; then
  ok "docker build -f backend/Dockerfile backend"
else
  bad "docker build -f backend/Dockerfile backend"
fi

section "8/9 Secret scan (gitleaks, full history)"
if ! command -v gitleaks >/dev/null 2>&1; then
  if [[ $FAST -eq 1 ]]; then
    skip "gitleaks (not installed: brew install gitleaks)"
  else
    bad "gitleaks not run — install with 'brew install gitleaks', or use --fast (not a gate)"
  fi
elif gitleaks detect --source . --config .gitleaks.toml --redact --no-banner; then
  ok "gitleaks detect"
else
  bad "gitleaks detect"
fi

section "9/9 Environment separation audit"
if "$PY" scripts/audit_environment_separation.py; then
  ok "audit_environment_separation.py"
else
  bad "audit_environment_separation.py"
fi

printf '\n================ LOCAL CI SUMMARY ================\n'
printf '  PASS: %d   FAIL: %d   SKIP: %d\n' "$PASS" "$FAIL" "$SKIP"

if [[ $FAIL -gt 0 ]]; then
  printf '  RESULT: RED — fix the failures before pushing.\n'
  exit 1
fi
if [[ $SKIP -gt 0 ]]; then
  if [[ $FAST -eq 1 ]]; then
    printf '  RESULT: FAST MODE ONLY — NOT A GREEN GATE. Do not claim CI passed.\n'
    exit 0
  fi
  printf '  RESULT: INCOMPLETE — skipped checks are not a green gate.\n'
  exit 1
fi
printf '  RESULT: GREEN — local gate passed.\n'
exit 0
