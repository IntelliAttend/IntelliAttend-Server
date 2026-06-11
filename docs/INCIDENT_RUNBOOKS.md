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

    ### Option A: Rollback to the tagged `stable` revision (recommended)
    ```bash
    gcloud run services update-traffic intelliattend-backend \
      --region asia-south1 \
      --to-revisions=intelliattend-backend-stable=100
    ```

    ### Option B: Rollback to a specific previous revision
    ```bash
    # List recent revisions to find the one to rollback to
    gcloud run revisions list --service intelliattend-backend --region asia-south1

    # Rollback to a specific revision
    gcloud run services update-traffic intelliattend-backend \
      --region asia-south1 \
      --to-revisions=intelliattend-backend-REVISION_ID=100
    ```

    ### Option C: Rollback via Cloud Build
    ```bash
    # Re-deploy the previous known-good image
    gcloud run deploy intelliattend-backend \
      --image=asia-south1-docker.pkg.dev/$PROJECT_ID/intelliattend-repo/intelliattend-api:PREVIOUS_GOOD_SHA \
      --region asia-south1
    ```

5.  **Verify rollback succeeded:** Check that error rates return to baseline (monitor Prometheus for 2-3 minutes).
6.  **Post-mortem:** After the incident is resolved, identify the root cause and add a regression test before re-deploying.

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
