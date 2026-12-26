# Decoupled Multi-Tier Cloud Storage Pipeline

## Architecture

```
[Faculty App] ─── POST /api/v1/resources/upload (multipart) ───▶ FastAPI
                                                                    │
                                                          ┌─────────▼─────────┐
                                                          │  ClamAV Scan      │
                                                          │  (in-memory)      │
                                                          └─────────┬─────────┘
                                                                    │ clean?
                                                          ┌─────────▼─────────┐
                                                          │  SHA-256 Dedup    │
                                                          │  (institution)    │
                                                          └─────────┬─────────┘
                                                                    │ new file?
                                                          ┌─────────▼─────────┐
                                                          │  R2 put_object    │
                                                          │  (Cloudflare R2)  │
                                                          └─────────┬─────────┘
                                                                    │
                                                          ┌─────────▼─────────┐
                                                          │  PostgreSQL       │
                                                          │  resources table  │
                                                          └─────────┬─────────┘
                                                                    │
                                                          ┌─────────▼─────────┐
                                                          │  Redis Cache      │
                                                          │  invalidated      │
                                                          └───────────────────┘

[SmartBoard] ◄── WS event "resource_ready" (pre-signed URL) ── FastAPI
                  │
                  ▼
         R2 GET via pre-signed URL (60-min TTL)
         Rendered in ephemeral browser memory
         Wiped on session end
```

## Three Storage Tiers

| Tier | Technology | What It Holds | Who Accesses |
|------|-----------|---------------|-------------|
| **Raw Asset** | Cloudflare R2 | Binary file bytes (PDF, PPT, DOC) | Backend (write), SmartBoard (read via presigned URL) |
| **Metadata Ledger** | PostgreSQL (`resources` table) | File name, owner, SHA-256, scope, permissions | Backend queries |
| **Active Cache** | Redis (`resources:today:YYYY-MM-DD`) | Today's resource pointers (lightweight) | Backend (read), hydration cron (write) |

---

## R2 Bucket Layout

```
intelliattend-assets/
└── {institution_id}/
    ├── promo/{uuid}.{ext}
    ├── media/{uuid}.{ext}
    └── resources/{subject_code}/
        ├── faculty_private/{faculty_id}/{uuid}.{ext}
        └── college_shared/{uuid}.{ext}
```

- Keys are built by `app/services/storage/r2_client.py::_build_storage_path`.
  This section is authoritative only while it matches that function.
- Files are renamed to UUID on upload — the original file name is kept in the DB ledger
- No original file paths or user-controlled names appear in the bucket
- `faculty_private` = "My Resources"; `college_shared` = "College Resources";
  `promo` = institution poster; `media` = tenant-scoped SmartBoard media.
- An unknown scope no longer falls into `faculty_private` with a `None` segment.

---

## API Endpoints

All endpoints require Firebase ID token in `Authorization: Bearer <token>` header.

### Upload a Resource

```
POST /api/v1/resources/upload
Content-Type: multipart/form-data

Fields:
  file:               (binary)   Required. The PDF/PPT/DOC file
  scope:              (string)   Optional. "faculty_private" (default) or "college_shared"
  allowed_sections:   (string)   Optional. Comma-separated section IDs (e.g. "CS_SEC_A,CS_SEC_B")
                                 If omitted, college_shared resources are visible to all sections.
                                 faculty_private resources are visible only to the uploading faculty.

Response 201:
{
  "success": true,
  "resource_id": "uuid-string",
  "dedup": false
}

Response 400:
{
  "success": false,
  "error": "MALWARE_DETECTED:Some.Virus.Name"
}
```

Processing pipeline:
1. File bytes read into RAM (never touches disk)
2. ClamAV in-memory scan (skipped if `CLAMAV_ENABLED=false`)
3. SHA-256 hash computed
4. Dedup check — if same hash exists at same institution, a new metadata pointer is created (no duplicate R2 upload)
5. Upload to R2 bucket under UUID filename
6. `resources` row inserted into PostgreSQL
7. Redis resource cache invalidated
8. Returns `resource_id`

### List My Resources (Faculty Private)

```
GET /api/v1/resources/my-resources

Response 200:
[
  {
    "id": "uuid",
    "institution_id": "...",
    "faculty_id": "...",
    "file_name": "Lecture3.pdf",
    "file_size": 2048576,
    "mime_type": "application/pdf",
    "sha256_hash": "abc123...",
    "scope": "faculty_private",
    "allowed_sections": [],
    "security_status": "VERIFIED_SAFE",
    "is_active": true,
    "created_at": "2026-06-27T22:30:00"
  }
]
```

Returns only resources where `faculty_id == ctx.uid` and `scope == "faculty_private"`.

### List College Resources (Shared)

