# Production Firebase Admin Key — handling rules

**Project:** `intelliattend-3745-prod` (display name "IntelliAttend Production")  
**Service account:** `firebase-adminsdk-fbsvc@intelliattend-3745-prod.iam.gserviceaccount.com`  
**Local secure path (this machine only):** `~/.config/intelliattend/prod/firebase-admin-sdk.json`  
**Key ID:** `36749642…` (first 8 chars only — never record the full key here)

## Rules (mandatory)

1. This key is **production-only**. Never use it for local development,
   staging, tests, or a developer laptop (other than the migration operator's
   secured machine during cutover).
2. Never commit it, paste it into a ticket/PR/chat, or copy it to a shared
   drive. It is stored outside the repository in a `0700` directory with
   `0600` file mode.
3. The deployed key is delivered via the GitHub secret
   `FIREBASE_CREDENTIALS_PROD` and written by `deploy-do.yml` to
   `/opt/intelliattend/backend/serviceAccountKey.json` with mode `0600`.
4. Rotate it immediately if it is ever exposed: create a new key → update
   the GitHub secret → deploy → verify auth/FCM → revoke the old key.
5. The previous project `intelliattend-a2564` becomes the **development**
   project only. Its old key (`0692e0bc…`) must never be used for production
   again.
6. After cutover, delete this local working copy (or keep it only with the
   `0600` restriction and record the date in the quarterly review checklist).

## Never store here

- The private key contents, password hash parameters, or any credential value.
- A production database dump — see `ENVIRONMENT_SEPARATION.md`.
