# Firebase production project migration runbook

**Old project:** `intelliattend-a2564` → becomes **development only**  
**New project:** `intelliattend-3745-prod` → becomes **production**

Users keep their email identity, get **new Firebase UIDs** and **new random
passwords**. The Postgres clone is remapped from old UID → new UID before
cutover. Nothing in this runbook touches production until the final, explicitly
approved step.

## Secure working files (local operator machine, mode 0600)

| File | Contents |
|---|---|
| `~/.config/intelliattend/prod/firebase-admin-sdk.json` | new production service account key |
| `<secure-temp>/firebase-migration/matched-users.json` | old Firebase accounts matched to DB emails |
| `<secure-temp>/firebase-migration/uid-mapping.json` | old_uid → new_uid + new password (SECRET) |
| `<secure-temp>/prod-clone/db/production_dump.sql.gz` | production DB clone (PII) |

Never commit these files or paste their contents into tickets/chat.

## Steps completed before cutover

1. Firebase CLI installed and authenticated as the project owner.
2. New project created: `intelliattend-3745-prod`, Auth/Email-Password enabled.
3. Old project users exported: `firebase auth:export --project intelliattend-a2564`.
4. 442 old accounts matched to cloned DB users by email.
5. New users created in the new project with new UIDs and random passwords;
   mapping saved to the 0600 file above.

## Remap the cloned database (safe — local only)

The Firebase UID lives in `users.firebase_uid`, **not** `users.id`. Every
foreign key references `users.id`, which stays unchanged. So the safe migration
only rewrites `users.firebase_uid`, matched by email:

```bash
# dry run
./backend/.venv/bin/python scripts/migration/remap_firebase_uid_by_email.py \
  --mapping <secure-temp>/firebase-migration/uid-mapping.json \
  --database-url <url-to-intelliattend_prod_clone>

# apply to the CLONE only
... same command ... --execute
```

Verified result on the clone: `442 entries → 442 matched → 442 updated,
0 left wrong`; `users = 2,698`, `alembic = 0053_institution_clients`.

`scripts/migration/remap_postgres_uids.py` is retained for the older
"UID stored in users.id" scenario but is **not used** here — it would find 0
rows because Firebase UID is not the primary key.

## Production cutover (REQUIRES OWNER APPROVAL — do not run yet)

1. Take a fresh production DB backup (on the droplet, outside the deploy tree):
   ```bash
   pg_dump ... | gzip > /root/db-backups/pre_cutover_$(date +%s).sql.gz
   ```
2. Add/update GitHub secrets:
   - `FIREBASE_CREDENTIALS_PROD` = contents of the new production service account key
   - `SERVICE_ACCOUNT_KEY` = same key (used by `deploy-do.yml`)
3. Update `.github/workflows/deploy-do.yml`: `FIREBASE_PROJECT_ID=intelliattend-3745-prod`.
4. Merge the config PR to `school-main` → deploy writes the new key/project to the droplet.
5. Restore the remapped DB into production during a short maintenance window.
6. Verify: production health 200, a mapped user signs in with the new password,
   SmartBoard re-registration works, FCM push reaches a device.
7. Revoke the old key `0692e0bc…` and demote `intelliattend-a2564` to dev-only.

## Rollback

- Restore `/root/db-backups/pre_cutover_*.sql.gz` on the droplet.
- Revert the `deploy-do.yml` project ID change and redeploy with the old key.
- Keep the old project active during the rollback window.

## Risks

- 2,256 DB users had no Firebase account and keep their existing (unmapped) IDs.
- All client apps and boards carry Firebase web config (apiKey/projectId/senderId)
  and must be rebuilt for the new project before cutover.
- FCM device tokens are project-scoped; expect a push-delivery gap until devices
  re-register.
