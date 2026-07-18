# GitHub Student Developer Pack — Benefits for IntelliAttend

This document maps GitHub Student Developer Pack resources to IntelliAttend's infrastructure needs, prioritized by impact.

---

## Current Architecture

```
User's Laptop (192.168.0.4)
  └── Backend API (FastAPI)     ❌ Goes offline when laptop closes

Home Server (192.168.0.11)
  ├── PostgreSQL (bare-metal)   ✅ Always on
  ├── Redis (Docker)            ✅ Always on
  └── Cloudflare Tunnel         ✅ Always on

Cloudflare (Free)
  ├── intelliattend.app DNS     ✅
  ├── api.intelliattend.app     ❌ Not live yet
  ├── SSL/TLS                   ✅
  └── Tunnel                    ✅

Admin Panel (local machine)
  └── React SPA                 ❌ Not deployed
```

---

## Priority 1 — DigitalOcean ($200 credit)

**Problem:** Backend runs on your laptop. Close the lid, everything dies. Smart boards stop working, students get errors.

**Solution:** Move the backend to a DigitalOcean droplet. The $200 credit covers ~16 months of a $12/mo plan.

| Spec | $12/mo Droplet |
|---|---|
| vCPU | 2 |
| RAM | 2 GB |
| SSD | 60 GB |
| Transfer | 2 TB |
| Uptime | 99.99% SLA |
| Your cost | **$0 for 16 months** |

### What moves to DigitalOcean

| Service | Currently | Moves to DO? |
|---|---|---|
| Backend API (FastAPI) | Your laptop | ✅ |
| PostgreSQL | Home server `192.168.0.11` | ✅ (or keep on home server) |
| Redis | Home server `192.168.0.11` | ✅ (or keep on home server) |
| Cloudflare Tunnel | Home server | ✅ (runs on DO instead) |

**Why move PostgreSQL too:**
- Lower latency (API + DB on same server, no network hop)
- Simpler setup (no SSH tunnel, no port forwarding)
- One server to maintain instead of two

**Why keep PostgreSQL at home:**
- If you have lots of data (42k+ tokens), migration takes effort
- Home server already has it running

**Recommendation:** Move everything to DO. The $200 credit makes it free, and a single server is far less headache.

### Migration Steps (once you decide)

1. Create a DigitalOcean droplet (Ubuntu 24.04)
2. Install Docker + Docker Compose
3. Copy the project code to the droplet
4. Set up PostgreSQL + Redis on the droplet
5. Import the database dump from the home server
6. Run the backend on the droplet
7. Point Cloudflare Tunnel to the droplet
8. Done — no more reliance on your laptop or home server

---

## Priority 2 — Sentry (Free via Student Pack)

**Problem:** Your error tracking (GlitchTip) is self-hosted and barely functional. You have no idea when the API crashes or throws errors.

**Solution:** Sentry gives you production-grade error monitoring for free through the Student Pack.

| Feature | What It Means |
|---|---|
| Real-time alerts | Get email/Slack when the API crashes |
| Error grouping | 100 identical errors become 1 issue |
| Stack traces | See exactly which line of code failed |
| Performance monitoring | See slow API endpoints |
| User context | Know which user/request caused the error |

### Setup

1. Go to https://sentry.io and sign up (use GitHub Student Pack)
2. Create a project → select Python (FastAPI)
3. Install `sentry-sdk` in the backend
4. Add Sentry DSN to `.env`
5. Done — errors appear in Sentry dashboard in real-time

---

## Priority 3 — Twilio SendGrid (15k emails/month free)

**Problem:** Your app has no email capability. You can't:
- Send password reset links
- Notify faculty about attendance reports
- Send alerts to admin
- Verify user emails

**Solution:** SendGrid (via Student Pack) gives 15,000 free emails/month.

### What to Use It For

| Feature | Triggers |
|---|---|
| Password reset | User clicks "Forgot Password" |
| Attendance summary | Daily/weekly report to faculty |
| Low trust alerts | Student with suspicious attendance flagged |
| Welcome email | New user registered |
| Weekly digest | Admin gets system health summary |

### Setup

1. Sign up at https://sendgrid.com (use GitHub Student Pack offer)
2. Create an API key
3. Add to backend `.env`: `SENDGRID_API_KEY=...`
4. Install a mail library or use SendGrid's Python SDK

---

## Priority 4 — Figma (Free via Student Pack)

**Use for:** Designing the `www.intelliattend.app` landing page and any future UI work before writing code.

Professional design tool, free through the pack. Plan landing page layouts, color schemes, and dashboard mockups before building.

---

## Priority 5 — Name.com Domain Renewal

**Use for:** Your `intelliattend.app` domain. The Student Pack includes free or discounted `.app` domains — check if your domain renewal is covered.

---

## Infrastructure Roadmap

```
Phase 1 (Now)
└── Get api.intelliattend.app live
    ├── socat tunnel → local backend
    └── Update Cloudflare DNS

Phase 2 (This Week)
└── Deploy Admin Panel
    ├── npm run build
    └── Cloudflare Pages → dashboard.intelliattend.app

Phase 3 (Free with Student Pack)
└── Move to DigitalOcean
    ├── Create droplet ($200 credit)
    ├── Deploy backend permanently
    ├── Set up Sentry
    └── Set up SendGrid

Phase 4 (Next)
└── Build www.intelliattend.app
    ├── Landing page design (Figma)
    ├── Build with HTML/CSS or React
    └── Deploy to Cloudflare Pages
```

---

## Cost Summary

| Resource | Without Student Pack | With Student Pack |
|---|---|---|
| Backend hosting | $12-24/mo | **$0 for 16 months** (DigitalOcean) ✅ |
| Error monitoring | $26/mo (Sentry) | **$0** |
| Email service | $20/mo (SendGrid) | **$0** (15k/mo free) |
| Domain | $12/yr | Check if .app is covered |
| Design tool | $12/mo (Figma) | **$0** |
| DNS / CDN | $0 (Cloudflare) | $0 |
| **Total** | **~$70-82/mo** | **~$0-1/mo** |

---

## Getting Started

1. **Create a DigitalOcean account** using your GitHub Student Pack link
2. **Claim the $200 credit** — it's automatically applied when you sign up via the pack
3. **Copy the SSH key** from your home server (or generate a new one)
4. Run setup script on droplet: `bash scripts/setup-droplet.sh`
5. Run database migration: `DROPLET_IP=<ip> bash scripts/migrate-db.sh`
6. Deploy: `docker compose -f docker-compose.prod.yml up -d`

### DigitalOcean Migration — COMPLETED

**Droplet:** `68.183.83.100` (Ubuntu 24.04, 2 vCPU, 2GB RAM, Bangalore region)

**Services running:**
- Backend API: `https://api.intelliattend.app`
- Health check: `https://api.intelliattend.app/health`
- API docs: `https://api.intelliattend.app/docs`

**Infrastructure:**
- Docker container: `intelliattend-backend`
- Cloudflare Tunnel: `intelliattend-prod` (ID: 47055203-0f0f-4b87-9d8b-115e2891be9e)
- Firebase Firestore: Connected

**Setup scripts created:**
- `scripts/setup-droplet.sh` — Automated droplet setup
- `scripts/migrate-db.sh` — Database dump and restore
- `.env.prod` — Production environment template

**Files modified:**
- `docker-compose.prod.yml` — DATABASE_URL now uses env var (defaults to localhost)
