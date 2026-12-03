# Dependency audit — `backend/requirements.txt`

**Date:** 2026-11-15 · **Branch:** `feature/platform-supply-chain`

## What was wrong

`requirements.txt` had **60 direct dependencies, every one of them `>=`**, no lockfile
anywhere, and the development tooling mixed in with the runtime set. Two consequences:

1. **Not reproducible.** Two builds of the same commit resolved different dependency trees.
   There was no way to answer "which version of X is in production?".
2. **The production image carried the test framework.** `pytest`, `black`, `ruff`,
   `fakeredis`, `aiosqlite` and `grpcio-tools` were all in the same file the Dockerfile
   installs. Every production container shipped a test runner, a formatter and a type
   checker.

## How the audit was done

Every import in `app/`, `tests/`, `scripts/` and `alembic/` was scanned, and each
distribution was mapped to the module name it provides. A package that is only *pulled in
transitively* was treated differently from one that is imported directly — that
distinction is what keeps `grpcio` (removed as a direct dependency, but still required by
`firebase-admin`) from being deleted by mistake.

## Removed — never imported anywhere

| Package | Evidence |
|---|---|
| `numpy>=1.26.0` | 0 imports across app/, tests/, scripts/, alembic/ |
| `scipy>=1.11.0` | 0 imports. A 40 MB dependency pair in a school ERP is real attack surface for no benefit. |
| `grpcio>=1.59.0` | 0 imports; there is no gRPC server in `main.py`. Still resolved transitively by `firebase-admin`, so it stays in the lock — it is simply no longer a *direct* claim. |
| `grpcio-tools>=1.59.0` | 0 imports. |
| `qrcode[pil]>=8.2` | 0 imports. QR codes are generated **client-side** in the Flutter SmartBoard, not by the backend. |
| `Pillow>=10.1.0` | 0 imports; it existed only as `qrcode`'s `[pil]` extra. |
| `hiredis>=2.3.2` | 0 imports. An optional Redis C accelerator; `redis` works without it. |
| `apscheduler>=3.10.4` | 0 imports. Scheduling is done with `asyncio.create_task` + `TaskSupervisor` (`main.py:104-113`, `core/observability/metrics.py`). `app/core/cron/` is an empty shell. |
| `google-api-python-client>=2.111.0` | 0 imports. |
| `google-auth>=2.62.0` | 0 imports; `firebase-admin` brings its own transitively. |
| `black>=23.10.0` | 0 imports. **CI runs `ruff check` and pre-commit runs `ruff` / `ruff-format`** — black was fully superseded but still installed. |

## Moved to the development set

| Package | Why it is still needed | Where it is used |
|---|---|---|
| `pytest`, `pytest-asyncio`, `pytest-cov`, `pytest-timeout` | Required by `pyproject.toml` (`asyncio_mode = "auto"`, `timeout = 120`) and by the CI `--cov` flags. These are **plugins**, so they are configured rather than imported — a naive import scan reports them as unused. `pytest-timeout` is explicitly called out in `pyproject.toml`: *"Must be a declared dependency (not an ad-hoc CI pip install) or local runs hang."* | test job |
| `fakeredis` | A real Redis for the tenant-key isolation tests. | `tests/tenancy/test_redis_tenant_isolation.py` |
| `aiosqlite` | The whole unit suite runs on `sqlite+aiosqlite:///:memory:`. **Production uses `asyncpg`** — this is not a runtime dependency. | `tests/conftest.py:47` and 25 other test files |
| `mypy` | Type checker, configured in `pyproject.toml [tool.mypy]`. CI installs it ad-hoc today. | type-check job |
| `psycopg[binary]` (v3) | The app uses `asyncpg` and Alembic uses `psycopg2`. **psycopg v3 is used by four operational scripts** — `dev_stack.py`, `rehearse_rls_cutover.py`, `consolidate_tenant.py`, `repair_academic_metadata.py` — and by the postgres-marked tests. | scripts + tests |
| `pip-audit` | CVE scan. Already used by `.github/workflows/security.yml`; it was being installed ad-hoc. | security job |
| `bandit` | Static security lint. Was pre-commit-only, and `--no-verify` bypasses pre-commit. | add to CI |

## Kept — required, but a naive import scan would have called them unused

| Package | Why it is required |
|---|---|
| `email-validator` | Pydantic's `EmailStr` raises at import without it. Used at `app/schemas/student_schema.py:5,17`. |
| `python-multipart` | FastAPI's `File()` / `Form()` need it. Used at `app/api/v1/admin_config.py:180`, `app/api/v1/board_update.py:45,108`, `app/api/v1/faculty.py:17`. |
| `python-dotenv` | `pydantic-settings`' `env_file = ".env"` support. |
| `greenlet` | SQLAlchemy's async bridge. Required at runtime by `asyncpg`; never imported directly. |
| `websockets` | The WebSocket **server** implementation `uvicorn[standard]` uses. |
| `opentelemetry-sdk`, `-instrumentation-fastapi`, `-instrumentation-logging`, `-exporter-otlp`, `-exporter-prometheus` | All five are imported in `app/core/observability/tracing.py` — they share the `opentelemetry.` import namespace, so a per-distribution scan reports them as unused. |
| `psycopg2-binary` | **Alembic needs a synchronous driver.** `alembic.ini` uses `postgresql+psycopg2://` and `alembic/env.py:19` rewrites `+asyncpg` → `+psycopg2`. Two PostgreSQL drivers is correct here, not a mistake. |

## The new structure

```
backend/
├── requirements.in         ← direct runtime dependencies, each with a comment saying why
├── requirements.txt        ← generated, exact pins (94 packages), installed by the Dockerfile
├── requirements-dev.in     ← direct dev dependencies
└── requirements-dev.txt    ← generated, exact pins (134 packages), installed by CI
```

Regenerate with:

```bash
cd backend
pip install pip-tools
pip-compile requirements.in     -o requirements.txt
pip-compile requirements-dev.in -o requirements-dev.txt
```

## CI and image changes

- `ci.yml`: the `lint`, `type-check`, `test`, `tenant-isolation` and `rls-cutover` jobs
  now install `requirements-dev.txt`. The `build` job uses the Dockerfile, which installs
  `requirements.txt` only.
- `security.yml`: unchanged — `pip-audit --requirement backend/requirements.txt` still
  audits the runtime set, which is the set that actually ships.
- `Dockerfile`: installs the runtime set only, with a comment recording why.

## Verified

```
647 tests, 0 failures, 0 errors, 83 skipped (all need live Redis/PostgreSQL)
ruff check .        → All checks passed!          (ruff 0.17.5, was 0.4.4 pinned in pre-commit)
mypy app            → 106 errors in 46 files     (identical to the count recorded in ci.yml)
```

The mypy figure is unchanged because the `type-check` job is advisory
(`continue-on-error: true`) and the codebase carries a known backlog. It is reported, not
hidden.

## Not done here

- **Hashes.** `pip-compile --generate-hashes` resolves every wheel for every platform and
  is slow enough to be worth doing deliberately rather than inside a dependency change.
  The lock is pinned by version; `--require-hashes` can be added to the Dockerfile
  afterwards with a single regeneration.
- **A Python version bump.** The project, the Docker image and all six workflows are on
  **3.11** (`python:3.11-slim`, `python-version: '3.11'`, `target-version = "py311"`). A
  local 3.11 interpreter is not installed on this machine, so the lock was resolved on
  3.12. The resolutions are 3.11-compatible, but the bump to 3.12/3.13 should be its own
  branch with the full suite run on the new version — not folded into a dependency change.