```
GET /api/v1/resources/college-resources

Response 200:
[
  {
    "id": "uuid",
    ...
    "scope": "college_shared",
    ...
  }
]
```

Returns all active `college_shared` resources for the faculty's institution.

### Generate Pre-Signed URL

```
GET /api/v1/resources/{resource_id}/presigned-url

Response 200:
{
  "success": true,
  "url": "https://intelliattend-assets...?X-Amz-Signature=...",
  "resource_id": "uuid",
  "file_name": "Lecture3.pdf",
  "mime_type": "application/pdf",
  "expires_in": 3600
}

Response 403:
{
  "success": false,
  "error": "ACCESS_DENIED"
}

Response 404:
{
  "success": false,
  "error": "RESOURCE_NOT_FOUND"
}
```

- Pre-signed URL expires in **60 minutes** (3600 seconds)
- URL is generated on-demand — never stored
- `faculty_private` resources can only be accessed by the owning faculty
- `college_shared` resources can be accessed by any faculty in the institution

### Delete (Soft-Delete) a Resource

```
DELETE /api/v1/resources/{resource_id}

Response 200:
{
  "success": true
}
```

- Sets `is_active = false` in the metadata ledger
- **Does not** delete from R2 (other faculty may reference the same file via dedup)
- Only the owning faculty can soft-delete their resource

---

## SmartBoard WebSocket Delivery

When a resource needs to be shown on a SmartBoard, send this WS event:

```python
from app.services.system.broadcast_helper import build_resource_ready_payload

payload = build_resource_ready_payload(
    resource_id="uuid",
    file_name="Lecture3.pdf",
    mime_type="application/pdf",
    presigned_url="https://...",       # 60-min R2 pre-signed URL
    scope="faculty_private",
    session_id="session-uuid",          # optional
)

# Broadcast to board room
await manager.broadcast_to_room("board:{board_id}", payload)
```

WS event payload:
```json
{
  "type": "resource_ready",
  "event": "resource_ready",
  "resource_id": "uuid",
  "file_name": "Lecture3.pdf",
  "mime_type": "application/pdf",
  "url": "https://intelliattend-assets...?X-Amz-Signature=...",
  "scope": "faculty_private",
  "session_id": "session-uuid",
  "timestamp": "2026-06-27T22:30:00+00:00"
}
```

---

## 8:30 AM Resource Hydration

A background task runs daily at 8:30 AM IST to load active resources into Redis cache.

- **Cache key**: `resources:today:YYYY-MM-DD`
- **TTL**: 43200 seconds (12 hours)
- **Hydrates**: All active resources (up to 200, ordered by most recent first)
- **Used by**: Faculty listing their resources (first check Redis, fall back to DB)

**Cache service functions** (`app/services/storage/resource_cache_service.py`):

| Function | Description |
|----------|-------------|
| `get_cached_resources(date)` | Returns cached resource list or `None` |
| `set_cached_resources(date, list)` | Writes resource list to Redis with 12h TTL |
| `invalidate_resource_cache(date)` | Deletes cache key (called after upload/delete) |

---

## Database Schema: `resources` Table

```sql
CREATE TABLE resources (
    id              VARCHAR(36) PRIMARY KEY,
    institution_id  VARCHAR(20) NOT NULL REFERENCES institutions(id),
    faculty_id      VARCHAR(128) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    file_name       VARCHAR(512) NOT NULL,
    storage_path    VARCHAR(1024) NOT NULL UNIQUE,
    file_size       BIGINT NOT NULL DEFAULT 0,
    mime_type       VARCHAR(128) NOT NULL,
    sha256_hash     VARCHAR(64) NOT NULL,
    scope           VARCHAR(20) NOT NULL DEFAULT 'faculty_private',
    allowed_sections TEXT,                -- comma-separated section IDs or NULL
    security_status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    is_active       BOOLEAN NOT NULL DEFAULT true,
    created_at      TIMESTAMP NOT NULL,
    updated_at      TIMESTAMP NOT NULL
);

CREATE INDEX ix_resources_faculty_id ON resources(faculty_id);
CREATE INDEX ix_resources_institution_id ON resources(institution_id);
CREATE INDEX ix_resources_sha256_hash ON resources(sha256_hash);
CREATE INDEX ix_resources_hash_institution ON resources(sha256_hash, institution_id);
CREATE INDEX ix_resources_scope ON resources(scope, institution_id);
```

### Column Details

