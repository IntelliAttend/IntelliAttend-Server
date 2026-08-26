#!/bin/bash
# ============================================================
# IntelliAttend — Database Migration to DigitalOcean
# Run this on your HOME SERVER to dump the database
# ============================================================

set -e

echo "🗄️  IntelliAttend Database Migration"
echo "====================================="
echo ""

# Configuration
DB_HOST="${DB_HOST:-localhost}"
DB_PORT="${DB_PORT:-5432}"
DB_NAME="${DB_NAME:-intelliattend}"
DB_USER="${DB_USER:-intelliattend}"
DROPLET_IP="${DROPLET_IP:-}"

if [ -z "$DROPLET_IP" ]; then
    echo "❌ Please set DROPLET_IP environment variable"
    echo "   Example: DROPLET_IP=123.45.67.89 ./scripts/migrate-db.sh"
    exit 1
fi

# Step 1: Dump database
echo "📤 Dumping database from home server..."
pg_dump -h $DB_HOST -p $DB_PORT -U $DB_USER $DB_NAME > /tmp/intelliattend_backup.sql
echo "✅ Database dumped to /tmp/intelliattend_backup.sql"

# Step 2: Copy to DigitalOcean
echo ""
echo "📤 Copying dump to DigitalOcean droplet..."
scp /tmp/intelliattend_backup.sql root@$DROPLET_IP:/tmp/

# Step 3: Restore on DigitalOcean
echo ""
echo "📥 Restoring database on DigitalOcean..."
ssh root@$DROPLET_IP << 'EOF'
    sudo -u postgres psql -c "DROP DATABASE IF EXISTS intelliattend;"
    sudo -u postgres psql -c "CREATE DATABASE intelliattend OWNER intelliattend;"
    sudo -u postgres psql intelliattend < /tmp/intelliattend_backup.sql
    echo "✅ Database restored on DigitalOcean"
EOF

echo ""
echo "✅ Migration complete!"
echo ""
echo "Next steps:"
echo "1. Update .env with new database credentials"
echo "2. Start the application: docker compose -f docker-compose.prod.yml up -d"
