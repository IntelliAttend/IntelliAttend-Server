# Incident Response Runbooks

Step-by-step procedures for responding to Prometheus alerts.

---

## 1. Alert: `BackendServiceDown`
**Severity:** 🔴 Critical
**Action:**
1.  **Check Cloud Run Status:**
    ```bash
    gcloud run services describe intelliattend-backend --region us-central1
    ```
2.  **Inspect Logs:** Look for crashes or memory exhaustion (OOM).
    ```bash
    gcloud logging read "resource.type=cloud_run_revision AND severity>=ERROR" --limit 50
    ```
3.  **Check Dependency Connectivity:** Ensure Redis and Firestore are reachable.
4.  **Redeploy:** If service is hung, trigger a redeploy of the latest image.

---

## 2. Alert: `HighErrorRate` / `ErrorBudgetFastBurn`
**Severity:** 🔴 Critical
**Action:**
1.  **Isolate the Route:** Identify which API endpoint is failing (check Prometheus labels or Logs).
2.  **Analyze Error Code:** Filter logs for `status_code=500` and look for trace IDs.
3.  **Check Firestore Quota:** Ensure we haven't hit Firestore read/write limits.
4.  **Rollback:** If a recent deployment caused the spike, rollback immediately:
    ```bash
    gcloud run services update-traffic intelliattend-backend --to-revisions [PREVIOUS_REVISION]=100
    ```

---

## 3. Alert: `HighApiLatency`
**Severity:** 🟠 Warning
**Action:**
1.  **Check Redis Latency:** High latency often indicates Redis is down, causing a fallback to the "Slow Path" (Firestore).
2.  **Database Profiling:** Check Firestore Dashboard for slow queries or missing indexes.
3.  **Scale Up:** If traffic has spiked, increase minimum instances for Cloud Run:
    ```bash
    gcloud run services update intelliattend-backend --min-instances 5
    ```

---

## 4. Alert: `HighCpuUsage`
**Severity:** 🟠 Warning
**Action:**
1.  **Check Background Tasks:** Inspect `CommitQueueService` and `BatchWriter` flush logs.
2.  **Memory Leak Audit:** Check if CPU usage correlates with a gradual increase in memory.
3.  **Horizontal Scaling:** Cloud Run scales automatically, but high CPU per instance might require more concurrency or better resource limits.

---

## 5. Alert: `LowDiskSpace`
**Severity:** 🔴 Critical
**Action:**
1.  **Temporary cleanup:** (Note: Cloud Run uses an in-memory ephemeral disk).
2.  **Inspect `/tmp` usage:** Ensure code isn't leaking temporary files.
3.  **Increase Memory:** Cloud Run disk space is tied to memory allocation. Increase memory limit:
    ```bash
    gcloud run services update intelliattend-backend --memory 2Gi
    ```
