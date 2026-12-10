# Five-Gate Pre-Handover Onboarding — Design

**Status:** locked design, not yet implemented.
**Branches:** `fix/local-loop-backend`, `fix/local-loop-frontend` only.
**Forbidden:** `school-dev`, `school-main`, staging, SSH, cloud changes, direct push, PR creation.
**Related:** `D:\Dev\ONBOARDING_TODO.md` (atomic execution checklist), `D:\Dev\ONBOARDING_FAILURE_LOG.md` (every failure/fix before ticking a task).

---

## 1. Purpose and boundary

Collecting a logo, domain and admin password is prototype onboarding. An Indian campus operating platform must capture legal, regulatory, financial and migration facts **before** it can legally print a Transfer Certificate, file a board/university return, send an SMS, or survive an audit.

Hard boundary: **no custom domain activation, no subscription activation, and no admin credentials** are released until Gates 1–4 are validated, committed, and locked, and Gate 5 sign-off is attested. Gate 5 release is a separate, one-time, idempotent action.

Current-state evidence:
- `src/features/platform/pages/SetupWizard.tsx:34-35` — 7 steps only (`Mode, Identity, Subscription, Structure, Operators, Preview, Publish`).
- `app/modules/platform/router.py:689-699` — `/setup/operators` currently issues credentials before publish.
- `app/modules/platform/setup_service.py:387-403` — publish auto-activates on academic readiness alone.
- `app/services/system/document_series_service.py:127-135` — `next_value=1` hardcoded.
- `app/modules/institution_settings/router.py:20-31` — settings allowlist has no legal/DPDP keys.
- `app/models/tenant_audit.py:17-30` — `tenant_audit_events` is the tenant-scoped append-only ledger.
- `app/services/storage/artifact_service.py:43-55` — uploads require tenant context; a platform admin has none.
- `app/core/tenancy/artifact_policy.py:42-92` — no onboarding artifact kinds.

---

## 2. Locked decision register

### A. Handover idempotency (1–7)
1. Dedicated `tenant_handovers` table with `UNIQUE(institution_id)` plus its own append-only immutability trigger. Do **not** store handover state on `tenant_onboarding_records` (its `BEFORE UPDATE OR DELETE` trigger forbids mutation).
2. Same as 1; no audit-only alternative.
3. Re-invoking handover returns **200** with `{ already_handed_over: true, operator_email, delivered_at, payload_sha256_ref }`. Never re-emit plaintext password on replay.
4. `tenant_handovers` stores only `operator_user_id`, `firebase_uid`, `operator_email`, `onboarding_record_id`, `payload_sha256_ref`, `handed_over_by`, `delivered_at`. **No password hash in Postgres** — Firebase Auth is the sole credential store; the one-time password is generated in memory, shown once, discarded.
5. `reset_operator_password` requires a locked v1 snapshot and writes its own audit event referencing `payload_sha256`.
6. `/setup/operators` remains mounted but returns 403 before handover; handover internally calls `provision_operator`.
7. Publish leaves `institutions.status = validating`; handover transitions it to `configuring`.
8. Concurrency safety: acquire `SELECT ... FOR UPDATE` on the `institutions` row before checking `tenant_handovers` and before calling `provision_operator`. Concurrent handover calls must never orphan a Firebase user.

### B. Onboarding assets (8–14)
8. New `POST /api/v1/platform/setup/assets` with explicit `institution_id`, `authorize(platform_admin=True)`.
9. `ArtifactService.upload` gains an explicit `institution_id` override usable only by platform onboarding calls.
10. Strict MIME **and magic-byte** validation. Images: PNG/JPEG/WebP only, no SVG. Contracts: `application/pdf` only.
11. Uploads blocked after publish (v1 locked); later changes require v2 append and re-upload.
12. Upload response: `storage_key`, `sha256`, `mime`, `size_bytes`.
13. Single kind `onboarding_contract` with `doc_subtype ∈ {msa, order_form, dpa, consent_notice, affiliation_proof}`.
14. Local verification uses the in-process fake S3 client already used for Sprint 1; no real storage is touched.

### C. Lifecycle and tests (15–20)
15. Add explicit declared transition `handover`: `validating → configuring`.
16. Update `tests/lifecycle/test_tenant_lifecycle.py` for the new action; no DB status-constraint change (states are unchanged).
17. Hard gating applies to `mode="new"`; `subscription`/`update` modes require a prior locked v1 snapshot.
18. Keep `test_setup_publish_writes_authoritative_tables` in `subscription` mode; add new-mode gated tests separately.
19. Extend `tests/governance/test_switch_matrix.py:801` with `gates/validate`, `handover`, `setup/assets`.
20. No other non-pytest callers of `/setup/operators` exist in the codebase.

