# Permission Matrix, System Roles & Capability Derivation

## 1. Permission Accounting (197 tenant-eligible permissions)

All permissions are defined in `app/core/rbac/permissions.py` (199 enum members; 4 are axis values: `ACADEMIC`, `INFRASTRUCTURE`, `OPERATIONAL`, `PLATFORM`). The remaining 195 are tenant-eligible and mapped to modules via `PERMISSION_MODULE`. Two new permissions are added: `ROLE_MANAGE` and `USER_MANAGE` → **197 total**.

### 1.1 Module → Permission Catalog (with action classification)

| Module | Total | view | create | update | delete | approve | print | export | forward | special | platform |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `accounts` | 32 | 7 | 4 | 3 | 4 | 3 | 2 | 4 | 0 | 5 | 0 |
| `admin_console` | 41 | 10 | 5 | 2 | 1 | 3 | 0 | 1 | 0 | 14 | 3 |
| `admissions` | 7 | 1 | 1 | 0 | 2 | 1 | 0 | 0 | 0 | 2 | 0 |
| `attendance_core` | 14 | 6 | 5 | 2 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| `campus_perimeter` | 4 | 1 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| `employees` | 17 | 5 | 3 | 1 | 1 | 1 | 0 | 1 | 0 | 5 | 0 |
| `examinations` | 12 | 1 | 4 | 0 | 0 | 1 | 0 | 0 | 0 | 6 | 0 |
| `fees` | 6 | 1 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 3 | 0 |
| `hostel_seats` | 11 | 5 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 5 | 0 |
| `id_cards` | 3 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| `kitchen_inventory` | 17 | 4 | 4 | 0 | 0 | 2 | 0 | 1 | 0 | 6 | 0 |
| `leaves` | 2 | 1 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| `notifications` | 2 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `rfid_access` | 7 | 0 | 2 | 0 | 2 | 0 | 0 | 0 | 0 | 3 | 0 |
| `smartboard` | 3 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 |
| `stores` | 10 | 2 | 0 | 0 | 0 | 1 | 0 | 1 | 0 | 6 | 0 |
| `student_expenses` | 7 | 2 | 0 | 0 | 0 | 1 | 0 | 1 | 0 | 3 | 0 |
| `syllabus` | 2 | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| **Total** | **197** | **52** | **34** | **9** | **10** | **16** | **2** | **9** | **0** | **62** | **3** |

**Action classification rules:**
- `view`: permissions ending in `:view` or `:lookup`
- `create`: permissions ending in `:create`, `:submit`, `:issue`, `:send`, `:schedule`, `:conduct`, `:publish`, `:evaluate`, `:post`, `:assign`, `:invite`, `:review`, `:contribute`, `:sync`, `:scan`
- `update`: permissions ending in `:update` or `:edit`
- `delete`: permissions ending in `:delete`, `:cancel`, `:deactivate`, `:retire`, `:suspend`, `:clear`
- `approve`: permissions ending in `:approve`
- `print`: permissions ending in `:print`
- `export`: permissions ending in `:export`
- `forward`: permissions ending in `:forward` (none currently enforced — shown as `—`)
- `special`: domain-specific operations (e.g., `fee:collect`, `refund:issue`, `admission:enrol`, `attendance:override`, `smartboard:pair`, `rfid:sync`, `config:update`, `role:manage`, `user:manage`, `voucher:post`, `gatepass:issue`, `room:lock/provision`, `perimeter:scan/manual_exit/sync`, `notification:send`, `workflow:act/admin`, `promotion:approve`, `tc:submit/clear/issue`, `integration:manage`, `idcard:issue/manage`, `kitchen:stock:post`, `kitchen:plan:approve`, `kitchen:purchase:approve`, `kitchen:issue:post`, `kitchen:consumption:post`, `kitchen:wastage:post`, `hostel:allocate/seat:manage/guest:manage/plan:manage/purchase`, `stores:purchase:approve`, `employee:onboarding:invite/review/approve`, `employee:salary:manage`, `employee:compliance:manage`, `employee:attendance:manage`, `discipline:manage`, `withdrawal:approve`, `tc:approve`, `promotion:approve`, `access:assign`, `academic:manage`, `config:update`, `integration:manage`, `room:lock`, `room:provision`, `department:create/update`, `report:manage`, `report:institution`, `report:department`, `user:update`, `tenant:view/create/update`, `workflow:admin`, `workflow:act`, `audit:view`)
- `platform`: platform-only (hidden from tenant role designer): `tenant:create`, `tenant:update`, `tenant:view`

**Permission Accounting Invariant (CI Test):**
```
All Permissions (197) == (8-action matrix) ∪ (Domain/Special actions) ∪ (Platform-only)
```
Every permission appears in exactly one category. Zero orphans. Sum of all module totals = 197.

### 1.5 Capability Reverse-Derivation

`CAPABILITY_PERMISSION` (`app/core/tenancy/capabilities.py:157`) maps `Capability → Permission`. The reverse map `PERMISSION_TO_CAPABILITIES` derives base UI capabilities from granted permissions:

