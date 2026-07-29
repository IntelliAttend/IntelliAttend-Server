# Deployment Pipeline Audit & Fix Plan

## Diagnosis

### The Incident: Deploy to Production #30469717120 (Jul 29, 2026)

**Sequence of failure:**

| Time | Step | What happened |
|------|------|---------------|
| 16:13:37 | `Build and deploy` | SSH into DO droplet, start `docker compose build` |
| 16:25:28 | Build | Docker build succeeds (all pip packages installed) |
| 16:25:28–16:29:46 | Deploy | `docker compose down` + `docker compose up -d` runs |
| 16:29:46 | **SSH drops** | `client_loop: send disconnect: Broken pipe` — exit code 255 |
| 16:29:46 | `Rollback on failure` | Triggers rollback |
| 16:30:34 | Rollback | `No backup found! Manual intervention required.` |

**Result:** Old containers stopped → new ones may or may not have started → no backup image exists → server potentially down.

---

## Root Causes Identified

### 1. SSH Connection Fragility (Broken Pipe)

All SSH commands use **no keepalive options**. Long-running operations (`docker compose build` can take 10+ min) leave the SSH connection idle. Network devices (firewalls, NAT gateways, DO hypervisor) drop idle TCP connections.

**Evidence:**
```bash
# Current — no keepalive
ssh -i ~/.ssh/deploy_key root@$DO_HOST << 'CMD'
  ...
CMD
```

**The `client_loop: send disconnect: Broken pipe` at 16:29:46** is the SSH client detecting the server closed the TCP connection. The `*** System restart required ***` banner also indicates the droplet had a pending kernel update, which can cause hypervisor-level instability.

**Fix:** Add `ServerAliveInterval=15 ServerAliveCountMax=3` to every SSH call.

### 2. Deploy Destroys Before Verifying

The build+deploy step runs **three destructive commands sequentially** in a single SSH heredoc:

```bash
docker compose build          # Build (safe)
docker compose down --remove-orphans  # KILLS old container
docker compose up -d          # Starts new container
```

If `docker compose up -d` fails (or the health check never passes), the old container is **already gone**. There is no way to recover without a backup image.

### 3. Backup Image Strategy Is Fragile

The "Backup running container" step uses **`docker commit`** — which captures the container's **live filesystem state**, not the original image:

```bash
CONTAINER=$(docker ps --filter "name=intelliattend-api-prod" --format "{{.Names}}" | head -1)
if [ -n "$CONTAINER" ]; then
  docker commit "$CONTAINER" "intelliattend-backup:${BACKUP_TAG}"
fi
```

Problems:
- **Silent skip**: If no container named `intelliattend-api-prod` exists (first deploy, manual restart), `$CONTAINER` is empty and no backup is created.
- **State bleed**: `docker commit` includes logs, temp files, and any modifications made at runtime.
- **No tag fallback**: The original `intelliattend-api:prod` image tag is overwritten by `docker compose build`, leaving no reference to the previously-working image.

### 4. Rollback Bypasses Docker Compose

The rollback step runs:
```bash
docker compose down --remove-orphans 2>/dev/null || true
docker run -d \
  --name intelliattend-api-prod \
  --network intelliattend-prod_intelliattend-net \
  ...
  intelliattend-backup:${LATEST_BACKUP}
```

`docker compose down --remove-orphans` **removes the compose-managed network**. If the compose network is deleted, the subsequent `docker run --network intelliattend-prod_intelliattend-net` **fails** because the network no longer exists (unless other compose services like Redis still hold it open).

The rollback should use `docker compose up` with a tagged rollback image — never raw `docker run`.

### 5. Health Check Is a Separate Step

The "Health check" step runs **outside the SSH session**, as a separate GH Actions step:
```yaml
- name: Health check
  run: |
    for i in $(seq 1 30); do
      if curl -sf https://api.intelliattend.app/api/v1/health > /dev/null 2>&1; then ...
```

If the "Build and deploy" SSH step fails (broken pipe), the health check step **never runs** and the rollback is triggered immediately — even if the container actually started successfully.

### 6. Cleanup Removes Wrong Images

```bash
docker images intelliattend-backup --format '{{.Tag}}' | sort -r | tail -n +6 | xargs -r -I {} docker rmi ...
```

Keeps only the **5 most recent backup images by tag name** (sorted alphabetically). Tag names are timestamps (`20260729_1329`), but if a deploy fails mid-way, the backup tagged just before may be deleted while a newer (failed-state) image is kept.

### 7. `Deploy Server` Workflow Has No Rollback At All

### 8. `.gitignore` Patterns Wrong → `git clean -fd` Deletes Installer Files Every Deploy

The `backend/.gitignore` had patterns like `backend/updates/*.exe` — but this file lives in `backend/`, so patterns are relative to `backend/`. The pattern should be `updates/*.exe`, not `backend/updates/*.exe`.

