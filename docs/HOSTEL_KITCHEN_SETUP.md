# Hostel Kitchen Management — local setup and authentication

This guide covers the existing Hostel Kitchen Management app only. It does not
change the FastAPI + PostgreSQL + Alembic + Firebase Auth architecture.

## What was broken

1. **Kitchen dashboard `Network Error`** — the frontend was opened from
   `http://127.0.0.1` (or `http://127.0.0.1:5173`), but backend CORS allowed
   only `http://localhost:5173` and `http://localhost:3000`. The browser hid
   the rejected preflight/response as an opaque `Network Error`.
   `backend/.env` and `backend/app/core/config.py` now allow both `localhost`
   and `127.0.0.1` on ports `80`, `3000`, `4173`, and `5173`.
2. **No login prompt** — static/deployed builds used relative `/api/v1/...`
   bootstrap calls, which resolved against the SPA host instead of FastAPI.
   `App.tsx` and `Login.tsx` now use the absolute `VITE_API_BASE_URL`.
3. **Kitchen personas were rejected** — login gated on six legacy roles.
   Backend-backed personas (`warden`, `store_keeper`, etc.) now authorize via
   `/api/v1/access/me`, and kitchen personas redirect to `/dashboard/kitchen`.

## 1. Firebase configuration

1. In the Firebase console for `intelliattend-a2564`, enable **Email/Password**
   under Authentication → Sign-in method.
2. Add `localhost` and `127.0.0.1` to Authentication → Settings → Authorized
   domains.
3. Download a Firebase Admin SDK service account JSON with the **Firebase
   Admin SDK Administrator Service Agent** role and place it at
   `backend/serviceAccountKey.json`. Keep it out of source control.
4. Use the public Web config values in `IntelliAttend-AdminPanel/.env.local`.
   The Web API key is public by design; the Admin SDK JSON is a secret.

## 2. Backend configuration

From `IntelliAttend-Server/backend`, copy `.env.example` to `.env` (or edit the
existing `.env`) and set:

```dotenv
DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@HOST:5432/intelliattend_school
GOOGLE_APPLICATION_CREDENTIALS=serviceAccountKey.json
FIREBASE_PROJECT_ID=intelliattend-a2564
CORS_ORIGINS=["http://localhost","http://127.0.0.1","http://localhost:80","http://127.0.0.1:80","http://localhost:3000","http://127.0.0.1:3000","http://localhost:4173","http://127.0.0.1:4173","http://localhost:5173","http://127.0.0.1:5173"]
```

Create an explicit origin for every host/port from which the panel is opened.
Do **not** fix this with `*` or by disabling CORS.

Apply migrations:

```bash
cd IntelliAttend-Server/backend
../.venv/bin/alembic upgrade head
```

Expected head: `0060_fix_snack_issue_check` (snack sessions plus the corrected snack-issue check constraint).

## 3. Frontend configuration

From `IntelliAttend-AdminPanel`, create `.env.local`:

```dotenv
VITE_API_BASE_URL=http://localhost:8000
VITE_PROXY_TARGET=http://localhost:8000
VITE_FIREBASE_API_KEY=AIzaSyBazEmYqABDjU9627m5AaVH47piSsB78G8
VITE_FIREBASE_AUTH_DOMAIN=intelliattend-a2564.firebaseapp.com
VITE_FIREBASE_PROJECT_ID=intelliattend-a2564
VITE_FIREBASE_STORAGE_BUCKET=intelliattend-a2564.firebasestorage.app
VITE_FIREBASE_MESSAGING_SENDER_ID=738499328288
VITE_FIREBASE_APP_ID=1:738499328288:web:7a4c7b8c9d0e1f2a3b4c5d
```

No trailing slash on `VITE_API_BASE_URL`. For the dev deployment, use
`https://api-dev.balaseetharamanjaneyulu.com` instead.

## 4. Create the first institution Super Admin

Run from `IntelliAttend-Server/backend` after migrations. The password is read
from `ADMIN_PASSWORD`, or prompted securely if that variable is not set. It is
never accepted as a CLI argument and never stored in source.

```bash
# Option A: prompt for the password
python -m scripts.create_first_admin \
  --email admin@mrcet.intelliattend.com \
  --name "MRCET Administrator" \
  --institution mrcet

# Option B: environment variable (unset it after use)
ADMIN_PASSWORD='choose-a-strong-password' python -m scripts.create_first_admin \
  --email admin@mrcet.intelliattend.com \
  --name "MRCET Administrator" \
  --institution mrcet
unset ADMIN_PASSWORD
```

