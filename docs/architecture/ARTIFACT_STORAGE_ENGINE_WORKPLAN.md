# Artifact Storage Engine — Work Plan & Context

**Status:** living document — to be committed on `feature/adminpanel-r2-storage` (Server worktree).
**Rule:** no code is written before this file exists. Each phase has an acceptance gate; do not start a phase until the previous gate is green.

## 0. How to use this document

Read §1–§4 before touching code. §12 is the file map. §14 is the phase checklist. Update §15 when a risk is closed.

## 1. Goal / non-goals

**Goal:** one provider-agnostic artifact engine, one artifact ID per file, one contract for all nine repos. Bytes and metadata sit behind one service; every app asks the backend for a short-lived URL.

**Non-goals:** no new R2 features, no bucket-per-tenant in v1, no destructive admin actions, no rewrite of existing apply flows before the engine is green.

## 2. Locked decisions

| # | Decision |
|---|---|
| 1 | R2 first behind `ObjectStore`; self-hosted adapter second (per `STUDENT_SPINE.md:425-434`) |
| 2 | Shared bucket, service-enforced `{institution_id}/` prefix; per-tenant adapter hook kept for enterprise |
| 3 | Central polymorphic `artifacts` ledger, not per-domain file columns |
| 4 | Two-step upload: upload → `artifact_id` → domain apply posts IDs |
| 5 | Reserve-before-upload quota; release on failure |
| 6 | Exports become TTL-bound artifacts with ACL |
| 7 | Engineering baseline (CI/deploy/env contradictions) fixed in Phase 0 |

Defaults stand unless corrected.

## 3. Architecture

```
APPS (9 repos, zero credentials)
   │  POST /v1/artifacts · GET /v1/artifacts/{id}/url · DELETE
   ▼
SERVER — ArtifactService        ← the only public entry point
   │  authorize → validate → ClamAV → sha256 → reserve quota
   │  → build key → ObjectStore.put → ledger + audit → commit
   ▼
ObjectStore (Protocol)  ──► R2Store (first)  ──► LocalStore (planned)
   ▼
R2 / local disk — bytes only, no authorization logic
```

## 4. Multi-tenancy model (observed, not invented)

**Enforcement chain** — `authorization.py:327-453`: platform claim → `platform_admins` + MFA → `set_platform_context()`; otherwise user row by `firebase_uid`, `AUTHORITY_REVOKED`, provisional `TenantContext`, `resolve_tenant_context()` with `TENANT_MISMATCH`/`TENANT_SUSPENDED`, final context with module snapshot.

**App layer** — `repository.py:37-86`: `scope_select` injects tenant filter (pass-through for legacy tables without `institution_id` at `:51-53`); `stamp_instance` stamps writes and rejects mismatches; `belongs_to_current_tenant` is the explicit cross-tenant guard. `guard_fetch_or_none` bypasses on platform contexts (`:145-146`) — do not use it in the artifact resolver.

**DB layer** — `tenant_session.py:84-124`: `after_begin` hook sets `app.current_institution_id` with `set_config(..., true)` on every transaction; no context → unset → zero rows. Platform sets `app.current_platform = 'true'`.

**RLS policy** — `0066_rls_tenant_policies.py:63-69`:

```sql
CREATE POLICY tenant_isolation ON <table> FOR ALL
USING (current_setting('app.current_platform', true) = 'true'
    OR institution_id = current_setting('app.current_institution_id', true));
```

New table must enter `TENANT_TABLES` in that migration pattern, `bootstrap.sql`, and `test_schema_completion.py`.

**Route classes** — `manifest.py:41-79`: `/v1/artifacts` → TENANT (default); `/v1/platform/artifacts/usage` → PLATFORM + `@platform_level` + `PLATFORM_READ` audit from `main.py:500-526`.

**Isolation surfaces:** DB rows = strong; object bytes = prefix convention only; metadata in ledger = strong; versions/delete markers/lifecycle = none today; audit = partial.

**The one rule:** no code path constructs a key or mints a URL except through a tenant-scoped artifact lookup. A prefix is not a boundary; a presigned URL is a bearer capability.