**Effect:** The `updates/` directory is treated as **untracked** (not gitignored), so `git clean -fd` **deletes the entire directory** (including uploaded installer `.exe` files) on every deploy.

**Evidence (confirmed):**
```
Pattern in file:  backend/updates/*.exe   → matches backend/backend/updates/*.exe (WRONG)
Should be:        updates/*.exe           → matches backend/updates/*.exe (correct)
```

Additionally, `backend/static/smartboard/` had no gitignore entry at all.

**DB survives but files are gone:** The `BoardConfig` manifest record (version, file size) persists in Redis/RDB after deploy, but `git clean -fd` deletes the actual `.exe` from disk. The `/download/latest` endpoint sees a manifest with `file_size: 16506167` but returns 404 because the file doesn't exist.

**Fix:** Correct the `backend/.gitignore` patterns to `updates/` (ignore entire directory) and add `static/smartboard/`.

The self-hosted runner workflow:
```yaml
docker-compose -f compose.yml build
docker-compose -f compose.yml down --remove-orphans
docker-compose -f compose.yml up -d
```

Same destroy-before-verify pattern, zero rollback capability.

---

## Implementation Plan

### Fix 1: SSH Keepalive on All Commands

**File:** `.github/workflows/deploy-do.yml`

**Change:** Add SSH options globally via env var or inline.

```bash
# Before
ssh -i ~/.ssh/deploy_key root@$DO_HOST << 'CMD'

# After
SSH_OPTS="-o ServerAliveInterval=15 -o ServerAliveCountMax=3 -o TCPKeepAlive=yes"
ssh $SSH_OPTS -i ~/.ssh/deploy_key root@$DO_HOST << 'CMD'
```

**Why:** Sends a keepalive packet every 15s. If 3 consecutive keepalives fail (45s without response), SSH exits with error instead of hanging indefinitely.

---

### Fix 2: Pre-Tag Current Image Before Build

**File:** `.github/workflows/deploy-do.yml`

**Change:** Add a step to tag the current `intelliattend-api:prod` image BEFORE building the new one.

```bash
docker tag intelliattend-api:prod intelliattend-api:rollback-$(date +%Y%m%d_%H%M%S) || echo "No existing image to tag"
```

This creates a permanent reference to the currently-running image that survives the `docker compose build`.

**Why:** Even if `docker compose up -d` fails, we always have a known-good image tagged and available for rollback.

---

### Fix 3: Use `docker compose up -d --wait` for Verified Deploy

**File:** `.github/workflows/deploy-do.yml`

**Change:** Replace the destructive three-command sequence with a build + compose up with health verification.

Docker Compose v2 supports `--wait` which blocks until all containers pass their health checks (up to `--wait-timeout` seconds). The Dockerfile already has `HEALTHCHECK` and the compose file has `healthcheck`.

```bash
# Build (safe, no downtime)
docker compose build

# Deploy with health verification
# Compose replaces the old container atomically.
# --wait pauses until the new container passes its health check.
# --wait-timeout 120 means fail after 120s if not healthy.
docker compose up -d --wait --wait-timeout 120
```

**Why:** `--wait` eliminates the need for a separate health check step. The deploy only succeeds when the container is actually responding. If the health check fails, docker compose exits non-zero, GH Actions marks the step failed, and the rollback triggers — all without the old container being harmed prematurely.

---

### Fix 4: Compose-Based Rollback (Not Raw `docker run`)

**File:** `.github/workflows/deploy-do.yml`

**Change:** Rollback uses compose with the tagged rollback image.

```bash
# Find the most recent rollback tag
ROLLBACK_TAG=$(docker images intelliattend-api --format '{{.Tag}}' | grep '^rollback-' | sort -r | head -1)

if [ -n "$ROLLBACK_TAG" ]; then
  # Point the prod tag to the rollback image
  docker tag intelliattend-api:${ROLLBACK_TAG} intelliattend-api:prod

  # Start with compose (uses the rollback image)
  docker compose up -d --wait --wait-timeout 120
  echo "Rollback complete: intelliattend-api:${ROLLBACK_TAG}"
else
  echo "No rollback image found! Manual intervention required."
  exit 1
fi
```

**Why:** Compose handles networks, volumes, and ports correctly. No fragile `docker run --network` with hardcoded network names.

---

### Fix 5: Move Health Check Inside SSH (Remove Separate Step)

**File:** `.github/workflows/deploy-do.yml`

**Change:** Combine build, deploy, and health verification into a single SSH call with proper error handling. Remove the separate "Health check" step and instead rely on `docker compose up -d --wait` which handles this natively.

The separate health-check step becomes redundant:
- If `docker compose up -d --wait` succeeds → container is healthy, verified by Docker's own health check mechanism
- If it fails → step errors, rollback triggers, no need for a separate curl loop

---

### Fix 6: Safer Backup Cleanup

**File:** `.github/workflows/deploy-do.yml`

