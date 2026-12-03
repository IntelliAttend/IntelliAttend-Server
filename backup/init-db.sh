#!/bin/bash
# PostgreSQL init hook for the local dev stack (docker-compose.local.yml).
#
# Deliberately does NOT restore any production snapshot. Local databases start
# empty; apply migrations and seed synthetic data only. Real student/faculty
# data must never be copied to a developer machine.
set -e

echo "=== Local DB starts empty (no production snapshot) ==="
echo "Next steps: alembic upgrade head, then seed synthetic dev data."
