# Linux Server — Cloudflare Tunnel Domain Setup

## Overview

Add the new production domain `intelliattend.balaseetharamanjaneyulu.com` to the `intelliattend` Cloudflare tunnel that routes to the backend running in Docker.

**Prerequisite:** `cloudflared` is already installed and authenticated on the Linux server.

---

## Step 1 — Edit the Cloudflare tunnel config

```bash
sudo nano /etc/cloudflared/config.yml
```

The file currently looks like this:

```yaml
tunnel: intelliattend
credentials-file: /home/<user>/.cloudflared/<uuid>.json

ingress:
  - hostname: api.balaseetharamanjaneyulu.com
    service: http://localhost:8000
  - service: http_status:404
```

**Change it to:**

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

One line is added: `- hostname: intelliattend.balaseetharamanjaneyulu.com` before the existing `api` line.

**Save and exit:**
- `nano`: `Ctrl+O` → `Enter` → `Ctrl+X`
- `vim`: `Esc` → `:wq` → `Enter`

---

## Step 2 — Restart the tunnel

```bash
cloudflared tunnel restart intelliattend
```

If cloudflared runs as a systemd service instead:

```bash
sudo systemctl restart cloudflared
```

---

## Step 3 — Verify the tunnel is running

```bash
cloudflared tunnel info intelliattend
```

You should see active connectors (CREATED column has a recent timestamp).

---

## Step 4 — Verify the domain resolves

```bash
curl -I https://intelliattend.balaseetharamanjaneyulu.com/health
```

Expected response: HTTP `200 OK`

---

## Step 5 — Update CORS in .env

On the Linux server, edit `IntelliAttend-Server/backend/.env`:

```bash
cd IntelliAttend-Server
nano backend/.env
```

Find the `CORS_ORIGINS` line and add `https://intelliattend.balaseetharamanjaneyulu.com`:

```
CORS_ORIGINS=["http://localhost:5173","http://localhost:3000","https://admin.intelliattend.com","http://localhost:8080","http://192.168.0.5:8000","https://intelliattend.balaseetharamanjaneyulu.com","https://api-dev.balaseetharamanjaneyulu.com"]
```

---

## Step 6 — Rebuild and restart the backend container

```bash
docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
```

This rebuilds the container with the updated .env and restarts it.

---

## Step 7 — Verify the backend is serving requests

```bash
curl -I https://intelliattend.balaseetharamanjaneyulu.com/api/v1/health
```

Expected: `200 OK`

---

## Summary

| Domain | Purpose | Tunnel |
|--------|---------|--------|
| `intelliattend.balaseetharamanjaneyulu.com` | Production API (mobile apps) | `intelliattend` (Linux) |
| `api.balaseetharamanjaneyulu.com` | Secondary API domain (same Linux tunnel) | `intelliattend` (Linux) |
| `api-dev.balaseetharamanjaneyulu.com` | Development API (separate tunnel on Mac) | `intelliattend-dev` (Mac) |

> ⚠️ The `api-dev` domain is handled by a separate tunnel on the Mac. Do not add it to the Linux server config.
