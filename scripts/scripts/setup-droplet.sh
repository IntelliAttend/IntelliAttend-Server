#!/bin/bash
# ============================================================
# IntelliAttend — DigitalOcean Droplet Setup Script
# Run this on a fresh Ubuntu 24.04 droplet as root
# ============================================================

set -e

echo "🔧 IntelliAttend DigitalOcean Setup"
echo "===================================="

# ── Step 1: System Update ───────────────────────────────────
echo ""
echo "📦 Updating system packages..."
apt update && apt upgrade -y

# ── Step 2: Install Docker ──────────────────────────────────
echo ""
echo "🐳 Installing Docker..."
apt install -y docker.io docker-compose-v2
systemctl enable docker
systemctl start docker

# ── Step 3: Install PostgreSQL ──────────────────────────────
echo ""
echo "🐘 Installing PostgreSQL..."
apt install -y postgresql postgresql-client
systemctl enable postgresql
systemctl start postgresql

# ── Step 4: Install other dependencies ──────────────────────
echo ""
echo "📦 Installing additional packages..."
apt install -y git curl ufw

# ── Step 5: Configure Firewall ──────────────────────────────
echo ""
echo "🔥 Configuring firewall..."
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

# ── Step 6: Create deploy user ──────────────────────────────
echo ""
echo "👤 Creating deploy user..."
if ! id "deploy" &>/dev/null; then
    adduser --disabled-password --gecos "" deploy
    usermod -aG docker deploy
    usermod -aG sudo deploy
fi

# ── Step 7: Setup application directory ─────────────────────
echo ""
echo "📁 Setting up application directory..."
mkdir -p /opt/intelliattend
chown deploy:deploy /opt/intelliattend

# ── Step 8: Create PostgreSQL database ──────────────────────
echo ""
echo "🗄️  Creating PostgreSQL database..."
sudo -u postgres psql -c "CREATE USER intelliattend WITH PASSWORD 'intelliattend_prod';" 2>/dev/null || true
sudo -u postgres psql -c "CREATE DATABASE intelliattend OWNER intelliattend;" 2>/dev/null || true
sudo -u postgres psql -c "GRANT ALL PRIVILEGES ON DATABASE intelliattend TO intelliattend;" 2>/dev/null || true

# ── Step 9: Install cloudflared ─────────────────────────────
echo ""
echo "☁️  Installing cloudflared..."
if ! command -v cloudflared &> /dev/null; then
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared $(lsb_release -cs) main" | tee /etc/apt/sources.list.d/cloudflared.list
    apt update
    apt install -y cloudflared
fi

echo ""
echo "✅ Setup complete!"
echo ""
echo "Next steps:"
echo "1. Copy your project to /opt/intelliattend"
echo "2. Copy .env.prod to /opt/intelliattend/.env"
echo "3. Import your database dump"
echo "4. Run: docker compose -f docker-compose.prod.yml up -d"
echo "5. Setup cloudflared tunnel"