## 5. Data model

```sql
artifacts (
  id uuid PK, institution_id uuid NOT NULL REFERENCES institutions(id),
  owner_id uuid NOT NULL, entity_type text NOT NULL, entity_id uuid NULL,
  kind text NOT NULL, scope text NOT NULL, storage_path text NOT NULL UNIQUE,
  sha256 text NOT NULL, mime text NOT NULL, size_bytes bigint NOT NULL,
  security_status text NOT NULL, is_active bool NOT NULL DEFAULT true,
  expires_at timestamptz NULL, created_at timestamptz NOT NULL
);
-- indexes: (institution_id, entity_type, entity_id), (institution_id, kind), (sha256)

artifact_usage (
  institution_id uuid, user_id uuid, kind text,
  bytes bigint NOT NULL, count int NOT NULL,
  PRIMARY KEY (institution_id, user_id, kind)
);
```

`entity_type` allowlist: `leave_request`, `resource`, `admission`, `exit_document`, `fee_refund`, `authority_document`, `media_push`, `promo`, `report_export`, `board_notice`, `diagnostic_bundle`.

## 6. Kind policy table (data, not code branches)

| kind | module | max bytes | mime allowlist | max per entity | TTL |
|---|---|---|---|---|---|
| `leave_request` | leaves | 10 MB | pdf/jpg/png | 5 | 1 y |
| `resource` | resources | 50 MB | existing list | — | — |
| `media_push` | media_push | 50 MB | existing list | 1 | 7 d |
| `promo` | media_push | 10 MB | image | 1 | — |
| `report_export` | admin_console | 25 MB | pdf/xlsx/csv | — | 30 d |

Enforced server-side; browser checks are UX only.

## 7. API contracts

```
POST   /v1/artifacts                 multipart: file, kind, entity_type, entity_id?
                                     → 201 { artifact_id, sha256, security_status, size_bytes }
GET    /v1/artifacts/{id}/url        → { url, expires_in }
GET    /v1/artifacts?entity_type=&entity_id=
                                     → { items: Artifact[] }
DELETE /v1/artifacts/{id}            → { status: "ok" }   (soft delete, audited)
GET    /v1/platform/artifacts/usage?institution_id=
                                     → { items: [{ institution_id, bytes, objects, by_kind }] }
```

Errors use `detail = {"error_code": ..., "message": ...}`. Codes: `STORAGE_QUOTA_EXCEEDED`, `FILE_TOO_LARGE`, `UNSUPPORTED_TYPE`, `QUARANTINED`, `ARTIFACT_NOT_FOUND`, `URL_EXPIRED`.

## 8. Key format

```
{institution_id}/artifacts/{entity_type}/{entity_id|unbound}/{uuid}.{ext}
```

Only server-generated UUIDs in keys. No caller-supplied key, no filename, no `..`.

## 9. Flows

**Upload:** app → API → authorize → module check → scan → hash → reserve quota → put → ledger + tenant audit → commit → `artifact_id`.

**Leave proof:** student uploads → unbound artifact → `POST /student/leaves {artifact_ids:[...]}` → engine binds `entity_id` in same transaction → unbound sweep after 24 h.

**HOD read:** `GET /v2/admin/leaves` includes artifact descriptors → `GET /v1/artifacts/{id}/url` → engine authorizes `hod + leave_request` → 300 s URL, issuance audited with tenant/actor/key.

**Orphan sweep:** `system_context("artifact-sweep")` + `@platform_level` + DB advisory lock (4 uvicorn workers share in-process schedulers).

**Platform ops:** `/v1/platform/artifacts/usage` cross-tenant aggregate; platform read audit automatic.

## 10. Users & roles

| Role | Can |
|---|---|
| student | upload own leave proofs; read own artifacts; download course materials |
| faculty | upload resources/proofs; read own + section-scoped; generate own exports |
| HOD / principal | read scoped review artifacts for their departments |
| admin (institution) | upload resources, promo, media; manage artifacts in own tenant |
| super_admin (platform) | cross-tenant usage, lifecycle, orphan purge — audited |
| device (board/bus) | read only its entitled artifact URLs; no upload in v1 |
| public | promo images only, fixed path pattern, immutable cache |

