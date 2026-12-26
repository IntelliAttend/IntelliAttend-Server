# Employee Management System — Implementation Status (honest matrix)

Last updated from live verification on scratch DB `intelliattend_test` (port 5435).
Nothing here claims production deployment; all changes are uncommitted in the worktrees.

## A. Architecture audit — reused, not duplicated

| Area | Existing capability reused |
|---|---|
| Tenancy/RBAC | `scope_select`/`guard_fetch_or_none`, `authorize(permissions=[...])`, tenant context middleware |
| Auth/session | Firebase auth + `ia_session` cookie (SameSite fixed for http dev) |
| Admission OTP | `GuardianOtpService` over `phone_otp_challenges` — parameterised by `purpose` (`guardian_phone` / `employee_phone`); same code lifecycle (salted SHA-256 hash, 10-min TTL, 5 attempts, resend cooldown, send caps, failure lockout, single-use consume) |
| WhatsApp | Existing OpenWA `send_text` gateway; `delivery_status="accepted"` never reported as delivered |
| Masters | Departments (`/api/v2/admin/departments`) and campuses/branches (Structure) — no duplicate master tables created |
| Audit | `AuditService.log_action` |
| UI | AdminPanel MUI design system (`@features/platform/ui`: PageHeader/StatCard/Panel/StatusChip/EmptyState/LoadingRows/ErrorState, `Reveal`), New Admission wizard pattern (Stepper, local draft, sticky footer, `DateField`, snackbar), Guardian OTP block pattern |

## B–F. Implemented (with live evidence on scratch DB)

- **Foundation (Phase 1):** `employees`, `employee_employment_events` (append-only), `employee_onboarding_invitations` (hashed token) + migration `u1a2b3c4d5e6` (applied on `intelliattend_test` only). Employee code + official email identity generation (unique, duplicate-name safe; mailbox provisioning is an external dependency — identity only). Aadhaar stored hash+encrypted+last4, never returned; mobile masked.
- **Enrollment (Phase 2):** Separate **EMPLOYEES** sidebar group (like Admissions). Enroll Employee wizard = New Admission process (3 steps: Employee → Employment & Organization (optional) → Review, local draft autosave, step gating). Hierarchy / Designation / System Role are three separate fields. **WhatsApp OTP verification in the wizard mirrors `GuardianOtpVerification`**: send/verify against the entered mobile, field locks when verified, verified stamp is consumed single-use at create and stored as `mobile_verified_at/by`. Verified live: EMP00004 + EMP00005 stamped; wrong code rejected with attempt counting.
- **Self-onboarding (Phase 3):** Signed single-use invite link (7-day, HMAC, bound to employee+institution+phone, `sha256(token)` hashed at rest and verified at resolve, marked used on submit). Public page has an **OTP gate**: code is sent only to the number on the employee record (tenant context derived from the token-bound employee row); verify stamps `mobile_verified_at` and sets `onboarding_status=otp_verified`; **submit is refused (403) until verified** (server-enforced). Behind the gate is the **5-step wizard** (Personal incl. photo URL → Professional qualifications/experience rows → Emergency contacts → Skills questionnaire → Review + mandatory declaration/consent recorded in `skills.declaration`), with per-device local draft autosave. **Skills questions are institution-configurable** (`employee_onboarding_questions`, migration `x3c4d5e6f7a8b9`): admin CRUD + activate/deactivate + explicit "load starter set" (8 questions) in Employee Setup; answers stored keyed by question key. **Admin review/approve/reject** implemented (`POST /{id}/onboarding/approve|reject`, Manage → Pending review filter): submitted → approved (draft→active) or rejected (stays draft), event+audit recorded. Verified live end-to-end (EMP00003 wizard submit → approve; EMP00002 reject). **Universal invite delivery (all employee types — faculty, drivers, support staff):** Send Invite attempts WhatsApp **and** email (personal email via SMTP `send_email`) and returns per-channel statuses (`channels[]`); the admin dialog shows both statuses, a copyable link, and a **printable invite slip** for employees without a smartphone. **Admin-assisted verification** covers employees with no WhatsApp/email access: an authorized admin attests in-person identity (`POST /{id}/onboarding/assisted-verify`, perm `employee.onboarding:approve`), stamping `mobile_verified_at/by=admin` + `ASSISTED_VERIFIED` event/audit; the wizard then unlocks on the office computer. Verified live (EMP00017 assisted → `otp_verified`). **Photo/document upload implemented**: token-bound, OTP-verified `POST /public/onboard/{token}/upload` via the platform ObjectStore (R2/local by config), type+size validation (photo ≤5MB images, documents ≤10MB PDF/images/text), malware scan hook, tenant-namespaced keys `employees/{institution}/{employee}/{kind}/{random}`; wizard upload controls in Step 1 (photo) and Review step (documents). Verified live (EMP00005 photo+PDF stored, persisted on submit, files on disk via local adapter). Phase 3 is complete; remaining Phase 3-adjacent item is serving uploaded files back to admins (presigned/proxied download) with the profile/documents UI in Phase 4.
- **Management (Phase 4):** Landing with real stats (`GET /employees/stats`), directory with search/pagination/full filters (department, category, employment type, onboarding, DOJ range, designation, hierarchy, branch), deactivate (Dialog + reason) / reactivate, inactive view, pending-review view, send-invite (WhatsApp/email/channels). **Employee profile page** (`/employees/manage/{id}`) with tabs: Overview, Personal, Employment, Organization, Qualifications, Skills, Emergency, Documents (secure download via `GET /{id}/documents/{key}` with prefix guard), Attendance (honest placeholder), History. **Edit Employee** dialog with controlled fields; organizational changes recorded as `ORG_CHANGED` events with full before/after state. `GET /{id}/history` returns append-only events. Verified live (EMP00004 edit → designation change → `ORG_CHANGED` history; EMP00005 document download 200; filters counts). Fixed live-discovered date-string bug on public submit (`dob` string → `date` conversion in submit/update).
- **No hard delete** anywhere (no endpoint, no UI); deactivation preserves the record.