The script is idempotent and creates/reuses:

- a Firebase Auth user with custom claims `role=admin` and `tenant_id=mrcet`;
- a PostgreSQL `users` row with `institution_id=mrcet`, `role=admin`,
  `auth_status=active`, and the Firebase UID;
- one active `user_role_assignments` row with persona `admin`.

`admin` is the application role for an institutional Super Admin; the
`users.role` database constraint reserves `super_admin` for platform operators
created with `scripts/create_platform_admin.py`. Do not use
`scripts/seed_roles.py` — it contains hardcoded test passwords.

Afterwards, sign in at the frontend with that email/password. The login page
supports forgot-password via Firebase `sendPasswordResetEmail`.

Kitchen/hostel users are provisioned as normal users plus contextual role
assignments: `store_keeper` (requires a stock location), `warden` (requires a
hostel), or `admin` for full access. Use the admin's Access assignment UI or
the backend `/api/v1/access/role-assignments` endpoint.

## 5. Start the app

### Combined command

```bash
cd IntelliAttend-AdminPanel
npm run dev:all
```

This starts FastAPI at `http://127.0.0.1:8000` and Vite at
`http://127.0.0.1:5173`.

### Separate terminals

```bash
# Terminal 1 — backend
cd IntelliAttend-Server/backend
../.venv/bin/uvicorn main:app --reload --host 127.0.0.1 --port 8000

# Terminal 2 — frontend
cd IntelliAttend-AdminPanel
npm run dev -- --host 127.0.0.1
```

Open **http://127.0.0.1:5173**. If you really need `http://127.0.0.1`, put a
reverse proxy on port 80 forwarding to the Vite port and keep
`http://127.0.0.1` in `CORS_ORIGINS`.

## 6. Snacks management

Snacks are additional meal sessions in the same kitchen domain: `BREAKFAST`,
`MORNING_SNACK`, `LUNCH`, `EVENING_SNACK`, `DINNER`, and `SPECIAL_SNACK`.

- `GET /api/v1/kitchen/meal-sessions` lists the configurable catalogue.
- `PUT /api/v1/kitchen/meal-sessions/{id}` renames, reorders, enables or
  disables a session. `POST /meal-sessions` configures a session by code.
- `POST /api/v1/kitchen/meal-plans/generate-day` plans every active session
  for one date/hostel, applies dated menus first, then weekly templates, and
  generates ingredient requirements in one transaction.
- `GET /api/v1/kitchen/reports/snacks?date_from=...&date_to=...` supports
  `granularity=daily|weekly|monthly`, `session`, and `snack_item` filters.

Snack menus use the existing `menus` and `menu_items` tables with
`schedule_type=DATED` for date-specific menus. Snack recipes use the existing
`recipes` and `recipe_versions` tables with `category=SNACK`. Snack ingredients,
requirements, shortages, issues, consumption, wastage and purchase planning all
use the existing kitchen stock engine — no separate snack inventory exists.

## 7. Snack-only demo data

A repeatable seeder is available for local/demo environments:

```bash
cd IntelliAttend-Server/backend
python -m scripts.seed_demo_snacks --institution mrcet --days 30
python -m scripts.seed_demo_snacks --institution mrcet --verify-only
```

It creates only snack-session rows: 21 snack recipes, 73 dated snack menus,
73 snack plans, 385 requirement lines, 73 expected/confirmed counts, six
stock issues, 70 consumption records, 33 wastage records, three purchase plans
(pending/approved/completed), and 57 DEMO stock receipts. Every generated row
is marked with `[DEMO-SNACKS]` and ingredient codes use the `DEMO_SNACK_` prefix
so the data can be audited. Running the command again adds no duplicates.

## 8. Verification checklist

- `curl http://127.0.0.1:8000/health` → `200`
- `curl -i -X POST http://127.0.0.1:8000/api/v1/auth/status ...` with an
  invalid token → `401`
- `curl -i http://127.0.0.1:8000/api/v1/kitchen/dashboard` → `401` or `403`
  without a Firebase bearer token
- Browser devtools Network tab shows `200` for:
  `/api/v1/auth/status`, `/api/v1/auth/permissions`, `/api/v1/access/me`,
  `/api/v1/kitchen/dashboard`, `/api/v1/kitchen/shortages`,
  `/api/v1/kitchen/purchase-plans`, and `/api/v1/kitchen/stock`
- Dashboard cards and tables show database values, or honest empty states.
  Failures show a specific message plus a **Retry** button, never
  `Network Error`.
- Refresh keeps the user signed in; logout returns to `/login` and API calls
  without a token are rejected.
