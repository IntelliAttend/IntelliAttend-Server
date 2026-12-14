echo '=== HOST ==='
hostname
date -u
uptime
echo '=== COMPOSE PS ==='
cd /opt/intelliattend-staging
docker compose -f docker-compose.staging.yml --env-file backend/.env.staging ps
echo '=== API CONTAINER ==='
docker inspect --format 'status={{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{end}} restarts={{.RestartCount}} started={{.State.StartedAt}} image={{.Config.Image}}' intelliattend-api-staging
echo '=== DB ALEMBIC VERSION ==='
docker compose -f docker-compose.staging.yml --env-file backend/.env.staging exec -T db-staging sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -Atc \"select version_num from alembic_version\""
echo '=== EXAM TABLES + ROW COUNTS ==='
docker compose -f docker-compose.staging.yml --env-file backend/.env.staging exec -T db-staging sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -c \"select relname, n_live_tup from pg_stat_user_tables where relname like 'exam%' or relname in ('examinations','exam_templates') order by relname\""
echo '=== ID CARD / RFID TABLES + ROW COUNTS ==='
docker compose -f docker-compose.staging.yml --env-file backend/.env.staging exec -T db-staging sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -c \"select relname, n_live_tup from pg_stat_user_tables where relname like 'id_card%' or relname like 'rfid%' or relname like 'idcard%' order by relname\""
echo '=== STAGING USER EMAILS (for token mint) ==='
docker compose -f docker-compose.staging.yml --env-file backend/.env.staging exec -T db-staging sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -Atc \"select email||' '||coalesce(role,'')||' '||coalesce(institution_id,'') from users where is_active = true order by email limit 25\""
echo '=== EXAM MODULE FILES ==='
ls /opt/intelliattend-staging/backend/app/modules/exam_management/
echo '=== ID CARD MODULE FILES ==='
ls /opt/intelliattend-staging/backend/app/modules/id_cards/ | head -20
echo '=== RECENT API ERRORS (2h) ==='
docker compose -f docker-compose.staging.yml --env-file backend/.env.staging logs --since 2h api-staging 2>&1 | grep -iE 'traceback|exception|ERROR -' | grep -v -i 'span' | tail -20
echo '=== INVENTORY DONE ==='