## Later corrections (validated live)
- **Unique mobile per institution** — service precheck (409) + DB unique constraint `uq_employees_institution_mobile` (migration `y4e5f6a7b8c9`, duplicate-guard in migration refuses dirty data; scratch test duplicates removed first). Verified: second create with same mobile → 409.
- **Onboarding submit** — date-string→`date` conversion on submit/update; verified API and UI submit end-to-end.
- **Mandatory supporting document at submit (loophole fix)** — public wizard Submit/Resubmit stays disabled until at least one uploaded supporting document is present (Review step shows a warning), and `submit_public_onboarding` server-enforces the same gate (422) counting only real uploads under `employees/{institution}/{employee}/document/…`; profile photo does not satisfy it. The public wizard contains no Salary/Attendance steps (admin-only profile tabs).
- **DOJ auto** — removed from enrollment input; shown locked as “Date of joining (auto)”; backend ignores client DOJ at create.
- **Branch restored / Branch group removed** — Enroll and Edit use Branch dropdown from Structure campuses.
- **City dropdown** — full district lists for all 28 states + 8 UTs (`DISTRICTS_BY_STATE`); verified Telangana → 33 districts.
- **Phase 4** — profile, edit, ORG_CHANGED history, directory filters, document download delivered.
- **QA Stage 2 fixes (D1/D3/D5/D7–D10):** raw `mobile_number` removed from API output (masked only; verified absent live); frontend RBAC gating via existing `useCan`/`Can` mirror (Salary/Attendance tabs, Setup panels, mutating buttons — backend `authorize()` remains source of truth, admin flow verified unaffected); dead `POST /{id}/onboarding/invite` route + `send_onboarding_invite`/`build_onboarding_url` removed (zero frontend callers confirmed; already-issued public links still resolve/submit); reporting manager now resolved to display name (`reporting_manager_name`, batched on lists); invite-token failures normalised to 403 incl. malformed tokens (was 500 — caught live in Stage 2 verification); `branch_group`/`hierarchy` stripped from ORG_CHANGED diffs (columns kept); CSV export streams page-by-page and attendance summary aggregates in SQL. Regression suite `backend/tests/workflow/test_employee_module_qa.py` (12 tests) + guardian OTP suite pass. Deferred by decision: D2 RLS (platform), D4 attendance linking product design, D6 SMTP credentials, payroll-run scope.
- **Stage 4 sign-off checks (local snapshot, read-only):** single Alembic head `z7a8b9c0d1e2`; duplicate-mobile sweep 0 groups and duplicate-user_id sweep 0 groups on the snapshot; employee migration segment (`z6→z7`) upgrade + downgrade offline `--sql` dry-runs clean (full-chain from-empty generation hits the documented platform bootstrap caveat, pre-existing and unrelated); whole-DB `pg_dump`→restore into a temp DB verified (44 employees, alembic head intact, temp DB dropped — table-scoped restores fail FK by design, snapshots must be whole-DB). **Blocked for staging:** deployed `api-stage` returns 404 for `/api/v1/employees` (module not yet deployed there — changes are local/uncommitted), no staging credentials or low-privilege (`employee.view`-only) account available locally, SMTP keys absent from local `.env`, and no controlled WhatsApp handset. Verdict: **NO-GO for production until** the module is deployed to staging and Sections 2/3/4.3 are executed there with real evidences; local equivalents (RBAC code gating, enroll→link→derived attendance→streaming CSV→deactivate smoke, full regression green) are complete.
- **Admissions-style workflow & progress:** lifecycle Enrolled → Invited → Mobile verified → Submitted → Approved mirrors Admissions' state/next-action pattern (`NEXT_ACTIONS` in `features/employees/workflow.ts`). Backend computes profile completeness (`onboarding_progress` % + `onboarding_tabs` over Personal/Address/Qualifications/Emergency/Skills/Documents/Photo) exposed on every employee payload and in stats recent; Manage shows the same CircleProgress ring + % + tier chip as Admissions with primary next-action buttons (Onboarding link / Approve outlined primary, Reject secondary); Profile shows an “Onboarding progress” panel (big %, progress bar, section chips, lifecycle Stepper with rejected state flagged). Regression test `test_onboarding_progress_from_profile_sections` covers 0% → 100%.
- **Un-merged Enroll/Onboarding (link version restored):** Enroll ends at enrollment and immediately shows a generated secure onboarding link (Copy/Open/Manage/Enroll-another); the embedded assisted onboarding phase, `assisted-submit`, and assisted document upload were removed (routes now 404). Onboarding is completed by the employee via the public link (`POST /{id}/onboarding/link` mints the token — no WhatsApp/email sending from the system, admin shares manually; `GET /linkable-users` naming aside, link creation is permission `employee.onboarding:invite`). Manage rows and the Profile header expose an **Onboarding link** dialog for employees in `not_invited`/`invited`/`otp_verified`. The public wizard contains only Personal, Professional, Emergency, Skills and Review steps — **no Salary, no Attendance** (both live only as admin profile tabs). Already-issued links keep working; assisted in-person mobile verification remains available from Manage.
- **Send Invite removed (all surfaces)** — no Send Invite button/dialog/copy-link/print-slip in Enroll, Manage, or Profile; Enroll no longer auto-invites. Onboarding in Enroll now submits via admin **assisted-submit** (`POST /{id}/onboarding/assisted-submit`, `EMPLOYEE_ONBOARDING_APPROVE`) and uploads via `POST /{id}/documents/upload` — verified live: assisted employee `submitted` with **0 invitations** created. Legacy public token link endpoints remain for already-sent links (verified OTP/upload/submit regression). Hierarchy also removed from Manage filters.

