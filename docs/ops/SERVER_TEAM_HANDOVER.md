# Server Team Handover — IntelliAttend Production Setup

## 1. Cloudflare Tunnel — Add Production Domain

SSH into the Linux server and edit the cloudflared config:

```bash
sudo nano /etc/cloudflared/config.yml
```

Current file:
```yaml
tunnel: intelliattend
credentials-file: /home/<user>/.cloudflared/<uuid>.json

ingress:
  - hostname: api.balaseetharamanjaneyulu.com
    service: http://localhost:8000
  - service: http_status:404
```

Change to:
```yaml
tunnel: intelliattend
credentials-file: /home/<user>/.cloudflared/<uuid>.json

ingress:
  - hostname: intelliattend.balaseetharamanjaneyulu.com
    service: http://localhost:8000
  - hostname: api.balaseetharamanjaneyulu.com
    service: http://localhost:8000
  - service: http_status:404
```

Restart the tunnel:
```bash
cloudflared tunnel restart intelliattend
```

Verify:
```bash
curl -I https://intelliattend.balaseetharamanjaneyulu.com/health
```

Expected: `HTTP/1.1 200 OK`

---

## 2. Rebuild & Restart Backend Container

After the tunnel is live, rebuild the Docker container to pick up the latest CORS and config changes:

```bash
cd ~/IntelliAttend-Server
docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
```

Verify the backend responds:
```bash
curl -I http://localhost:8000/health
curl -I https://intelliattend.balaseetharamanjaneyulu.com/api/v1/health
```

---

## 3. Server Configuration Changes (All Done in Code)

The following changes are already in the repo — they take effect after rebuild:

| Change | File | What |
|---|---|---|
| **Workers** | `backend/Dockerfile` | `--workers 4` added to uvicorn for CPU parallelism |
| **Redis URL** | `docker-compose.prod.yml` | `REDIS_URL=redis://redis-cache:6379/0` (service name, not bridge IP) |
| **CORS** | `backend/.env` | Both `intelliattend.balaseetharamanjaneyulu.com` and `api-dev.balaseetharamanjaneyulu.com` allowed |
| **Redis AOF** | `docker-compose.prod.yml` | `--appendonly yes` — if HDD causes fsync stalls, change to `--appendonly no` |

---

## 4. Verification Checklist

- [ ] `intelliattend.balaseetharamanjaneyulu.com/health` returns `200 OK`
- [ ] `api-dev.balaseetharamanjaneyulu.com/health` returns `200 OK`
- [ ] `cloudflared tunnel info intelliattend` shows active connectors
- [ ] Backend logs show no Redis connection errors

## 5. Domains Summary

| Domain | Tunnel | Server | Purpose |
|---|---|---|---|
| `intelliattend.balaseetharamanjaneyulu.com` | `intelliattend` (ID `51d3f514…`) | Linux | Production API (mobile apps use this) |
| `api.balaseetharamanjaneyulu.com` | `intelliattend` (ID `51d3f514…`) | Linux | Secondary API domain (same tunnel) |
| `api-dev.balaseetharamanjaneyulu.com` | `intelliattend-dev` (ID `6c2143de…`) | Mac (localhost:8000) | Development API — separate tunnel, not on this server |

> ⚠️ The `api-dev` domain is handled by a **separate tunnel on the Mac** for development. Do not add it to this server's config.