**Change:** Only clean up rollback images on SUCCESS, and keep images from at least the last 7 days rather than the last 5 by count. Also, never delete the most recent rollback image.

```bash
# Keep rollback images from the last 7 days
docker image prune --force --filter "until=168h" --filter "reference=intelliattend-api:rollback-*"
```

---

### Fix 7: `Deploy Server` (Self-Hosted Runner)

**File:** `.github/workflows/deploy.yml`

**Change:** Apply the same fix pattern:
- Pre-tag current image before build
- Use `docker compose up -d --wait --wait-timeout 120`
- Add rollback on failure using tagged image
- Keep the old running alongside if possible, or accept short downtime with guaranteed rollback

---

## Full To-Do List

### Phase 1: Fix Deploy to Production (`deploy-do.yml`)

- [ ] 1.1 Add `SSH_OPTS` variable with keepalive to all SSH commands
- [ ] 1.2 Add pre-deploy image tagging step: `docker tag intelliattend-api:prod intelliattend-api:rollback-<timestamp>`
- [ ] 1.3 Replace `docker compose down && docker compose up -d` with `docker compose up -d --wait --wait-timeout 120`
- [ ] 1.4 Remove the separate "Health check" step (redundant with `--wait`)
- [ ] 1.5 Rewrite rollback step to use tagged images + `docker compose up` instead of `docker commit` + `docker run`
- [ ] 1.6 Remove the "Backup running container" step (replaced by pre-tag + rollback image)
- [ ] 1.7 Fix cleanup step to use `docker image prune` by date instead of count
- [ ] 1.8 Move "Pull latest code" and "Write environment variables" to use `SSH_OPTS`

### Phase 2: Fix Deploy Server (`deploy.yml`)

- [ ] 2.1 Add pre-tag step before build
- [ ] 2.2 Use `docker compose up -d --wait` with timeout
- [ ] 2.3 Add rollback on failure step

### Phase 2.5: Fix `.gitignore` (Prevents Deletion of Installer Files)

- [ ] 2.4 Fix `backend/.gitignore`: `backend/updates/*.exe` → `updates/` (was wrong relative path)
- [ ] 2.5 Add `static/smartboard/` to `backend/.gitignore`
- [ ] 2.6 Ensure `updates/` and `static/smartboard/` directories have `.gitkeep` or are gitignored properly

### Phase 3: Deploy & Verify

- [ ] 3.1 Merge deploy-do.yml fixes to `school-main`
- [ ] 3.2 Trigger Deploy to Production and verify green run
- [ ] 3.3 Upload SmartBoard installer via Admin Panel
- [ ] 3.4 Verify download button works end-to-end

---

## Rollback Safety Diagram

```
                    ┌──────────────────────────┐
                    │   START DEPLOY           │
                    │   (school-main push)     │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  1. Backup DB            │
                    │  (pg_dump → .sql.gz)     │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  2. Tag current image    │
                    │  intelliattend-api:prod  │
                    │  → intelliattend-api:    │
                    │    rollback-20260729_*   │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  3. Pull latest code     │
                    │  (git reset --hard)      │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  4. Write .env           │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  5. Build new image      │
                    │  docker compose build    │
                    │  (overwrites :prod tag)  │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │  6. Deploy with verify   │
                    │  docker compose up -d    │
                    │  --wait --wait-timeout   │
                    │  120                     │
                    │                          │
                    │  ┌─────┐     ┌──────┐    │
                    │  │SUCCESS   │FAIL  │    │
                    │  └──┬──┘     └──┬───┘    │
                    └─────┼──────────┼─────────┘
                          │          │
              ┌───────────▼──┐   ┌───▼────────────┐
              │ 7. Notify    │   │ 8. Rollback     │
              │ success      │   │ docker tag      │
              │              │   │ rollback-* :prod │
              │ 8. Cleanup   │   │ docker compose  │
              │ old backups  │   │ up -d --wait    │
              └──────────────┘   └────────────────┘
```

The critical invariant: **Step 6 is the first moment any running container is touched.** Until then, the current production container is untouched. If step 6 fails, step 8 restores from the image tagged in step 2.

---

## SSH Keepalive Technical Detail

**Problem:** `client_loop: send disconnect: Broken pipe` (exit code 255)

SSH connections idle for long periods can be terminated by:
- **AWS/DigitalOcean NAT gateways** — 60-300s idle timeout
- **Corporate firewalls** — variable idle timeout
- **Hypervisor memory pressure** — older connections dropped first

**Fix:**
| Option | Value | Effect |
|--------|-------|--------|
| `ServerAliveInterval` | 15 | Send a null packet every 15 seconds |
| `ServerAliveCountMax` | 3 | Disconnect after 3 unanswered keepalives (45s) |
| `TCPKeepAlive` | yes | Also use TCP-level keepalive (less reliable, but defense in depth) |

**Result:** SSH stays connected through idle periods up to several hours as long as the server is reachable.
