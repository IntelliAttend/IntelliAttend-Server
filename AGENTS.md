# IntelliAttend School OS

IntelliAttend is a **multitenant school operating system** serving K-12 schools and higher-education
institutions. Production `school-main` currently runs the K-12 school; the MRCET engineering-college
pilot is the first higher-ed tenant.

**Read before changing tenant, academic, timetable or attendance models:**
`docs/architecture/CONTEXT.md` (entry point), then
`docs/architecture/MULTITENANCY.md` (isolation, entitlements, naming) and
`docs/architecture/INSTITUTION_MODEL.md` (what an institution is, school vs college, context API).

Teachers mark attendance per period; SmartBoards display live status; parents receive notifications.
K-12 students do NOT use phones (higher-ed students may, behind the `student_app` entitlement).

**Flow:** Push to `school-main` → deploy triggers automatically. No PRs, no review gates.

Key docs: `docs/school/FEATURE_COMPARISON.md`, `docs/product/PRODUCT_REQUIREMENTS_DOC.md`

---

## Branching & Deployment Discipline (MANDATORY)

Long-lived branches: `school-dev` (development, local MacBook stack) and `school-main` (production).

- NEVER push directly to `school-main`. Work goes: `feature/*` → PR → `school-dev` → validate on dev → PR → `school-main`.
- Production deploy workflows reject non-merge pushes to `school-main` (guard job). Genuine emergencies: add `(#hotfix)` to the commit message — then immediately port the fix back into `school-dev` via PR.
- Alembic migrations: run against the LOCAL dev DB first; production upgrades are a deliberate manual step (`alembic upgrade head` in the prod container) after the deploy succeeds. An **empty** database cannot reach head with `alembic upgrade head` alone because `0001` is a no-op baseline; bootstrap the structure snapshot first (`python backend/scripts/bootstrap_empty_db.py`), then Alembic owns the database from head.
- The staging workflow (`deploy-staging.yml`) auto-runs on pushes to `school-dev` that change `backend/**` or the staging compose file, and also supports manual dispatch. It uses an isolated directory + separate database — never the production `.env`.

## Environment separation (MANDATORY)

Dev, staging, and production must not share **any** of: Firebase project, Firebase admin key, database name/data, API base URL, or secrets source.
See `docs/architecture/ENVIRONMENT_SEPARATION.md` for the full matrix.

- Never copy a production service account key to a laptop or to staging; each environment has its own Firebase project and key.
- Never restore a production database dump into local or staging. Both start empty; apply migrations and seed synthetic data only.
- `FIREBASE_PROJECT_ID` comes only from configuration — no hardcoded production fallbacks in code.
- Run `python3 scripts/audit_environment_separation.py` before pushing; it also runs in CI.

---

## SmartBoard lifecycle ops rule (2026-09 incident — MANDATORY)

Deleting a board's Firebase login account **permanently bricks the physical
device**: the app's stored email+password return `EMAIL_NOT_FOUND` and the
board is stuck on the login screen (silent on the network) until someone
re-enters credentials on-device or re-provisions.

- **NEVER** call `BoardAdminService.delete_board(..., purge_firebase=True)`
  (the v2 admin `DELETE /boards/{id}?purge_firebase=true`) as "cleanup".
- Prefer the safe paths, in order:
  1. `set_board_active(False)` — disable without deleting the account.
  2. `deregister_board()` — force re-registration (keeps Firebase account).
  3. `reset_board_password()` (admin "Reset Password") — recreates the Firebase
     account with the SAME email + new password; the device re-registers on-device.
  4. `delete_board(purge_firebase=False)` — soft-delete only; account kept, restorable.
- Only use `purge_firebase=True` when the hardware is being retired for good.
- Audit the fleet periodically: `python scripts/audit_board_firebase.py`
  (fails if any active board's Firebase account is missing/disabled/mismatched).

---

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

When the user types `/graphify`, invoke the `skill` tool with `skill: "graphify"` before doing anything else.

Rules:
- For codebase questions, first run `graphify query "<question>"` when graphify-out/graph.json exists. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- Dirty graphify-out/ files are expected after hooks or incremental updates; dirty graph files are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