| Column | Type | Description |
|--------|------|-------------|
| `id` | UUID v4 string | Unique resource identifier |
| `institution_id` | FK → institutions | Scopes resources to one school |
| `faculty_id` | FK → users | Uploader / owner |
| `file_name` | Original file name | Displayed in "My Resources" UI |
| `storage_path` | R2 key path | `{inst}/resources/{subject}/faculty_private/{fac}/{uuid}.pdf` |
| `file_size` | Bytes | Original file size |
| `mime_type` | e.g. `application/pdf` | Used for Content-Type on download |
| `sha256_hash` | 64-char hex | Dedup key (unique per institution) |
| `scope` | `faculty_private` or `college_shared` | Access boundary |
| `allowed_sections` | Comma-separated section IDs | Optional section-level restriction |
| `security_status` | `PENDING` / `VERIFIED_SAFE` / `QUARANTINED` | ClamAV result |
| `is_active` | boolean | Soft-delete flag |
| `created_at` | Timestamp | Upload time |
| `updated_at` | Timestamp | Last modification |

---

## SHA-256 Deduplication Engine

When a file is uploaded:

1. SHA-256 hash is computed from the raw bytes **before** ClamAV scan
2. Query: `SELECT * FROM resources WHERE institution_id = ? AND sha256_hash = ? AND is_active = true LIMIT 1`
3. If match found:
   - **No R2 upload** — saves Class A operation
   - New metadata pointer created with same `storage_path`
   - Returns `dedup: true` in response
4. If no match:
   - Normal upload flow: R2 → ledger → cache invalidation

Dedup is **institution-scoped** — the same file uploaded to two different schools creates two R2 objects.

---

## File Type Support

| Extension | MIME Type |
|-----------|-----------|
| `.pdf` | `application/pdf` |
| `.ppt` | `application/vnd.ms-powerpoint` |
| `.pptx` | `application/vnd.openxmlformats-officedocument.presentationml.presentation` |
| `.doc` | `application/msword` |
| `.docx` | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` |
| `.txt` | `text/plain` |
| `.csv` | `text/csv` |
| `.xls` | `application/vnd.ms-excel` |
| `.xlsx` | `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` |

Other types default to `application/octet-stream`.

---

## Environment Variables

Add to `.env`:

```bash
# ── Object storage ──────────────────────────────────────────
STORAGE_ADAPTER=r2
R2_ACCOUNT_ID=<REDACTED - stored in environment secret>
R2_ACCESS_KEY_ID=<REDACTED - stored in environment secret>
R2_SECRET_ACCESS_KEY=<REDACTED - stored in environment secret>
R2_BUCKET_NAME=<explicit per environment: intelliattend-staging-assets | intelliattend-assets>

# ── ClamAV (in-memory malware scan) ────────────────────────
CLAMAV_ENABLED=false                # Set true when ClamAV container is running
CLAMAV_HOST=127.0.0.1
CLAMAV_PORT=3310
CLAMAV_TIMEOUT_SECONDS=30
```

There is no default R2 bucket and no local-storage fallback in staging or
production: `Settings` refuses to start if R2 credentials, bucket, or adapter
are incomplete. Local development must opt into `STORAGE_ADAPTER=local`
explicitly.

---

## New Files Reference

All new files created for this pipeline:

| File | Lines | Purpose |
|------|-------|---------|
| `backend/app/models/resource.py` | ~50 | SQLAlchemy model |
| `backend/app/services/storage/__init__.py` | 0 | Package marker |
| `backend/app/services/storage/r2_client.py` | ~130 | R2 client: upload, presigned URL, SHA-256, delete |
| `backend/app/services/storage/clamav_client.py` | ~75 | In-memory ClamAV scan via socket |
| `backend/app/services/storage/resource_cache_service.py` | ~80 | Redis cache for today's resources |
| `backend/app/services/resource_service.py` | ~200 | Upload orchestration + CRUD |
| `backend/app/services/cron/__init__.py` | 0 | Package marker |
| `backend/app/modules/resources/__init__.py` | 0 | Package marker |
| `backend/app/modules/resources/schemas.py` | ~55 | Pydantic request/response models |
| `backend/app/modules/resources/service.py` | ~50 | Module wrapper |
| `backend/app/modules/resources/router.py` | ~110 | 5 API endpoints |
| `alembic/versions/2c9003bc4d21_add_resources_table.py` | ~55 | Database migration |

### Modified Files

| File | Change |
|------|--------|
| `backend/app/models/__init__.py` | Added `Resource` import + `__all__` entry |
| `backend/app/core/config.py` | Added `R2_*` and `CLAMAV_*` settings |
| `backend/.env.example` | Added env var stubs |
| `backend/.env` | Local env stubs only — never commit real R2 credentials |
| `backend/main.py` | Imported resource router |
| `backend/app/services/system/broadcast_helper.py` | Added `build_resource_ready_payload()` |

---

## R2 Infrastructure (Cloudflare)

| Resource | Staging | Production |
|----------|---------|------------|
| Bucket name | `intelliattend-staging-assets` | `intelliattend-assets` |
| R2 API token | staging-only, scoped to staging bucket | production-only, scoped to production bucket |
| Location | APAC (auto) | APAC (auto) |
| Storage class | Standard | Standard |
| CORS | Allowed origin `https://school-dev.intelliattend-admin.pages.dev`, methods `GET`/`HEAD`, max-age 3600s | Allowed origins `*`, methods `GET`/`HEAD`, max-age 3600s |
| Pre-signed URL TTL | 60 minutes (3600 seconds) | 60 minutes (3600 seconds) |
| Upload limit | Resources: ClamAV + dedup, no multipart (`put_object`); promo: 10 MB; board media: 50 MB | same |