Backend re-authorizes every action. Frontend gates are display only (`useMeContext.ts:1-5` fail-open by design).

## 11. Quota algorithm

```
reserve(institution, user, kind, bytes)   -- atomic upsert + check under advisory lock
try:   store.put(...) ; ledger.insert() ; audit.append() ; commit()
except: release(reservation) ; quarantine ; structured error
reconcile nightly: sum(artifacts where is_active) → artifact_usage
```

Fix `quotas.py:78-80` (`student_records` counts 0) and validate `quotas_json` in the same change. Move rate limiting to shared Redis (current `limiter.py` is process-local with 4 workers).

## 12. Repo-by-repo file map

**Server (worktree):**
- new `backend/app/services/storage/object_store.py`
- new `backend/app/services/storage/adapters/{__init__.py,r2.py,local.py}`
- new `backend/app/services/storage/artifact_service.py`
- new `backend/app/models/artifact.py` (+ `models/__init__.py` registration)
- new `backend/app/modules/artifacts/{__init__.py,schemas.py,router.py}`
- new `backend/app/core/tenancy/artifact_policy.py`
- new `backend/alembic/versions/0092_artifacts.py`
- edit `backend/schema/bootstrap.sql`, `backend/main.py`, `backend/app/core/config.py`, `backend/app/core/tenancy/quotas.py`
- replace the arbitrary-key presign route in `platform/router.py` with the usage endpoint
- tests: `tests/test_artifact_service.py`, `tests/test_artifact_tenancy.py`, extend `test_storage_tenant_isolation.py`

**AdminPanel (worktree):** `src/shared/types/artifact.ts`, `src/shared/hooks/useArtifacts.ts`, `src/shared/components/AttachmentField.tsx`, `AttachmentList.tsx`; wrappers in `useResources.ts`, `useFaculty.ts`, `useMediaPush.ts`; `R2StorageScreen.tsx` becomes a usage/ops view.

**Faculty/Student/Parent apps:** shared `artifact_client.dart` + `AttachmentField`; replace local-path profile photos and fake support attachments.

**SmartBoard:** `document_service.dart` cache by `artifact_id`, re-sign on `URL_EXPIRED`; same for `media_overlay.dart`.

**BusUnit / Web:** no engine change; document the seam.

## 13. Test plan

- unit: policy validation, key builder, quota reserve/release, dedup-scope, fail-closed context
- tenancy: cross-tenant read → 404, stamp mismatch → error, platform bypass audited, presign key bound to row
- contract: OpenAPI schema gate for generated clients
- regression: existing `test_promo_poster.py`, `test_storage_tenant_isolation.py`, `test_schema_completion.py`
- gates: Server `python -m pytest tests -m "not integration and not performance"`, `ruff check .`, env audit; AdminPanel `npx tsc -b`, `npm run lint`, `npm run build`

## 14. Phase TODO with gates

- **Phase 0 — foundation** *(gate: CI contract agreed, deploy chain chosen, env audit fixed, direct `r2_client` callers frozen)*
- **Phase 1 — engine** *(gate: adapter + ledger + quota + tests green, zero behaviour change)*
- **Phase 2 — migrate existing flows** resources → media → promo → board artifacts *(gate: old endpoints removed, tests green)*
- **Phase 3 — attachments in apply flows** leave → admission → TC → refund *(gate: two-step flow verified end to end)*
- **Phase 4 — exports as artifacts + lifecycle + alerts** *(gate: R2/storage metrics in Prometheus)*
- **Phase 5 — self-hosted adapter + generated clients + SDKs** *(gate: adapter swap test passes)*

## 15. Risks

- R2 has no versioning/lifecycle today — define before retention work.
- Presigned URLs are bearer tokens — no logging of tokens; cert pins must cover the storage host.
- Module gates are registration-time; new artifact routes must be added to the gate list in `main.py`.
- 4 workers × in-process schedulers — advisory lock mandatory for sweeps.
- Worktree state: 10 worktrees, competing deploy chains, 53 dirty Web files — Phase 0 resolves before feature work lands.
