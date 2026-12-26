# IntelliAttend Accounts — Detailed Status Report

**Scope (verified in code):** IntelliAttend Admin Panel accounts feature (`IntelliAttend-AdminPanel/src/features/accounts/*`) and backend accounts module (`IntelliAttend-Server/backend/app/modules/accounts/{router,service,exports}.py`, `app/models/accounts.py`). Other product areas (hostel, kitchen, smartboard, fees UI beyond shared integration points) were not fully audited except where accounts connects to them.

**Date:** 2026-12-17 (local workspace audit)

---

## 1. What is there (implemented)

### A. Accounts Settings (`src/features/accounts/pages/Settings.tsx`)

**Sections (one copy each):**
1. **Voucher numbering** — Manual/Automatic toggle (`voucher_number_mode`) + Save.
2. **Payment Methods & Default Accounts** — default Cash account selector; “Add cash account” (`+`) dialog (Code, Name, Head) creates a CASH account; payment-method chips; “Add Payment Method”; Save persists `payment_modes` + `default_cash_account_id`.
3. **Voucher Settings — Payee Type Management** — search, Add/Edit Payee Type dialog, Activate/Deactivate toggle, Set default, Delete (in-app confirm dialog; blocked when used). Uses payee-type API.
4. **Chart of Accounts** (embedded `AccountsChart`) — Heads/Accounts tabs; Add head/Add account; per-account **Remove** button with confirmation dialog (soft delete).
5. **Notification recipients & templates** — event selector, recipients, template, enabled switch, Save notification; shows configured notification rules.

**Not present in UI (by design/current state):** “Notification History” section (removed). No duplicate Chart of Accounts / Notification sections.

### B. Voucher Entry (`src/features/accounts/pages/VoucherEntry.tsx`)

**Sections/fields:**
- **1. Transaction Information:** Transaction Type, Voucher Number (manual override supported by rules), regenerate voucher number, Date, Reference No. (optional).
- **2. Transaction Amount:** Amount (single field), Payee Type (for party-based types), Head of Account, Mode of Payment, Cheque Number/Date/Bank Name (when cheque mode), (cash/bank account is auto-selected/hidden in UI).
- **3. Narration**
- **4. Supporting Documents** (attachment upload)
- **Summary & Actions:** transaction/voucher no/date/payee type/head/account/cash-bank/amount summary, “Print voucher after save” switch, Save/Save & Print, Clear, Print.
- **Dialogs/UX:** discard-unsaved confirmation dialog (“Keep Editing” / “Discard Changes”); validation errors shown inline/snackbar; save uses backend voucher-entry flow.

### C. Manage Vouchers (`src/features/accounts/pages/ManageVouchers.tsx`)

- Register/grid with filters: From/To Date, Transaction Type, Status, Head of Account, Mode, Search (voucher no/party).
- Actions: Refresh, Reset, Excel export, PDF export, column grouping/visibility/sort/resize, pagination.
- Row actions: View, Edit (when allowed), Print, Download PDF, View attachments, **Cancel voucher** (Ban icon, tooltip/aria “Cancel voucher.”).
- Cancel flow: in-app dialog with voucher number, reversal explanation, required Reason, Cancel / Confirm Cancellation (loading state). Calls cancel API; preserves existing reversal behavior.

### D. Voucher Detail (`src/features/accounts/pages/VoucherDetail.tsx`)

- Shows voucher details/audit info and supports cancel via in-app dialog (required reason, Confirm Cancellation, loading state, reversal messaging).

### E. Reports / Ledger / Fuel

- **Ledger** (`Ledger.tsx`): filter bar (branch/head/account/date/search/sort), report view styled to IntelliAttend branded template (teal/lime border, IntelliAttend+institution header, navy rule, summary cards Opening/Total Debit/Total Credit/Closing with Dr/Cr, table columns Date/Voucher No/Transaction Type/Reference No/Particulars/Debit/Credit/Balance, teal voucher no, bold balance, watermark, footer totals + “Powered by IntelliAttend”), CSV export, Excel/PDF export/print, transaction detail dialog.
- **Fuel Report** (`FuelReport.tsx`): filters + branded report view/table, CSV export button, Excel/PDF/print actions, totals/summary cards.
- **Backend exports** (`exports.py`): Excel/PDF builders for vouchers/ledger/fuel/vehicle expenses/cheques/receipts; branded PDF headers/footers/watermark/logo handling; ledger PDF aligned to spec (no Narration column, teal voucher no, bold balance, navy summary stroke).

### F. Backend accounts API (actual routes, `router.py`)