## G. RBAC

`employee:*` permissions added (backend enum/policy + frontend mirror): create/view/update/deactivate/reactivate/view_inactive, onboarding invite/review/approve, attendance view/manage/report, reports view/export, salary view/manage, compliance view/manage. Admin routes enforced server-side via `authorize(...)`. ADMIN policy grants the employee set in the foundation; least-privilege role templates are a follow-up hardening item.

## H. WhatsApp/OTP status

- Enroll-wizard OTP: **implemented and tested** (dev-echo locally; real delivery needs a connected OpenWA session — gateway acceptance is not delivery).
- Public onboarding OTP gate: **implemented and tested** (same service, `purpose=employee_phone`).
- Invite WhatsApp send: implemented; local delivery fails honestly (`delivery_status="failed"`) when OpenWA is not connected. No real-number delivery test performed.

## I–K. Remaining phases (implemented on scratch, pending user review/test)

- **Attendance (Phase 5):** audit found existing attendance is student-centric (`attendance_records.student_id`, `attendance_summary` per student/course; `attendance_sessions.faculty_id` = conducting teacher) plus user-keyed `leave_requests`. Implemented `GET /{id}/attendance-summary` (`employee.attendance:view`) deriving sessions conducted + leave counts/days for the employee's linked login user (`employees.user_id`); unlinked employees get an honest “not linked” message — no second attendance system, no fabricated data. Profile Attendance tab now shows this real summary. Daily attendance marking for non-faculty employees is NOT built (would be a new operational system, needs product decision). **D4 Option A implemented:** tenant-validated Link/Unlink login account (`POST /{id}/link-user`, `POST /{id}/unlink-user`, `GET /linkable-users`, all `employee:update`); same-tenant enforcement (cross-tenant/nonexistent → 404), one-login-one-employee (409 pre-check + partial unique index `uq_employees_user_id_linked`, migration `z7a8b9c0d1e2`), `USER_LINKED`/`USER_UNLINKED` events + audit; Profile Attendance + Organization tabs expose a searchable link control (gated by `employee:update`) that live-refreshes derived attendance on link/unlink. Verified live + regression test `test_d4_link_unlink_cycle_and_attendance_flip`.
- **Reports/exports (Phase 6):** implemented `GET /export` (`employee.report:export`) — filtered CSV directory export (mobile masked), plus **Export CSV** button in Manage applying current filters/search. Landing stats remain the summary report. PDF/Excel/branded payslip exports are NOT built.
- **Salary + PF/ESI (Phase 7 foundation, redesigned after research):** finance audit found no payroll schema (fees module is student fees). Purpose (researched): a salary structure is the effective-dated entitlement record — Earnings (Basic/DA/HRA/Conveyance/Special/Bonus/Overtime) sum to **Gross**; employee PF/ESI + fixed deductions (Professional Tax, fixed TDS, other) give **Net take-home**; employer PF/ESI on top give **CTC**. Basic anchors PF/gratuity. Implemented effective-dated `employee_salary_structures` (earnings `components` + fixed `deductions`) + institution-entered `employee_statutory_configs` incl. employer PF rate (migrations `z5f6a7b8c9d0`, `z6a7b8c9d0e1`, scratch only): Profile **Salary** tab shows the three sections with monthly/annual Net & CTC, a Set/Revise form with live preview, and history; statutory config CRUD in Employee Setup. Rates/ceilings/basis are data only — never hardcoded; blank config ⇒ no estimate with an explanatory note. **All amounts are validated ≥ 0 and finite** (frontend `min=0` + message, backend 422; all-zero rejected; Basic Pay required > 0 in UI). **Currency is a dropdown** (INR/USD/EUR/GBP/AED/SGD/AUD/CAD/JPY/CHF/NZD/ZAR) enforced by a backend whitelist. Verified: Basic ₹30,000 + HRA ₹12,000 + Conveyance ₹1,600 + Special ₹6,400 ⇒ Gross ₹50,000; PF ₹1,800 each side (wage capped ₹15,000); ESI ineligible above ceiling; fixed PT ₹200 ⇒ Net ₹48,000/mo (₹576,000/yr), CTC ₹51,800/mo (₹621,600/yr); negative/bad-currency/all-zero payloads → 422. Payroll runs/disburse/payslips are NOT built.
- **Configurable masters CRUD:** implemented `employee_master_options` (employment_type / category / designation) with Employee Setup CRUD + “load defaults” seeding (13 values), activate/deactivate (no delete), and Enroll/Edit/Manage dropdowns consuming masters with built-in fallback. Designation becomes a dropdown only when configured. Departments/campuses still reuse Structure; reporting managers still use existing users. (Hierarchy and branch group were removed from the UI per product direction and are not masters.)
- **Admin review/approve, document upload/storage, photo upload:** already implemented in Phases 3–4 (the earlier “pending” line was stale and is removed).

