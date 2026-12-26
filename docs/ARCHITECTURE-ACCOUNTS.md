# Architecture: Vouchers & Accounts Settings

This document describes the **Vouchers** feature and the **Accounts Settings**
surface in the IntelliAttend Admin Panel + backend. It reflects the current
code (router/service/models/UI) as of this update.

## Common pattern

- **Frontend (Admin Panel):** React (Vite + MUI) pages in
  `IntelliAttend-AdminPanel/src/features/accounts/pages/*`, hooks in
  `src/features/accounts/hooks/useAccounts.ts`, typed API client in
  `src/features/accounts/api.ts` (shared authenticated `apiClient`, base
  `/api/v1/accounts`).
- **Backend:** FastAPI routes in
  `backend/app/modules/accounts/router.py`, business logic in
  `backend/app/modules/accounts/service.py`.
- **Models:** `backend/app/models/accounts.py` (and cross-module references in
  `app/models/student_expenses.py`, `app/models/stores.py`).
- **Tenancy/audit:** tenant-scoped queries (`institution_id`), permission-gated
  endpoints (`ACCOUNTS_*` permissions), append-only audit events (`_audit`).

---

## 1. Vouchers

### 1.1 Frontend

| Concern | Implementation |
|---|---|
| Create / edit voucher | `pages/VoucherEntry.tsx` (`useCreateVoucherEntry`, `useUpdateVoucher`, `useNextVoucherNumber`, `useVoucherConfig`) |
| Manage vouchers (filters/sort/pagination/print/PDF/Excel/cancel) | `pages/ManageVouchers.tsx` (`useVouchers`, `useCancelVoucher`) |
| Voucher detail (audit trail, cancel) | `pages/VoucherDetail.tsx` (`useVoucher`) |
| Legacy form | `pages/VoucherForm.tsx` |
| Reports/exports | `pages/Reports.tsx`, `pages/Ledger.tsx`, `pages/FuelReport.tsx`, `utils/voucherPdf.ts`, `api.ts` export helpers |
| Shared UI | `components/AccountsUi.tsx` (`SectionCard`, `AccountsTable`, `ErrorNote`, `ActionSnackbar`, `StatusChip`) |

Key UI flows:
- **Create/edit (`POST /vouchers/entry`, `PUT /vouchers/{id}`):** validates type,
  amount, accounts/head/mode; builds a balanced voucher payload; saves via the
  voucher-entry service path.
- **Cancel:** in-app dialog (not a native prompt) showing the voucher number,
  explaining that cancellation posts a reversal while retaining the original
  voucher, requiring a **Reason**, with **Cancel** / **Confirm Cancellation**.
  Calls `POST /vouchers/{id}/cancel`.
- **Discard unsaved entry:** in-app dialog "Discard unsaved voucher entry?"
  explaining unsaved changes will be lost, with **Keep Editing** / **Discard
  Changes** (no native `window.confirm`).

### 1.2 Backend endpoints (actual router)

```
GET    /vouchers                          list vouchers (filters/sort/pagination)
GET    /vouchers/config                   voucher types/statuses/payment modes + entry rules
GET    /vouchers/next-number              next voucher number (type/date aware)
GET    /vouchers/parties                  party suggestions
GET    /vouchers/{voucher_id}             voucher detail
GET    /vouchers/{voucher_id}/pdf         single-voucher PDF
POST   /vouchers                          create voucher (generic)
POST   /vouchers/entry                    create voucher entry (UI payload)
PUT    /vouchers/{voucher_id}             update voucher
POST   /vouchers/{voucher_id}/approve     approve
POST   /vouchers/{voucher_id}/post        post to ledger
POST   /vouchers/{voucher_id}/cancel      cancel (body includes reason) + reversal
GET    /vouchers/export/{format}          export list (excel|pdf)
```

Related accounts endpoints also used by the Accounts area: ledger
(`/ledger/branches`, `/ledger/report`, `/ledger/export`, `/ledger/print`,
`/ledger/transaction/{id}`), dashboard (`/dashboard`), reports (`/reports/{report}`),
and module-specific fuel/vehicle-expense/cheque/stores/student-expense routes
(see `router.py` for the full list).

### 1.3 Models & status/reversal mechanics

Core models (`models/accounts.py`): `AccountsSettings`, `AccountHead`,
`Account`, `AccountOpening`, `Voucher`, `VoucherLine`, `LedgerEntry`, `Cheque`,
`ChequeEvent`, `Vehicle`, `VehicleExpense`, `FuelEntry`, `FuelMaster`,
`PayeeType`, `AccountsAuditEvent`, `AccountsNotificationSetting`,
`AccountsNotificationHistory` (plus financial-year/sequence support).