- **Settings:** `GET/PUT /settings`
- **Payee types:** `GET/POST /payee-types`, `PUT /payee-types/{id}`, `POST /payee-types/{id}/toggle`, `POST /payee-types/{id}/default`, `DELETE /payee-types/{id}`
- **Chart/accounts:** `GET/POST /account-heads`, `GET/POST /accounts`, `DELETE /accounts/{account_id}`
- **Vouchers:** `GET /vouchers`, `GET /vouchers/config`, `GET /vouchers/next-number`, `GET /vouchers/parties`, `GET/PUT /vouchers/{id}`, `POST /vouchers`, `POST /vouchers/entry`, `POST /vouchers/{id}/approve`, `POST /vouchers/{id}/post`, `POST /vouchers/{id}/cancel`, `GET /vouchers/export/{format}`, `GET /vouchers/{id}/pdf`
- **Ledger:** `/ledger/branches`, `/ledger/report`, `/ledger/export`, `/ledger/print`, `/ledger/transaction/{ledger_entry_id}`
- **Also present in accounts module:** dashboard, vehicle expenses, fuel entries/masters/reports/exports, cheques (to-be-cleared/sent-for-clearance/receipts/returns/status/history/export/print), notifications settings/history, audit, reports, stores/student-expenses related account surfaces (see router for full list).

### G. Data model (actual, `models/accounts.py`)

`AccountsSettings`, `FinancialYear`, `VoucherSequence`, `AccountHead`, `Account`, `AccountOpening`, `Voucher`, `VoucherLine`, `LedgerEntry`, `Vehicle`, `VehicleExpense`, `FuelEntry`, `FuelMaster`, `PayeeType`, `Cheque`, `ChequeEvent`, `AccountsAuditEvent`, `AccountsNotificationSetting`, `AccountsNotificationHistory`.

---

## 2. Connections established (working / wired)

| Connection | Status/Evidence |
|---|---|
| Admin Panel accounts pages → `accountsApi` (`/api/v1/accounts`) | Wired via `src/features/accounts/api.ts` + hooks |
| Settings UI → `GET/PUT /settings`, notifications settings, payee types CRUD, account heads/accounts create, account delete | Wired |
| Payee Type delete → in-app confirm dialog → `DELETE /payee-types/{id}` | Wired (no native confirm) |
| Account Remove → confirm dialog → `DELETE /accounts/{id}` (soft delete) | Wired; backend blocks `ACCOUNT_IN_USE` and audits |
| Voucher Entry → voucher config/next-number/payee types/accounts/heads + create/update voucher entry + artifact upload | Wired |
| Manage Vouchers → list/filter/export/print/PDF/detail/cancel APIs | Wired |
| Voucher cancel (Manage Vouchers + Voucher Detail) → `POST /vouchers/{id}/cancel` with reason | Wired; reversal behavior preserved in service |
| Ledger/Fuel report UI → report/export/print endpoints | Wired; CSV/Excel/PDF actions present |
| Backend cancel → reversal `LedgerEntry` rows (`reversal_of`, swapped debit/credit), voucher `CANCELLED`, linked fuel/vehicle expense/cheques updated, audit event | Implemented in service |
| Account deletion safety → checks openings/voucher lines/ledger/fuel refs/cheques/student-expense refs + clears default settings refs | Implemented in service |
| Cross-module posting references in code | Present (`FEES` receipt posting, `STORES` document posting; fuel/vehicle/student-expenses source domains/voucher flows) |

---

## 3. What is not there / gaps / not established

| Item | Status |
|---|---|
| **Notification History UI section** | Not present (intentionally removed from Settings UI). Backend endpoint `/notifications/history` still exists. |
| **Bank Transfer default-account selector in Settings UI** | Not present (removed); `default_bank_account_id` still exists in model/service for compatibility. |
| **Payment To / party field in Voucher Entry UI** | Not shown; name is auto-derived from selected Payee Type for party-required types (backend still stores/validates `party_name`). |
| **Full Settings UI for every `AccountsSettings` field** | Not exposed. Model/service support prefixes/sequence start/manual override, date/period lock, mandatory/validation rules, approval threshold, negative-balance/duplicate-reference behavior, print-after-save, restrict-heads-to-admins, etc., but current Settings page only edits numbering mode, payment modes, default cash account (+ notifications/payee types/chart). |
| **GitHub push** | Not established (PAT lacked write access / 403 earlier). |
| **Local Firebase Admin key validity** | Not established locally (`invalid_grant` / invalid JWT signature observed earlier) — portal invite/reset link generation blocked locally until rotated. |
| **Production DB migration applied** | Not confirmed here; `alembic upgrade head` must be run in production on promotion. |
| **Per-institute logo configuration** | Depends on environment data (`institution.logo_url`); not a code gap but an ops/config step. |
| **Pixel-perfect visual match to the screenshot template** | Not verifiable in this environment (image input not supported by this model); UI/PDF were aligned to the written spec. |
| **Native browser prompts in accounts** | None remaining in `src/features/accounts` (replaced by dialogs). (Other non-accounts modules still contain native confirms.) |
| **“REPORT-TEST” dummy DB records** | No code reference found; DB cleanup only as a guarded manual SQL (review SELECT first, transaction, explicit confirm/commit). |

