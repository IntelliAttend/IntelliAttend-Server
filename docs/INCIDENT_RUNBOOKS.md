# Incident Response Runbooks

Step-by-step procedures for responding to alerts on the Linux PC Docker production stack.

---

## 1. Alert: `BackendServiceDown`

**Severity:**  Critical

**Action:**

1. **Check container status:**
   ```bash
   docker compose -f docker-compose.prod.yml ps
   ```

2. **Inspect logs** for crashes or OOM:
   ```bash
   docker compose -f docker-compose.prod.yml logs --tail 100 spatial-auth-backend
   ```

3. **Check dependency connectivity:**
   ```bash
   docker exec redis-cache-prod redis-cli ping           # should return PONG
   ```

4. **Restart the service:**
   ```bash
   docker compose -f docker-compose.prod.yml restart spatial-auth-backend
   ```

5. **If restart fails:** rebuild and restart:
   ```bash
   docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
   ```

---

## 2. Alert: `HighErrorRate` / `ErrorBudgetFastBurn`

**Severity:**  Critical

**Action:**

1. **Isolate the failing route:** Check Prometheus labels or container logs for pattern.

2. **Analyze error details:**
   ```bash
   docker compose -f docker-compose.prod.yml logs --tail 200 spatial-auth-backend | grep "ERROR"
   ```

3. **Rollback if recent deploy caused the spike:**
   ```bash
   git log --oneline -5
   git checkout <previous-stable-sha>
   docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
   ```

4. **Verify rollback:** Check error rates return to baseline in Grafana (monitor for 2-3 minutes).

5. **Post-mortem:** After resolution, identify root cause and add regression test before re-deploying.

---

## 3. Alert: `HighApiLatency`

**Severity:**  Warning

**Action:**

1. **Check Redis latency:**
   ```bash
   docker exec redis-cache-prod redis-cli --latency -h redis-cache -p 6379
   ```
   High latency often means Redis is overloaded or disk-heavy (AOF on HDD).

2. **Check PostgreSQL slow queries:**
   ```bash
   docker exec postgres-db psql -U intelliattend -c "SELECT * FROM pg_stat_activity WHERE state = 'active' AND now() - query_start > interval '1 second';"
   ```

3. **If Disk I/O is the bottleneck** (HDD): Consider disabling Redis AOF:
   ```bash
   docker exec redis-cache-prod redis-cli CONFIG SET appendonly no
   ```
   (Loses crash-recovery but eliminates fsync stalls.)

4. **Scale workers:** Ensure `docker-compose.prod.yml` uses `--workers 4` in the uvicorn command.

---

## 4. Alert: `HighCpuUsage`

**Severity:**  Warning

**Action:**

1. **Check background tasks:**
   ```bash
   docker compose -f docker-compose.prod.yml logs --tail 50 spatial-auth-backend | grep -i "warming\|commit\|batch"
   ```

2. **Check if Redis warming job is running:** The daily 8:30 AM IST hydration spikes CPU for ~30 seconds.

3. **Profile slow endpoints:** Check `/metrics` endpoint for request latency histograms.

4. **Consider reducing workers** if CPU is consistently >80%:
   ```yaml
   # In docker-compose.prod.yml
   command: uvicorn main:app --host 0.0.0.0 --port 8000 --workers 2
   ```

---

## 5. Alert: `LowDiskSpace`

**Severity:**  Critical

**Action:**

1. **Check disk usage:**
   ```bash
   df -h /
   du -sh /var/lib/docker
   ```

2. **Docker cleanup:**
   ```bash
   docker system prune -af    # removes unused containers, images, networks
   docker builder prune -af   # removes build cache
   ```

3. **Check Loki logs:**
   ```bash
   du -sh /var/lib/docker/volumes/*loki*
   ```

4. **If Loki is consuming too much:** Configure retention in Loki config (default 7 days is usually safe).

5. **Monitor:** Setup a cron job or alert in Grafana for disk usage >80%.