### D. Gate 1 statutory (21–29)
21. `coaching_center`: legal entity name, registration no. (Company / LLP / Shop & Establishment / Udyam), PAN mandatory; GSTIN mandatory unless `gst_exempt_below_threshold: true` attested; UDISE+/AISHE/AICTE = `not_applicable`.
22. Pending statutory IDs allowed with `expected_by` date + evidence reference; provisional handover permitted but `active` lifecycle blocked until resolved.
23. Provisional exception requires platform superadmin approval recorded in `tenant_audit_events`.
24. Later statutory changes append v2; previously issued receipts/TCs remain valid by reference to the old `payload_sha256`.
25. GSTIN conditional on taxable fee heads being enabled.
26. PAN mandatory for every archetype.
27. UDISE+ mandatory for K-12, subject to rule 22.
28. AISHE mandatory for every higher-education college (rule 22 exception applies). Regulator block: `{ regulatory_body: "aicte"|"ugc"|"pci"|"bci"|"nmc"|"state_council", regulatory_approval_id, affiliating_university_code, autonomous_status }`. Engineering/technical colleges require AICTE + affiliating university/autonomous status; general degree colleges require UGC/affiliating university (AICTE not applicable).
29. Signatory designations: Principal, Headmaster, Director, Registrar, Controller of Examinations, Chairman, Managing Trustee, Secretary, Founder, plus optional custom designation.

### E. DPDP (30–36)
30. Consent notice: platform template editable by tenant, versioned, with optional signed PDF.
31. `notices_by_lang` keyed by ISO 639-1, supporting English + all 22 Eighth Schedule languages. At onboarding require `en` plus the institution's primary state language (e.g. `te` for Telangana/AP) as the mandatory minimum.
32. Per-student consent ledger is out of scope now; onboarding stores notice configuration only.
33. Grievance officer: name, email, phone, postal address — all mandatory.
34. Separate optional Breach Escalation Contact, defaulting to the Grievance Officer; label: 6h CERT-In / 72h DPDP.
35. Retention buckets `[1, 3, 5, 6, 8, 10, "permanent"]` with floors: processing/access logs ≥1 year (fixed minimum), financial/tax/GST ≥6 years (default 8), contracts/MSA/DPA 8 years, student academic/TC registers permanent.
36. DPA acceptance requires checkbox + signatory name + timestamp + signed PDF reference. Grievance Officer `sla_days ≤ 90` (DPDP Rule 14(3)).

### F. Financial firms and counters (37–42)
37. Operator enters the **last number used on paper**; we store `next_value = last_used + 1`. Wizard shows a live preview of that computed value.
38. Seed the exact existing series constants: `application` and `admission` (`admission_service.py:54-55`), `fee_receipt` (`fee_service.py:50`), `certificate` (`exit_service.py:41`).
39. Operator-supplied prefix, padding fixed per series.
40. One tuition firm (tax-exempt) plus optional taxable firms.
41. Per-firm GSTIN mandatory when `taxable: true`; optional institution-level default GSTIN.
42. Fiscal year configurable, default `4` (April).

### G. Comms and secrets (43–48)
43. `platform_subdomain` mode skips domain verification; DLT still required when `sms_enabled=true`. `custom_domain` mode requires attested DNS/TLS.
44. `sms_enabled=false` makes DLT fields optional with explicit `sms_disabled_attested` flag.
45. SPF/DKIM operator-attested only. Also support `email_mode: "platform_default" | "custom_smtp"`.
46. Vault-ref allowlist: `env://`, `gcp-sm://`, `aws-sm://`, `vault://`.
47. Strict regex allowlist plus 422 raw-secret rejection for `rzp_live_`, `rzp_test_`, `sk_live_`, `sk_test_`, `pk_live_`, `EAAG`, `AIza`, `ghp_`, `xoxb-`, and JWT-shaped `eyJ...`.
48. `LocalEnvSecretResolver` reads local environment variables (the `local-env.ps1` pattern).

