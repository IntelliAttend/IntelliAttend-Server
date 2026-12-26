# QA RBAC / endpoint matrix (dev/test)

Derived from the current capability constants in the AdminPanel and from
`ScopeBuilder` in `app/core/authorization.py`. The automated coverage asserts
each role's scope; HTTP endpoint execution still requires persona credentials.

| Role / persona | Accounts dashboard | Voucher entry | Stores dashboard | Stock / outward | Student Expenses | Hostel | Kitchen |
|---|---|---|---|---|---|---|---|
| `super_admin` | Allow (global) | Allow | Allow | Allow | Allow | Allow | Allow |
| `admin` | Allow (institution) | Allow | Allow | Allow | Allow | Allow | Allow |
| `principal` | Allow (read) | Deny | Allow (read) | Deny | Allow (read) | Allow (read) | Allow (read) |
| `hod` | Deny | Deny | Deny | Deny | Deny | Allow (department) | Deny |
| `faculty` | Deny | Deny | Deny | Deny | Deny | Deny | Deny |
| `student` | Deny | Deny | Deny | Deny | Own portal only | Own hostel only | Deny |
| `board` | Deny | Deny | Deny | Deny | Deny | Deny | Deny |
| `accounts_admin` | Allow | Allow | Deny | Deny | Allow (read) | Deny | Deny |
| `store_keeper` | Deny | Deny | Allow | Allow (own store) | Deny | Deny | Allow (stock-linked read) |
| `warden` | Deny | Deny | Deny | Deny | Allow (own hostel) | Allow (own hostel) | Allow (meal counts) |
| `student_expenses_admin` | Allow (read) | Deny | Deny | Deny | Allow | Deny | Deny |
| `institution_admin` | Deny | Deny | Deny | Deny | Deny | Deny | Allow (infrastructure) |

Scope rules asserted by `tests/tenancy/test_rbac_and_tenant_isolation.py`:

- global roles: no institution filter
- institution roles: `institution_id` only
- department roles: `institution_id + department_id`
- class roles: `institution_id + department_id + assigned_class_ids`
- student: own `student_id`
- custom personas use `scope_class="campus"` (institution) or department/class as assigned

Cross-tenant rule: a `scope_select()` query under tenant A can never return a
row whose `institution_id` belongs to tenant B. Tests cover vouchers, store
documents, admissions and student-expense accounts.
