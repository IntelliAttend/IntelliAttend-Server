# Credentials

Firebase service account keys. Mounted by `docker-compose.yml` at `/app/config`.

### Files

| File | Purpose |
|---|---|
| `serviceAccountKey.json` | Read by the application at runtime (`GOOGLE_APPLICATION_CREDENTIALS`). Gitignored. |
| `intelliattend-a2564-*.json` | Original key file downloaded from Firebase Console. Gitignored. |

### Local development

`backend/serviceAccountKey.json` is a copy used when running outside Docker. Both files contain the same key and are gitignored.
