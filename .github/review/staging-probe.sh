set -uo pipefail
cd /opt/intelliattend-staging
COMPOSE="docker compose -f docker-compose.staging.yml --env-file backend/.env.staging"
API="https://api-stage.intelliattend.app"
KEY="AIzaSyCI7bNsb7gDg315QVQT3nDa6_BkYnV5XQE"

echo '=== MINT TOKEN (staging Firebase service account, read-only) ==='
echo '--- institution statuses ---'
$COMPOSE exec -T db-staging sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -c \"select status, count(*) from institutions group by status order by status\""
echo '--- candidate admins in ACTIVE tenants ---'
$COMPOSE exec -T db-staging sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -c \"select u.email, u.role, u.institution_id, i.status from users u join institutions i on i.id = u.institution_id where u.is_active = true and i.status = 'active' and u.role in ('admin','super_admin','platform_admin') order by u.email limit 10\""
ADMIN_EMAIL=$($COMPOSE exec -T db-staging sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -Atc \"select u.email from users u join institutions i on i.id = u.institution_id where u.is_active = true and i.status = 'active' and u.role in ('admin','super_admin','platform_admin') order by (u.institution_id = 'mrcet') desc, u.email limit 1\"")
echo "probe user: $ADMIN_EMAIL"
if [ -z "$ADMIN_EMAIL" ]; then echo 'NO_ADMIN_USER'; exit 1; fi
$COMPOSE cp /tmp/mint_token.py api-staging:/tmp/mint_token.py >/dev/null 2>&1
CUSTOM=$($COMPOSE exec -T api-staging python /tmp/mint_token.py "$ADMIN_EMAIL" 2>/dev/null)
TOKEN=$(curl -sS -X POST "https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken?key=$KEY" \
  -H 'Content-Type: application/json' \
  -d "{\"token\":\"$CUSTOM\",\"returnSecureToken\":true}" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("idToken",""))')
if [ -z "$TOKEN" ]; then echo 'TOKEN_MINT_FAILED'; exit 1; fi
echo 'token minted (never printed)'

probe() {
  local label="$1" path="$2" code
  code=$(curl -sS -o /tmp/p.json -w "%{http_code}" -m 25 "$API$path" \
    -H 'Content-Type: application/json' -H "Authorization: Bearer $TOKEN")
  printf '%-18s %-56s %s  ' "$label" "$path" "$code"
  head -c 220 /tmp/p.json | tr -d '\n'; echo
}

echo '=== CORE AUTH ==='
probe auth-permissions /api/v1/auth/permissions
probe me-context /api/v1/me/context
probe platform-dashboard /api/v1/platform/dashboard
echo '=== EXAMINATION MANAGEMENT (Sumith) ==='
probe exam-templates /api/v1/exam-templates
probe exam-standard /api/v1/exam-templates/standard
probe examinations /api/v1/examinations
probe exam-papers /api/v1/exam-papers
probe exam-assignments /api/v1/exam-papers/assignments/mine
probe exam-review-ws /api/v1/exam-papers/review/workspace
probe exam-groups /api/v1/exam-papers/groups
probe exam-setup-cats /api/v1/exam-setup/categories
probe exam-setup-depts /api/v1/exam-setup/departments
probe exam-setup-prefs /api/v1/exam-setup/preferences
probe exam-setup-programs /api/v1/exam-setup/programs
probe exam-setup-sections /api/v1/exam-setup/sections
probe exam-setup-subjects /api/v1/exam-setup/subjects
echo '=== ID CARD / RFID (Sai Sathvik) ==='
probe idcard-cards /api/v1/id-cards/cards
probe idcard-config /api/v1/id-cards/config
probe idcard-features /api/v1/id-cards/features
probe idcard-templates /api/v1/id-cards/templates
probe idcard-published /api/v1/id-cards/templates/published
probe idcard-access-matrix /api/v1/id-cards/access/matrix
probe idcard-capabilities /api/v1/id-cards/access/capabilities
probe idcard-audit /api/v1/id-cards/audit
probe idcard-orders /api/v1/id-cards/orders
probe idcard-settings /api/v1/id-cards/settings
probe idcard-workflow /api/v1/id-cards/workflow
probe idcard-presets /api/v1/id-cards/workflow-presets
probe rfid-zones /api/v1/rfid/zones
probe rfid-readers /api/v1/rfid/readers
probe rfid-policies /api/v1/rfid/policies
probe rfid-cards /api/v1/rfid/cards
probe rfid-events /api/v1/rfid/events
echo '=== PLATFORM GOVERNANCE ==='
probe plat-templates /api/v1/platform/id-cards/templates
probe plat-features /api/v1/platform/id-cards/features
probe plat-admins /api/v1/platform/id-cards/admins
probe plat-access-admins /api/v1/platform/id-cards/access/admins
echo '=== PROBES DONE ==='