---

## 4. Buttons/actions by key section (current)

### Settings
- Voucher numbering: **Manual/Automatic switch**, **Save**.
- Payment Methods & Default Accounts: Cash account dropdown, **+ (Add cash account)**, Add cash account dialog (**Cancel/Save**), payment-method chips (delete chip), **Add Payment Method**, **Save**.
- Payee Type Management: search, **Refresh**, **Add Payee Type**, per-row **Edit / Activate-Deactivate / Set default / Delete**; dialogs (**Cancel/Save**, **Cancel/Delete** confirm).
- Chart of Accounts: **Add head**, **Add account**, per-account **Remove**; dialogs **Cancel/Save/Remove**.
- Notifications: event/recipients/template/enabled inputs, **Save notification**.

### Manage Vouchers
- **Refresh**, **Reset**, **Excel**, **PDF**, **Show/Hide Filters**, **Add Voucher**, column menu/sort/hide/group controls.
- Row: **View**, **Edit** (conditional), **Print**, **Download PDF**, **View attachments**, **Cancel voucher** (conditional).
- Cancel dialog: **Cancel**, **Confirm Cancellation**.

### Voucher Entry
- Regenerate voucher number, file upload, **Save & Print / Save voucher / Save changes**, **Clear**, **Print** (after save), discard dialog **Keep Editing / Discard Changes**.

### Ledger / Fuel Report
- **Refresh/Reset/Show/Print/Excel Export/CSV** (as applicable), zoom/find/page controls.

---

## 5. Verification (latest)

- Frontend: `npx tsc -b` ✅, `eslint src/features/accounts` ✅, `npm run build` ✅, `vitest run src/features/accounts/pageSmoke.test.tsx` ✅ (10 passed).
- Backend: `pytest tests/accounts -p no:warnings` ✅ (**77 passed**, includes account-deletion safeguards).
- Hygiene: no secrets tracked (`serviceAccountKey.json`/`.env` ignored); no plaintext credentials found in named report docs.

## 6. Manual / ops steps remaining

1. **Production migration:** run `alembic upgrade head` in the production environment on promotion (after backup/maintenance window as per your release process).
2. **Firebase Admin key:** rotate the Firebase Admin service-account key per environment; store only in the environment’s secret location (never in git). The local key was invalid (`invalid_grant`) during testing.
3. **Per-institute branding:** set each institute’s `logo_url` (and related profile fields) as needed so printed/exported reports show the correct institute logo.
4. **Push:** push `feature/accounts-management` (both repos) once GitHub write access is available (PAT currently lacks write access / 403). Confirm no secrets are included (`git status` already clean of tracked secrets).

## 7. Safe cleanup for “REPORT-TEST” dummy records (guarded)

Run only against the intended local dev DB. Review the SELECT first, then delete inside a transaction. **Do not commit deletes without explicit confirmation.**

```sql
-- 1) REVIEW first (no changes)
SELECT id, voucher_no, party_name, narration, description, created_at
FROM vouchers
WHERE voucher_no ILIKE '%REPORT-TEST%' OR party_name ILIKE '%REPORT-TEST%' OR narration ILIKE '%REPORT-TEST%';

-- 2) ONLY if the rows above are the expected dummy records, run manually:
BEGIN;
-- DELETE FROM ledger_entries WHERE voucher_id IN (SELECT id FROM vouchers WHERE voucher_no ILIKE '%REPORT-TEST%' OR party_name ILIKE '%REPORT-TEST%' OR narration ILIKE '%REPORT-TEST%');
-- DELETE FROM voucher_lines  WHERE voucher_id IN (SELECT id FROM vouchers WHERE voucher_no ILIKE '%REPORT-TEST%' OR party_name ILIKE '%REPORT-TEST%' OR narration ILIKE '%REPORT-TEST%');
-- DELETE FROM vouchers       WHERE voucher_no ILIKE '%REPORT-TEST%' OR party_name ILIKE '%REPORT-TEST%' OR narration ILIKE '%REPORT-TEST%';
-- Verify counts, then: COMMIT;  (or ROLLBACK;)
```