### H. Governance and lock (49–53)
49. Distinct Academic and Accounts owner emails by default; explicit `single_owner_attested: true` override for small schools/coaching centers.
50. Owners stored in the onboarding record only, not as platform users.
51. `payload_sha256` = SHA-256 of canonical sorted-key JSON of the full logical payload **including every asset `sha256`**, excluding only volatile `storage_key`, `created_at`, `verified_at`.
52. Gates 1–4 editable only via v2 append with reason and platform approval.
53. After handover, statutory IDs, DPA/retention, `fiscal_year_start_month`, and number prefixes are read-only for Tenant Admins (platform amendment via v2). Operational preferences (`working_days`, terminology label overrides) remain Tenant-Admin editable.

---

## 3. State machine

```
provisioning --begin_configuration--> configuring
configuring  --begin_validation----> validating
validating   --activate------------> active      (requires readiness)
validating   --reject--------------> configuring (reason required)
validating   --cancel--------------> archived    (reason required)
validating   --handover------------> configuring (NEW; reason required)
```

`handover` is added to `app/core/tenant_lifecycle.py::TRANSITIONS` only. `LIFECYCLE_STATES` is unchanged, so no CHECK-constraint migration is needed for the transition itself. Publish no longer auto-activates a new tenant; it leaves it in `validating`. Handover moves it to `configuring`, where the Tenant Admin performs academic setup. The existing readiness gate still controls the eventual `activate`.

---

## 4. Data model

### 4.1 `tenant_onboarding_records` (new, append-only)
| Column | Type | Notes |
|---|---|---|
| `id` | String(40) PK | uuid hex |
| `institution_id` | String(20) FK → institutions, not null, indexed | tenant |
| `version` | Integer not null | starts at 1 |
| `supersedes_id` | String(40) FK → self, nullable | prior version |
| `payload_json` | JSONB not null | full logical gate payload |
| `payload_sha256` | String(64) not null | see decision 51 |
| `attestation_json` | JSONB not null | verified_by/at, modes, evidence refs |
| `created_at` | TIMESTAMPTZ not null | |
| — | constraint | `UNIQUE(institution_id, version)` |
| — | trigger | `BEFORE UPDATE OR DELETE` → raise; append only |
| — | RLS | enabled + `FORCE`, tenant policy + platform-admin policy; guarded grants |

No naive timestamps. No `updated_at` (append-only rows never mutate). This table is the authoritative legal record; `tenant_setup_drafts.config_json` remains the staging workspace only.

### 4.2 `tenant_handovers` (new, append-only)
| Column | Type | Notes |
|---|---|---|
| `id` | String(40) PK | uuid hex |
| `institution_id` | String(20) FK, not null | `UNIQUE(institution_id)` |
| `operator_user_id` | String(128) | created user |
| `firebase_uid` | String(128) | sole credential store |
| `operator_email` | String(255) | |
| `onboarding_record_id` | String(40) FK | locked v1 row |
| `payload_sha256_ref` | String(64) | binds handover to snapshot |
| `handed_over_by` | String(128) | platform actor |
| `delivered_at` | TIMESTAMPTZ | |
| — | trigger | `BEFORE UPDATE OR DELETE` → raise |

No password hash or plaintext in Postgres (decision 4).

### 4.3 Operational projection (atomic with publish)
- `document_series`: seed rows for `application`, `admission`, `fee_receipt`, `certificate` with operator `prefix`, computed `next_value` (decision 37), padding, scope chain, fiscal key. Idempotent: never rewind a non-zero counter.
- `institution_settings`: project `tenant_archetype`, `working_days`, `fiscal_year_start_month`, `student_email_domain`, `admission_number_prefix`, `receipt_number_prefix`. Extend the registry/allowlist only for these runtime keys — legal/DPDP facts stay in `tenant_onboarding_records`.
- `tenant_audit_events`: `SETUP_PUBLISHED` with `payload_sha256`; `HANDOVER_COMPLETE` with the same reference; `ONBOARDING_AMENDED` for v2; `OPERATOR_PASSWORD_RESET` for reset.

### 4.4 Assets
New artifact kinds in `app/core/tenancy/artifact_policy.py`:

| Kind | MIME | Max | Rule |
|---|---|---|---|
| `onboarding_logo` | PNG/JPEG/WebP | 5MB | images only, no SVG |
| `onboarding_letterhead` | PNG/JPEG/WebP | 5MB | images only |
| `onboarding_signature` | PNG/JPEG/WebP | 2MB | images only |
| `onboarding_seal` | PNG/JPEG/WebP | 2MB | images only |
| `onboarding_contract` | `application/pdf` | 25MB | `doc_subtype` tag required |

`ArtifactService.upload` accepts explicit `institution_id` for platform calls only. The onboarding record stores only `storage_key` + `sha256` per asset; magic bytes are validated before storage.