Voucher statuses: `DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `POSTED`,
`CANCELLED` (config also exposes these labels).

- **Approve:** only `PENDING_APPROVAL` -> `APPROVED` (records approver/time, audit).
- **Post:** posts balanced ledger entries (`LedgerEntry` per line, running
  balance per account). Enforces period-lock/approval-threshold rules from
  settings; marks voucher `POSTED` (audit).
- **Cancel:** append-only reversal. For each existing ledger entry inserts a
  reversing `LedgerEntry` (debit/credit swapped, `reversal_of` set, narration
  prefixed "Reversal:"); sets voucher `CANCELLED` with reason/actor/time; marks
  linked `VehicleExpense`/`FuelEntry` cancelled and cancels linked cheques via
  cheque events. Original voucher/ledger rows are retained (no destructive
  delete). Audit event recorded.

### 1.4 Cross-module posting / source domains

Vouchers carry `source_domain` (e.g. `ACCOUNTS`, `FUEL_ENTRY`,
`VEHICLE_EXPENSE`, `STORES`, `FEES`, `STUDENT_EXPENSES`). Accounts service
contains posting bridges/idempotent handlers such as fee receipt posting and
store-document posting; fuel/vehicle expense flows create/cancel vouchers within
the accounts module; student-expenses posts vouchers with source domain
`STUDENT_EXPENSES` (see `student_expenses` module). Replays/idempotency are
guarded by source-domain + reference checks where applicable.

---

## 2. Accounts Settings

### 2.1 Frontend (actual Settings page)

`pages/Settings.tsx` currently renders these sections (one copy each):

1. **Voucher numbering** - Manual/Automatic toggle (`voucher_number_mode`) + Save.
2. **Payment Methods & Default Accounts** - default Cash account selector,
   "Add cash account" dialog (creates a CASH `Account` via `POST /accounts`),
   payment-method chips + "Add Payment Method"; saves `payment_modes` and
   `default_cash_account_id`.
3. **Voucher Settings — Payee Type Management** - search/add/edit/toggle/delete
   Payee Types; delete uses an in-app confirmation dialog and is blocked when in
   use.
4. **Chart of Accounts** - embedded `AccountsChart` (Heads/Accounts tabs; add
   head/account; per-account **Remove** action with confirmation dialog calling
   `DELETE /accounts/{id}`).
5. **Notification recipients & templates** - per-event recipients/template/enabled
   (`/notifications/settings`).

There is no "Notification history" section in the current UI.

### 2.2 Settings model/service capabilities (backend)

`AccountsSettings` (model) and `get_settings`/`update_settings` (service) also
support configuration beyond what the current Settings UI edits, including:
`voucher_number_format`, `voucher_prefixes`, `voucher_sequence_start`,
`allow_manual_override`, `allow_future_dates`, `allow_past_dates`,
`past_date_limit_days`, `period_lock_date`, `payment_mode_defs`,
`default_bank_account_id` (legacy/compat), `negative_balance_action`,
`duplicate_reference_behavior`, `require_reference_no` / `require_narration` /
`require_attachment`, `print_voucher_after_save`, `restrict_heads_to_admins`,
`dual_approval_ceiling` (approval threshold), `financial_year_start_month`,
`base_currency`, and `payment_parties`. `voucher_config` exposes entry rules
and enabled payment modes to the voucher-entry UI.

### 2.3 Backend endpoints (actual router)

```
GET    /settings
PUT    /settings

GET    /payee-types
POST   /payee-types
PUT    /payee-types/{payee_type_id}
POST   /payee-types/{payee_type_id}/toggle
POST   /payee-types/{payee_type_id}/default
DELETE /payee-types/{payee_type_id}

GET    /account-heads
POST   /account-heads
GET    /accounts
POST   /accounts
DELETE /accounts/{account_id}

GET    /notifications/settings
POST   /notifications/settings
GET    /notifications/history
```

### 2.4 Deletion semantics

- **Account delete (`DELETE /accounts/{id}`):** soft-deletes the account
  (`is_active = False`), writes an audit event, and preserves history rows.
  It is blocked (`ACCOUNT_IN_USE`) when referenced by account openings, voucher
  lines, ledger entries, fuel-entry debit/credit/cash account refs, cheques, or
  student-expense records; it also clears default cash/bank account refs in
  settings when needed. `list_accounts` returns active accounts.
- **Payee type delete:** blocked when in use by vouchers; otherwise soft-deleted.

---

## 3. Shared UI conventions

- IntelliAttend Accounts components (`SectionCard`, `AccountsTable`, `ErrorNote`,
  `ActionSnackbar`, `StatusChip`).
- Native `window.confirm`/`window.prompt` are not used for Accounts flows;
  destructive/confirm actions use in-app MUI dialogs (cancel voucher, discard
  unsaved voucher, remove account, delete payee type).
- Backend errors surface as structured `detail.error_code`/messages; UI shows
  friendly messages where mapped.

## 4. Verification (local)

- Frontend: `npx tsc -b`, `eslint src/features/accounts`, `npm run build`,
  `vitest run src/features/accounts/pageSmoke.test.tsx`.
- Backend: `pytest tests/accounts` (includes account-deletion safeguard tests).

Manual / environment steps (not automated here): run `alembic upgrade head` in
production on promotion; rotate the Firebase Admin service-account key per
environment and keep it out of git; configure per-institute `logo_url` as
needed; push `feature/accounts-management` once GitHub write access is available.
