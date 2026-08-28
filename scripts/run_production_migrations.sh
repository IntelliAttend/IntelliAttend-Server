#!/usr/bin/env bash
# Run Alembic migrations on production after deploying school-main.
#
# Usage (SSH into production server):
#   ssh root@68.183.83.100
#   cd /opt/intelliattend/backend
#   bash scripts/run_production_migrations.sh
#
# What it does:
#   1. Runs migration 0036 (add department_id to users, unify roles)
#   2. Runs migration 0037 (enable RLS on all resource tables)
#   3. Verifies RLS is active

set -euo pipefail

echo "=== IntelliAttend Production Migrations ==="
echo "Timestamp: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo

# Check we're in the right directory
if [ ! -f "alembic.ini" ]; then
  echo "ERROR: alembic.ini not found. Run from the backend directory."
  exit 1
fi

# Check database connectivity
echo "1. Testing database connectivity..."
python3 -c "
import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
import os
url = os.environ.get('DATABASE_URL', 'postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend_school')
engine = create_async_engine(url)
async def test():
    async with engine.connect() as conn:
        result = await conn.execute(__import__('sqlalchemy').text('SELECT version()'))
        print(f'   Connected: {result.scalar()}')
asyncio.run(test())
" || { echo "ERROR: Cannot connect to database"; exit 1; }

echo
echo "2. Running Alembic migrations..."
alembic upgrade head

echo
echo "3. Verifying RLS policies..."
python3 -c "
import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
import os
url = os.environ.get('DATABASE_URL', 'postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend_school')
engine = create_async_engine(url)
async def verify():
    async with engine.connect() as conn:
        result = await conn.execute(__import__('sqlalchemy').text(\"\"\"
            SELECT schemaname, tablename, rowsecurity
            FROM pg_tables
            WHERE schemaname = 'public'
            AND rowsecurity = true
            ORDER BY tablename
        \"\"\"))
        rows = result.fetchall()
        print(f'   RLS enabled on {len(rows)} tables:')
        for schema, table, rls in rows:
            print(f'     - {table} (RLS={rls})')
asyncio.run(verify())
" || echo "   WARNING: Could not verify RLS (non-critical)"

echo
echo "4. Verifying department_id column..."
python3 -c "
import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
import os
url = os.environ.get('DATABASE_URL', 'postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend_school')
engine = create_async_engine(url)
async def verify():
    async with engine.connect() as conn:
        result = await conn.execute(__import__('sqlalchemy').text(\"\"\"
            SELECT column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_name = 'users' AND column_name = 'department_id'
        \"\"\"))
        row = result.fetchone()
        if row:
            print(f'   users.department_id: {row[1]} (nullable={row[2]})')
        else:
            print('   WARNING: users.department_id not found!')
asyncio.run(verify())
" || echo "   WARNING: Could not verify column (non-critical)"

echo
echo "=== Migrations complete ==="
echo "Next steps:"
echo "  1. Verify API starts: curl -s https://api.intelliattend.app/health"
echo "  2. Run smoke tests: python3 scripts/smoke_test_authorization.py --api https://api.intelliattend.app"
echo "  3. Verify RLS: python3 scripts/verify_rls.py --api https://api.intelliattend.app"
