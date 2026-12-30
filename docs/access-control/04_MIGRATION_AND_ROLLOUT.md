# Migration & Rollout Plan

## 1. Alembic Migrations (in order)

### Migration 1: Add `'staff'` to `ck_users_ck_users_role` + Extend `user_roles.scope_type` + SECURITY DEFINER
**down_revision:** `qa0124_admission_canonical_backfill`

```sql
-- 1a. Add 'staff' to users.role CHECK constraint
ALTER TABLE users DROP CONSTRAINT ck_users_ck_users_role;
ALTER TABLE users ADD CONSTRAINT ck_users_ck_users_role CHECK (
  role IN ('student','faculty','admin','super_admin','hod','principal','board',
           'watchman','institution_admin','warden','hostel_admin','kitchen_manager',
           'store_keeper','accountant','viewer','registrar','accounts','exam_cell',
           'dean','accounts_admin','accounts_accountant','accounts_manager',
           'accounts_auditor','accounts_read_only','student_expenses_admin','staff')
);

-- 1b. Extend user_roles.scope_type CHECK to include 'hostel' and 'stock_location'
ALTER TABLE user_roles DROP CONSTRAINT ck_user_roles_ck_user_roles_scope_type;
ALTER TABLE user_roles ADD CONSTRAINT ck_user_roles_ck_user_roles_scope_type CHECK (
  scope_type IS NULL OR scope_type IN ('department','section','program','campus','hostel','stock_location')
);

-- 1c. SECURITY DEFINER function for cross-tenant firebase_uid count
-- (bypasses FORCE RLS so cross-tenant collision can be detected)
CREATE OR REPLACE FUNCTION count_users_by_firebase_uid(p_uid TEXT)
RETURNS INTEGER AS $$
  SELECT count(*)::integer FROM users WHERE firebase_uid = p_uid;
$$ LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp;
GRANT EXECUTE ON FUNCTION count_users_by_firebase_uid(TEXT) TO intelliattend_app;
```

**downgrade():** Reverse all three changes (remove 'staff', remove 'hostel'/'stock_location', drop function).

### Migration 2: Seed Missing System Roles + Backfill Permissions
**down_revision:** Migration 1

- Idempotent: for each institution, seed the 11 new office roles (registrar, accounts, exam_cell, dean, warden, hostel_admin, store_keeper, kitchen_manager, transport_manager, viewer, vice_principal) if not present.
- Write permission grants from `SYSTEM_ROLES` catalog.
- Reuse `seed_institution_roles()` pattern (idempotent — existing roles left alone, permissions (re)written).
- **RLS:** Run with `MIGRATION_PLATFORM_BYPASS=1` (sets `app.current_platform = 'true'`).

**downgrade():** Delete seeded office roles (only if no holders): `DELETE FROM institution_roles WHERE is_system = TRUE AND role_key IN ('registrar', 'accounts', ...) AND NOT EXISTS (SELECT 1 FROM user_roles WHERE role_key = institution_roles.role_key)`.

### Migration 3: Backfill `institution_role_permissions` Baseline
**down_revision:** Migration 2

- For existing tenants, ensure every seeded system role has its full permission set in `institution_role_permissions`.
- Idempotent: skip permissions already present.
- **RLS:** Run with `MIGRATION_PLATFORM_BYPASS=1`.

**downgrade():** `DELETE FROM institution_role_permissions WHERE institution_id IN (SELECT institution_id FROM institution_roles WHERE is_system = TRUE)` — only removes seeded grants, preserves custom ones.

### Migration 4: Flip `use_static_floor = False`
**down_revision:** Migration 3

**CRITICAL: Cannot run before parity test passes.** Either:
- (a) Migration 4's `upgrade()` executes the parity check inside its transaction and aborts on any unexpected permission drop, OR
- (b) Migration 4 is created and applied strictly AFTER running the standalone parity script on `mrcet`.

```sql
-- Flip ALL tenant system roles to DB-authoritative (admin included, super_admin excluded)
UPDATE institution_roles
SET use_static_floor = FALSE
WHERE is_system = TRUE AND role_key != 'super_admin';
```

**downgrade():** `UPDATE institution_roles SET use_static_floor = TRUE WHERE is_system = TRUE;` (safe — restores static floor).

### Migration 5: Add `staff_invitations` Table (Phase 5)
**down_revision:** Migration 4