## L. Security notes

Server-side RBAC + tenant scoping on all admin endpoints; hashed single-use OTPs (never plaintext stored/logged outside dev-echo), attempt limits/cooldowns/caps inherited from the OTP service; invite tokens signed, expiring, single-use, phone+institution bound; Aadhaar masked/encrypted; public OTP phone taken from the DB record only. Outstanding hardening: automated tenant-isolation/IDOR test suite for the new tables, session revocation on deactivate (employee login accounts are not yet provisioned from employee records), file-validation when uploads land.

## M. Tests actually executed

- `python -m py_compile` on all touched backend files — pass.
- AdminPanel `npx tsc -b --noEmit` — pass (exit 0).
- Live browser/API on scratch DB: login/session persistence; employee create (EMP00001–00005 incl. OTP-stamped EMP00004/00005); invite generation; public resolve/submit; token reuse after submit → 403; wrong OTP → 400 with attempts-left; public OTP gate lock → verify → unlock → submit (EMP00002).
- Not executed: automated test suites, real WhatsApp delivery, production migration, cross-tenant automated tests.

## Foundation Architecture Audit (executed on `intelliattend_test`)

Date: 2026-12-16. Method: live PostgreSQL introspection (`information_schema`/`pg_constraint`/`pg_indexes`), source inspection, and executed API/DB tests. Scratch DB only; production/school DBs untouched.