```python
PERMISSION_TO_CAPABILITIES: dict[str, list[str]] = {
    "admission:submit": ["admissions.verify"],
    "admission:view": ["admissions.verify"],
    "admission:approve": ["admissions.verify"],
    "admission:enrol": ["admissions.verify"],
    "fee:collect": ["fees.view", "fees.reconcile"],
    "fee:manage": ["fees.view", "fees.reconcile"],
    "fee:view": ["fees.view"],
    "report:export": ["report.export"],
    "report:view": ["report.view"],
    "student:view": ["student.view"],
    "faculty:view": ["faculty.view"],
    "attendance:view": ["attendance.view"],
    "attendance:override": ["attendance.mark"],
    "timetable:publish": ["timetable.publish"],
    "timetable:view": ["timetable.view"],
    "exam:view": ["exams.view"],
    "exam:schedule": ["exams.schedule"],
    "leave:approve": ["leave.approve"],
    "config:update": ["settings.edit"],
    "access:assign": ["access.assign"],
    "user:manage": ["user.manage"],
    "role:manage": ["user.manage"],
    # ... (full mapping in implementation)
}
```

Base capabilities = union of `PERMISSION_TO_CAPABILITIES[p]` for all granted permissions `p`.
`RoleCapabilityOverride` (explicit OFF/ON) is applied on top as a final withhold/grant layer.

## 2. System Role Catalog

### 2.1 Current Seeded Roles (11 + admission_clerk)

| role_key | display_name | rank | scope_class | axis | use_static_floor |
|---|---|---|---|---|---|
| `super_admin` | Super Admin | 100 | platform | infra | True (permanent) |
| `principal` | Principal | 80 | institution | oversight | True → False (Phase 3) |
| `admin` | Institution Admin | 90 | institution | academic | True → False (Phase 3, anti-lockout floor only) |
| `hod` | Head of Department | 70 | department | hod | True → False (Phase 3) |
| `faculty` | Faculty | 60 | class | faculty | True → False (Phase 3) |
| `accountant` | Accountant | 50 | institution | academic | False (already) |
| `admission_clerk` | Admission Clerk | 45 | institution | academic | False (already) |
| `institution_admin` | Board Provisioner (display only) | 40 | campus | infra | True → False (Phase 3) |
| `watchman` | Watchman | 30 | campus | operational | True → False (Phase 3) |
| `board` | SmartBoard | 20 | self | — | True → False (Phase 3) |
| `student` | Student | 10 | self | student | True → False (Phase 3) |

### 2.2 Curated On-Demand Role Templates (`ROLE_TEMPLATES`)

| role_key | display_name | rank | scope_class | axis | Default Permissions |
|---|---|---|---|---|---|
| `registrar` | Registrar | 70 | institution | academic | admission:*, student:*, tc:*, withdrawal:view |
| `accounts` | Accounts Officer | 50 | institution | academic | fee:*, refund:*, accounts:*, report:export |
| `exam_cell` | Examination Cell | 70 | institution | academic | exam:*, report:view/export |
| `dean` | Dean | 70 | department | hod | academic:*, faculty:view, student:view, report:view |
| `warden` | Warden | 50 | campus | operational | hostel:*, leave:approve, student:view |
| `hostel_admin` | Hostel Admin | 50 | campus | operational | hostel:*, kitchen:*, stores:*, student:view |
| `store_keeper` | Store Keeper | 40 | campus | operational | stores:*, kitchen:stock:view |
| `kitchen_manager` | Kitchen Manager | 50 | campus | operational | kitchen:*, stores:stock:view |
| `transport_manager` | Transport Manager | 50 | institution | operational | perimeter:*, accounts:vehicle-expense:*, report:view |
| `viewer` | Viewer (Read-Only) | 20 | institution | academic | *.view (all modules) |
| `vice_principal` | Vice Principal / Campus Admin | 80 | campus | oversight | academic:*, admission:*, fee:*, exam:*, report:* |

**Note:** `scope_class` uses `campus` for warden/hostel_admin/store_keeper/kitchen_manager because `hostel` and `stock_location` are not valid scope classes in the DB CHECK constraint. These roles use `scope_type='campus'` with `scope_id` pointing to the hostel/stock location ID (repurposing campus scope). A future migration may add dedicated `hostel` and `stock_location` scope classes.

### 2.3 Role Presets

| Preset | Roles Included |
|---|---|
| `solo_operator` | super_admin, principal, admin, hod, faculty, student, board, registrar, accounts, exam_cell, dean, warden, hostel_admin, store_keeper, kitchen_manager, transport_manager, viewer, vice_principal, accountant, admission_clerk |
| `departmental` | super_admin, principal, admin, hod, faculty, student, board, watchman, institution_admin, accountant, admission_clerk, registrar, accounts, exam_cell, dean, vice_principal |
| `committee` | super_admin, principal, admin, hod, faculty, student, board, watchman, institution_admin, registrar, accounts, exam_cell, dean, vice_principal |

### 2.4 Capability Reverse-Derivation Mapping

See §1.5 for the full `PERMISSION_TO_CAPABILITIES` specification. `RoleCapabilityOverride` (explicit OFF/ON) is applied on top as a final withhold/grant layer.