# Disaster Recovery (DR) Plan

This document outlines the procedures for recovering the IntelliAttend Server from catastrophic failures.

## 1. Objectives
*   **Recovery Point Objective (RPO):** 1 hour (Maximum data loss allowed).
*   **Recovery Time Objective (RTO):** 30 minutes (Maximum time to restore service).

## 2. Firestore Recovery (Data Corruption / Loss)

### Scenario: Accidental Data Deletion or Corruption
1.  **Stop Traffic:** If corruption is ongoing, deploy a "Maintenance Mode" version of the backend to stop writes.
2.  **Identify Latest Backup:** Backups are automated via Cloud Scheduler and stored in `gs://intelliattend-backups/`.
3.  **Restore via gcloud:**
    ```bash
    gcloud firestore import gs://intelliattend-backups/[BACKUP_ID]
    ```
4.  **Verify Integrity:** Run the audit script `backend/scripts/audit_registration_data.py` to check for inconsistencies.

## 3. Redis Rebuild (Cache / Queue Loss)

### Scenario: Redis Instance Failure or Data Loss
1.  **Check Persistence:** If Redis was using AOF/RDB, it may recover automatically on restart.
2.  **Manual Rebuild:**
    *   Redis is primarily used as a cache. If lost, the "Slow Path" (Firestore) will handle requests, but with higher latency.
    *   **Dead Letter Queue (DLQ):** If Redis list `attendance_failed_commits` is lost, check server logs for `🚨 DLQ WRITE FAILED` to identify lost payloads.
3.  **Warm up Cache:**
    *   The cache will re-populate naturally as users log in.
    *   **Manual hydration available:** Run `WarmingService.execute_golden_hour_hydration()` to pre-populate Redis with timetable data. This runs automatically via APScheduler cron at 8:30 AM IST daily.
    *   Monitor Firestore load during the first 10 minutes of recovery if automatic hydration hasn't triggered yet.

## 4. Full-Stack Restore Procedure

In the event of a total GCP Region failure (extreme case):
1.  **Switch Region:** Update Terraform/Infrastructure configs to point to a secondary region (e.g., `us-east1`).
2.  **Deploy Infrastructure:** Run `terraform apply` in the new region.
3.  **Deploy Code:**
    ```bash
    gcloud run deploy intelliattend-backend --region [NEW_REGION] ...
    ```
4.  **DNS Update:** Update the global load balancer or DNS records to point to the new region's ingress.

## 5. Contact List
*   **Primary SRE:** [Engineer Name]
*   **GCP Support:** [Support ID]
*   **Firebase Support:** [Support Link]