### Verified correct
- Unique `(institution_id, employee_code)` and `(institution_id, official_email)`; code/email generators check-then-insert with DB backstop.
- `employees.user_id` optional: employees exist without login accounts; create grants no login.
- Deactivation revokes linked login (`auth_status="revoked"` checked per-request in `authorize()`), records reason/actor/timestamp, appends employment events. No DELETE endpoint anywhere.
- OTP: salted SHA-256 hashes only; purpose isolation proven both ways (guardian code → employee verify 400; employee code → guardian verify 400; correct purpose 200). Wrong code decrements attempts (persisted). Employee challenges stamped with institution (6/6 rows non-null).
- Invite: signed HMAC token, 7-day expiry, single-use (reuse after submit → 403), phone+institution bound.
- Frontend RBAC mirror + server-side `authorize()` on every admin route; unauthenticated → 401 (executed).
- `test_guardian_otp.py` regression: exit 0 after all changes.

### Defects found and corrected (migration `w2b3c4d5e6f7`, applied on scratch)
1. **Cross-tenant department FK** — plain FK allowed Institution A employee → B department. Fixed: composite FK `(institution_id, department_id) → departments(institution_id, id) ON DELETE SET NULL (department_id)` + `UNIQUE(institution_id, id)` on departments + service validation (422). Proven at API (422) and DB (FK violation on direct insert).
2. **`reporting_manager_user_id` unconstrained** — bogus/foreign manager IDs accepted. Fixed: FK to `users(id) ON DELETE SET NULL` + tenant validation (422 for foreign/nonexistent). Proven.
3. **`employees.institution_id` nullable** — tenant ownership not mandatory. Fixed: NOT NULL (all existing rows verified non-null first).
4. **Concurrent create race** — 3/8 parallel creates failed 409 pre-fix (count-based codes). Fixed: unique-constraint backstop + retry-with-backoff (10 attempts). Post-fix retest: 8/8 × 200, unique codes.
5. **Lifecycle transitions unguarded** — deactivate/reactivate were idempotent overwrites and reactivation conflated draft→active. Fixed: deactivate only from draft/active, reactivate only from inactive, else 409. Proven 200/409/200/409.
6. **Invite `token_hash` decorative** — stored hash never consulted at resolve. Fixed: stored hash is now `sha256(token)` and resolve verifies it (legacy `sha256(url)` accepted for pre-fix invites). Proven: tampered hash → 403, restored → 200.
7. **OTP consume not atomic** — concurrent consumes could double-claim. Fixed: `FOR UPDATE` row lock on PostgreSQL in `consume_verified_phone`.
8. **Missing tenant-leading indexes** — added `(institution_id, onboarding_status)`, `(institution_id, is_active)`, `(institution_id, created_at)`, `(employee_id, created_at)` on events.
9. (Earlier in foundational work) events/invitations FK `CASCADE` → `RESTRICT` — proven: DELETE of employee with history rejected at DB level.