---

## 5. Gate payload shape (`tenant_setup_drafts.config_json.gates`)

```
gates: {
  legal: {
    entity_type, legal_name, registration_no, registration_authority,
    pan, gst_exempt_below_threshold,
    govt_codes: {
      udise_plus, board_name, board_affiliation_no, school_code, state_recognition_no,   # k12
      aishe_code, regulatory_body, regulatory_approval_id,
      affiliating_university_code, autonomous_status, naac_grade                          # higher-ed
    },
    signatory: { name, designation, signature_asset },
    assets: { logo, letterhead, seal },
    pending_exceptions: [{ field, expected_by, evidence_ref, approved_by, approved_at }]
  },
  compliance: {
    msa_ref, order_form_ref, dpa_ref, dpa_accepted, dpa_signatory, dpa_accepted_at,
    grievance_officer: { name, email, phone, address, sla_days },
    breach_escalation: { name, email, phone },
    notices_by_lang: { en: {...}, te: {...}, ... },
    retention: { processing_logs: 1, financial_tax: 8, contracts: 8, academic_tc: "permanent" }
  },
  financial: {
    firms: [{ code, name, taxable, gstin, bank_ref, gateway_ref }],
    default_gstin,
    counters: [{ series_key, last_used, prefix, next_value_preview }],
    policies: { fiscal_year_start_month, late_fee_rule, concession_ceiling, refund_policy }
  },
  comms: {
    domain: { mode: "custom_domain"|"platform_subdomain", host, dns_attested, tls_attested, evidence_ref },
    email_mode: "platform_default"|"custom_smtp", smtp_ref, spf_dkim_attested,
    sms: { enabled, dlt_entity_id, dlt_sender_header, dlt_template_ids,
           dlt_pe_tm_chain_id, dlt_pe_tm_chain_approved, sms_disabled_attested },
    waba: { enabled, ref }
  },
  governance: {
    academic_owner: { name, email },
    accounts_owner: { name, email },
    single_owner_attested,
    attested_at, attested_by
  }
}
```

`attestation_json` records per-gate `{ status, verification_mode: "operator_attested", verified_by, verified_at, evidence_ref }`. The schema is verifier-agnostic so an automated DNS/TLS/DLT verifier can plug in later without migration.

---

## 6. Validation service

New `app/services/onboarding/gate_validator.py`, archetype-aware, returns structured `{ gate, code, message, field }[]`.

Key rules:
- `new` mode requires all gates; `update`/`subscription` require a prior locked v1 `payload_sha256`.
- PAN always; GSTIN conditional (decisions 21, 25, 41).
- UDISE+ for K-12; AISHE + regulator block for higher-ed; `not_applicable` for coaching.
- Pending statutory exceptions need `expected_by`, `evidence_ref`, platform approval, and block eventual `activate`.
- `notices_by_lang` must include `en` + primary state language (decision 31); `sla_days ≤ 90`.
- Retention buckets and floors from decision 35.
- Counters use exact series keys (decision 38); `next_value = last_used + 1`.
- Domain/SMS applicability per decisions 43–44.
- Secret refs match allowlist regex; raw-key patterns produce 422 (decisions 46–47).
- Owners distinct unless `single_owner_attested` (decision 49).
- Hash computed per decision 51. `msa_ref`, `order_form_ref` and `dpa_ref` are asset records whose `sha256` values are part of the canonical hashed payload — changing a signed document changes `payload_sha256`.
- `pending_exceptions` permit provisional handover, but `tenant_readiness.evaluate` must continue to report the tenant not ready while an exception is unresolved; `activate` stays blocked until resolution is committed via a v2 snapshot.

---

## 7. API contracts

| Endpoint | Purpose | Gate |
|---|---|---|
| `POST /api/v1/platform/setup/gates/validate` | validate draft gate payload; return missing/invalid | platform_admin |
| `POST /api/v1/platform/setup/assets` | upload onboarding asset with explicit `institution_id` | platform_admin |
| `POST /api/v1/platform/setup/publish` | validate Gates 1–4, write v1 snapshot + audit, project settings/counters, lock config; status `validating`; **no credentials/subscription** | platform_admin |
| `POST /api/v1/platform/setup/handover` | one-time; verify locked v1 + Gate 4 attestation; activate subscription, issue admin credentials, write `tenant_handovers` + audit, transition `validating → configuring` | platform_admin |
| `POST /api/v1/platform/setup/operators` | 403 before handover; after handover only for reset/revoke flows | platform_admin |
| `POST /api/v1/platform/setup/operators/reset-password` | requires locked v1, writes audited reset event | platform_admin |
| `GET /api/v1/platform/setup/handover/{institution_id}` | handover state / replay response | platform_admin |