Staging and production must never share a bucket or token. The staging deploy
workflow injects `STORAGE_ADAPTER=r2` plus the `STAGING_R2_*` secrets, then
runs `backend/scripts/verify_r2_storage.py --expect-environment staging` inside
the live API container (put → head → get → presigned GET → delete →
head-absent). Any failure fails the deploy. Setup details are in
[`R2_STAGING_SETUP.md`](R2_STAGING_SETUP.md).

### Operator surface

Platform super-admins can inspect R2 through the existing platform console API:

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/platform/storage/r2/status` | Configured/healthy status, bucket, sanitised error code |
| `GET /api/v1/platform/storage/r2/objects` | Prefix-filtered, paginated object inventory |
| `GET /api/v1/platform/storage/r2/presigned` | Short-lived (60–3600s) read URL for one key |

All three require `authorize()` plus `require_super_admin()`. No credentials or
endpoint/account IDs are returned to the browser. The AdminPanel page is at
`/dashboard/infrastructure/platform/storage`.

### Wrangler CLI (bucket management)

Bucket names follow `intelliattend-<environment>-<purpose>`. Staging uses
`intelliattend-staging-assets`; production keeps `intelliattend-assets` until
the explicit production cutover. See
[`R2_STAGING_SETUP.md`](R2_STAGING_SETUP.md).

```bash
wrangler whoami
wrangler r2 bucket list
wrangler r2 bucket create intelliattend-staging-assets --location apac
wrangler r2 bucket cors set intelliattend-staging-assets \
  --file docs/infrastructure/r2/staging-cors.json --force
wrangler r2 object get intelliattend-staging-assets --path some/key.pdf
```

---

## Security Model

### Access Control

| Resource Scope | Who Can View | Who Can Upload | Who Can Delete |
|---------------|-------------|----------------|----------------|
| `faculty_private` | Owning faculty only | Owning faculty only | Owning faculty only |
| `college_shared` | All faculty in institution | Any faculty + admins | Faculty (own uploads) + admins |

### File Security

- **No local disk writes** — files stream through RAM only
- **Original file name stripped** — files renamed to UUID on R2
- **Pre-signed URLs** — temporary (60 min), cryptographically signed, never stored
- **ClamAV scanning** — optional in-memory scan before any write
- **Section restrictions** — `allowed_sections` field controls which sections can view a resource

### Malware Response

When ClamAV detects malware:
1. Upload request returns `400 { "error": "MALWARE_DETECTED:VirusName" }`
2. File bytes are discarded from RAM
3. No data is written to R2 or PostgreSQL
4. The event is logged at WARNING level

When ClamAV is unavailable (`CLAMAV_ENABLED=false` or connection refused):
- Scan is skipped
- Security status is set to `PENDING` (not `VERIFIED_SAFE`)
- Upload proceeds normally

---

## Migration

To generate a new migration after model changes:

```bash
cd backend/
python -m alembic revision --autogenerate -m "describe change"
python -m alembic upgrade head
```

To check current migration state:

```bash
python -m alembic current
```

---

## Testing the Pipeline

### Quick Test (CLI)

The authoritative live check runs inside the API container and performs a full
R2 round-trip including a presigned HTTPS fetch:

```bash
docker exec intelliattend-api-staging \
  python scripts/verify_r2_storage.py --expect-environment staging
```

Manual API upload (with server running):

```bash
curl -X POST http://localhost:8000/api/v1/resources/upload \
  -H "Authorization: Bearer <firebase-token>" \
  -F "file=@test.pdf" \
  -F "scope=faculty_private"
```

### End-to-End Flow

1. Faculty uploads a PDF → `POST /api/v1/resources/upload`
2. Server scans, dedups, uploads to R2, writes to DB
3. Faculty opens "My Resources" → `GET /api/v1/resources/my-resources`
4. Faculty taps a resource → `GET /api/v1/resources/{id}/presigned-url`
5. SmartBoard receives URL via WS `resource_ready` event
6. SmartBoard fetches file via pre-signed URL (60 min window)
7. File rendered in ephemeral browser memory
8. Session ends → browser wipe (frontend responsibility)