### Documented risks / by-design decisions (not defects silently introduced)
- **RLS not effective:** employee tables have RLS disabled and the app role is SUPERUSER+BYPASSRLS (platform-wide pattern). Isolation therefore depends on service-layer scoping (`scope_select`, `guard_fetch_or_none`, tenant validation, composite FKs). Cross-tenant read test executed: foreign employee ID → 404, no list leak. Changing DB roles/RLS is a platform program, out of this mission's safe scope.
- **Login restore on reactivation is deliberately NOT automatic:** reactivation restores employment status only; restoring a revoked login is a separate authorized provisioning action (documented in code).
- **Verify-replay:** re-verifying an already-verified (unconsumed) code within the 30-min window returns success idempotently; consumption at enroll is single-use. Same semantics as admissions guardian flow.
- **Events table has no immutability trigger:** append-only by application convention (no update/delete endpoints); DB-level append-only enforcement (trigger/revoke) is a recommended hardening follow-up.
- `users.institution_id` nullable (legacy platform schema) — manager tenant enforced in service, not DB.

### Tests executed (actual results)
| Test | Result |
|---|---|
| Cross-tenant department via API | 422 ✓ |
| Cross-tenant / nonexistent reporting manager via API | 422 / 422 ✓ |
| Direct-SQL cross-tenant dept insert | FK violation ✓ |
| Direct-SQL bogus manager insert | FK violation ✓ |
| Direct-SQL delete employee with history | RESTRICT violation ✓ |
| Concurrent creates ×8 (same name) | 8/8 × 200, unique codes ✓ (was 5/8 pre-fix) |
| Lifecycle guards | deactivate 200 → again 409 → reactivate 200 → again 409 ✓ |
| OTP purpose isolation (both directions) | 400 / 400, correct purpose 200 ✓ |
| Unauthenticated list | 401 ✓ |
| Cross-tenant read by ID | 404, no list leak ✓ |
| Invite hash tamper | 403; restored → 200 ✓ |
| Guardian OTP regression suite | pytest exit 0 ✓ |
| `py_compile` touched files / `tsc -b --noEmit` | pass / pass ✓ |
| Migration `w2b3c4d5e6f7` upgrade on scratch | applied, head verified ✓ |

Not executed: RBAC denial for a live non-admin role (only one login in scratch; routes inspected — every admin route has `authorize(permissions=[...])`), real WhatsApp delivery (needs connected OpenWA), production migration.

### Production-readiness assessment
**Conditional GO for the foundation on scratch; NO-GO for production data migration until:** (1) migration `w2b3c4d5e6f7` is reviewed against production data (null `institution_id` sweep + department tenant consistency check queries in the migration notes), (2) a non-admin RBAC test account validates permission denials live, (3) OpenWA is connected for real delivery verification. Remaining feature work (5-step wizard, review/approve, profile, attendance, reports, salary/PF-ESI) is unchanged from below.

## N–Q. Build/deploy, dependencies, limitations, next actions

- Build: backend starts on `127.0.0.1:8020`; panel on `localhost:5173`. Migration applied **only** on scratch `intelliattend_test` — `intelliattend_school`/production untouched. No commits made.
- External dependencies: connected OpenWA session for real WhatsApp/OTP delivery; institution email domain + mailbox provisioning for official email accounts; verified PF/ESI statutory sources when Phase 7 starts.
- Known limitations: daily attendance marking for non-login employees not built (derived summary only for linked users); no payroll run/payslip PDF; email invite delivery needs SMTP config (Send Invite UI removed — assisted onboarding is the flow); automated RBAC/tenant test suite still pending. Employee profile now reachable via canonical `/employees/{id}` (landing-page names clickable) as well as legacy `/employees/manage/{id}`.
- Recommended next order: (1) user review/test of Phases 5–7 + masters on scratch; (2) decide daily employee attendance marking scope; (3) payslip/payroll-run design if required; (4) automated RBAC/tenant/OTP test suite; (5) production migration review (heads: `z5f6a7b8c9d0`).