Publish failure: HTTP 409 `GATES_NOT_CLEARED` with structured missing list.
Handover before lock: HTTP 403 `HANDOVER_GATE_BLOCKED`.
Handover replay: HTTP 200 with `already_handed_over: true` and no password.

---

## 8. Frontend wizard

Steps become:
`Mode → Identity → Legal & Statutory → Branding/Assets → DPDP & Consent → Financial & Counters → Comms/DLT → Subscription → Structure → Governance Sign-off → Operator details (staged only) → Preview → Publish & Handover`.

- Gate checklist blocks navigation until `gates/validate` passes.
- Conditional K-12 / college / coaching fields.
- Live counter preview `last_used + 1`.
- Asset upload component uses `POST /setup/assets` with multipart FormData through `apiClient`.
- Secret fields accept only vault refs and show inline rejection.
- Operators step captures details but does not create the account; credentials panel only appears after handover.
- Publish and Handover are separate buttons; handover button disabled until publish succeeds.

---

## 9. Tests

- **Architecture/migration:** one Alembic head, `TIMESTAMPTZ` on every timestamp, `FORCE RLS`, guarded grants, append-only trigger rejects UPDATE/DELETE, `UNIQUE(institution_id, version)`.
- **Validator:** archetype matrix, pending exceptions, retention buckets, language minimum, counter math, secret raw-key 422, owner distinctness, sha256 binding.
- **Service:** publish blocked with open gates; v1 append + projection; idempotent republish; handover one-time; replay returns no password; reset audited.
- **Existing suites:** `tests/governance/test_switch_matrix.py`, `tests/lifecycle/test_tenant_lifecycle.py`, full pytest exit 0.
- **Frontend:** `npx tsc -b`, `npm run lint` (0 errors).
- **Browser:** fresh local tenant end-to-end: fill gates → publish → verify no credentials/domain/subscription → handover → admin login → verify counters/audit rows → verify locked settings.

---

## 10. Cross-cutting engineering standards (every task P1–P7)

- **Pure, deterministic domain logic:** `gate_validator.py` is side-effect-free — no DB, no network, no clock reads unless injected — and uses typed Pydantic models, never `dict[str, Any]` dumping grounds.
- **Thin routers, cohesive services:** routers do auth, request parsing and HTTP status mapping only. Services own business rules, typed domain exceptions and atomic transaction boundaries. Never swallow exceptions with `except Exception: pass`.
- **Defense in depth, fail closed:** immutability and tenant isolation live in Postgres (triggers + `FORCE RLS`), not only Python. MIME and magic bytes are validated server-side. Raw secrets are rejected by Pydantic 422 before any DB write or log line. No plaintext password, token or secret is ever logged.
- **Adversarial verification:** every task tests the happy path *and* failure/edge cases — 403, 409, 422, replay, RLS isolation, trigger rejection. Every frontend task also runs `npx tsc -b`.

## 11. Out of scope

Per-student parental consent ledger; automated DNS/TLS/DLT verification adapters (schema seam only); real cloud secret managers (interface + local resolver only); legacy data import; TC rendering; production/staging deployment; migrations outside the local worktrees.

---

## 12. File inventory (target)

Backend: `app/core/tenant_lifecycle.py`, `app/models/tenant_onboarding_record.py`, `app/models/tenant_handover.py`, `app/services/onboarding/gate_validator.py`, `app/services/onboarding/onboarding_service.py`, `app/services/onboarding/secret_resolver.py`, `app/services/system/document_series_service.py`, `app/services/storage/artifact_service.py`, `app/core/tenancy/artifact_policy.py`, `app/modules/platform/router.py`, `app/modules/platform/setup_service.py`, `app/core/settings.py`, `app/modules/institution_settings/router.py`, Alembic revision, `backend/schema/bootstrap.sql`.

Frontend: `src/features/platform/pages/SetupWizard.tsx`, `src/features/platform/api/useSetup.ts`, new `src/features/platform/components/GatePanel.tsx`, `SecretRefField.tsx`, `StartCounterFields.tsx`, `AssetUploadField.tsx`.

Docs/log: this file, `D:\Dev\ONBOARDING_TODO.md`, `D:\Dev\ONBOARDING_FAILURE_LOG.md`.
