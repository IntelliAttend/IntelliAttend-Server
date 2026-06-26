# Notification System — Document Index

## Ownership Matrix

| Document | Owner | Auditor | Criticality |
|---|---|---|---|
| 00_OVERVIEW.md | Tech Lead | All Teams | Navigation |
| 01_ARCHITECTURE.md | Server Team | All Teams | Source of Truth |
| 02_STATE_MACHINE.md | Server Team | All Teams | Contract |
| 03_EVENT_CONTRACT.md | Server Team | All Teams | Contract |
| 04_API_SPECIFICATION.md | Server Team | Client Teams | Contract |
| 05_SERVER_IMPLEMENTATION.md | Server Team | — | Internal |
| 06_STUDENT_CLIENT_SPEC.md | Student Team | Server Team | Contract |
| 07_FACULTY_CLIENT_SPEC.md | Faculty Team | Server Team | Contract |
| 08_SMARTBOARD_CLIENT_SPEC.md | SmartBoard Team | Server Team | Contract |
| 09_FAILURE_RECOVERY.md | All Teams | QA | Runbook |
| 10_TEST_SCENARIOS.md | QA | All Teams | Verification |
| 11_OPERATIONS_RUNBOOK.md | Ops | Tech Lead | Runbook |

## Quick Reference

- **Broadcast notifications** use `NotificationMaster` + `FanOut` pipeline (P1/P2 get FCM)
- **Operational notifications** use `StoredNotification` + WS only (no `NotificationMaster`)
- **Dedup key** = `event_id` — client caches last 1000 IDs for 24h
- **Idempotency key** = `attendance_notif:{user}:{session}:{status}` — 24h TTL
- **Rate limit** = 10 notification creates per minute per admin
- **Tenant isolation** = every query filters by `institution_id`

## Legend For All Docs

| Symbol | Meaning |
|---|---|
| ✅ | Guaranteed |
| ⚠️ | Best effort / degraded |
| ❌ | Must never happen |
| 🔄 | Retry available |