```sql
CREATE TABLE staff_invitations (
    id VARCHAR(40) PRIMARY KEY,
    institution_id VARCHAR(20) NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
    email VARCHAR(255) NOT NULL,
    role_key VARCHAR(40) NOT NULL,
    scope_type VARCHAR(20),
    scope_id VARCHAR(50),
    campus_ids JSONB DEFAULT '[]'::jsonb,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    invited_by VARCHAR(128) NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    accepted_at TIMESTAMP WITH TIME ZONE,
    revoked_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
);
CREATE INDEX ix_staff_invitations_institution ON staff_invitations(institution_id);
CREATE INDEX ix_staff_invitations_email ON staff_invitations(email);
ALTER TABLE staff_invitations ENABLE ROW LEVEL SECURITY;
ALTER TABLE staff_invitations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON staff_invitations
    USING (current_setting('app.current_platform', true) = 'true'
           OR institution_id = current_setting('app.current_institution_id', true));
GRANT SELECT, INSERT, UPDATE, DELETE ON staff_invitations TO intelliattend_app;

-- SECURITY DEFINER lookup by token_hash (invitee has no institution context yet)
CREATE OR REPLACE FUNCTION lookup_staff_invitation(p_token_hash TEXT)
RETURNS SETOF staff_invitations AS $$
  SELECT * FROM staff_invitations WHERE token_hash = p_token_hash;
$$ LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp;
GRANT EXECUTE ON FUNCTION lookup_staff_invitation(TEXT) TO intelliattend_app;
```

**downgrade():** `DROP TABLE staff_invitations; DROP FUNCTION lookup_staff_invitation(TEXT);`

### Migration 6: Backfill `first_login_completed = True` for Existing Active Users (Phase 5)
**down_revision:** Migration 5

```sql
UPDATE users SET first_login_completed = TRUE
WHERE is_active = TRUE AND first_login_completed IS NOT TRUE;
```

**downgrade():** Not recommended — would re-trigger password changes for all users.

## 2. Verification Protocol (Local Isolated Snapshot)

### Step 1: Backfill Baseline
```bash
MIGRATION_PLATFORM_BYPASS=1 alembic upgrade head
```
Verify: `SELECT count(*) FROM institution_role_permissions WHERE institution_id = 'mrcet' AND role_key = 'admin'` — should include 194 tenant-eligible permissions (197 total minus 3 platform-only `tenant:*` codes).

### Step 2: Parity Test (mrcet snapshot)
Run a script that:
1. For each system role, compute effective permissions with `use_static_floor = True` (old behavior).
2. Compute effective permissions with `use_static_floor = False` (new behavior).
3. Assert: `new_perms ⊇ old_perms - {ghost permissions}` (no unexpected drops).
4. Log any differences for review.

### Step 3: Flip
```sql
UPDATE institution_roles SET use_static_floor = FALSE
WHERE is_system = TRUE AND role_key != 'super_admin';
```
Verify: `admin` role has `use_static_floor = False`. `super_admin` retains `True`.

### Step 4: Staging Deploy
- Deploy to staging droplet.
- Run smoke tests: login as admin, verify all modules visible, verify permission matrix matches.

### Step 5: Production Deploy
- Deploy to production via `deploy-do.yml`.
- Monitor for 24 hours; check audit logs for unexpected permission denials.

## 3. Rollback Plan

| Scenario | Rollback |
|---|---|
| Migration fails mid-way | Alembic transaction rollback (each migration is atomic) |
| Parity test shows unexpected drops | Do not flip `use_static_floor`; investigate |
| Production regression after deploy | Revert code deploy; `use_static_floor` stays as-is (no DB rollback needed) |
| Full rollback needed | `alembic downgrade` to previous revision; restore `use_static_floor = True` |

## 4. Phase 1B: Hardcoded Role Check Migration

Separate PR. Files to audit (from grep):
- Server: `authorization.py` (6 `ctx.role == "super_admin"`), `session.py`, `schedule.py`, `resources/router.py`, `student_expenses/router.py`, `me/router.py`, `user_repository.py`, `seats.py`
- AdminPanel: `App.tsx` (4 `role === 'super_admin'`), `Profile.tsx`, `PortalLayout.tsx`, `bookingDefaults.ts`, `viewModel.ts`, `rfidViewModel.ts`

Each must be migrated to permission-based checks. CI test: grep for `ctx.role ==` / `role ===` in non-test files; fail on new ones.

## 5. Phase 5: Firebase Collision Hardening

- `reset_operator_password`: add check via `SECURITY DEFINER` function `count_users_by_firebase_uid(p_uid)` — if count > 1, reject with `SHARED_ACCOUNT`.
- `provision_staff_credentials`: if email exists in Firebase, return `409 EMAIL_EXISTS` (already done) + offer invitation flow.
- Invitation flow: generate signed token, send email, user accepts → link `firebase_uid` to new `users` row + `UserRole`. Store in `staff_invitations` table.
- `first_login_completed` gate: block all API access except password-change until `True`. Add to `authorize()` and AdminPanel login redirect. Backfill existing active users to `True` first (Migration 6).<|end|><|start|>write to=assistant<|channel|>analysis<|message|>Wrote file successfully: IntelliAttend-ProdIsolated/IntelliAttend-Server/docs/access-control/04_MIGRATION_AND_ROLLOUT.md