# Graceful Degradation & Fallback Behaviors

This document outlines how the IntelliAttend Server maintains operational stability when dependent services (Redis, PostgreSQL, Google APIs) experience failures or latency.

## 1. Redis Failures (Caching & Queueing)

Redis is used for "Fast Path" validation and the Attendance Commit Queue.

| Scenario | Component | Fallback Behavior | Impact |
|----------|-----------|-------------------|--------|
| Redis Unavailable | QR Token Validation | **Slow Path Fallback:** Service automatically queries PostgreSQL for the session secret. | Increased latency (+100-300ms) for QR validation. |
| Redis Unavailable | Attendance Commit | **Direct Execution:** Payload is processed immediately in-process instead of being queued. | Potential for request timeout if PostgreSQL is also slow; loss of guaranteed retry if the process crashes during execution. |
| Redis Unavailable | Rate Limiting | **Fail-Open:** Rate limits are not enforced. | System vulnerable to brute-force or DoS during Redis outage. |
| Redis Cache Miss | User Profiles | **DB Fetch:** Service queries PostgreSQL and re-populates the cache. | Minor latency increase for one request. |

## 2. External API Failures

| Scenario | Component | Fallback Behavior | Impact |
|----------|-----------|-------------------|--------|
| Play Integrity API Error | Security Validation | **Fail-Open:** If the Google API returns an error or quota is exceeded, the device is assumed valid but flagged for manual audit. | Temporary risk of rooted/emulator devices passing validation. |
| SMTP (Email) Down | OTP / Alerts | **Log Only:** The PIN is written to server logs but the email delivery fails. | Students cannot complete registration unless an admin provides the PIN manually from logs. |
| FCM (Push) Down | Silent Sync Pings | **Silent Failure:** The notification is logged as failed. | Mobile apps may show slightly stale data until their next background sync or manual refresh. |

## 3. Database (PostgreSQL) Failures

| Scenario | Component | Fallback Behavior | Impact |
|----------|-----------|-------------------|--------|
| PostgreSQL Read Error | All Services | **HTTP 500:** Most services require PostgreSQL to function. | Service Unavailable. |
| PostgreSQL Write Error | Attendance | **Commit Queue Retry:** If the Commit Queue worker fails to write to PostgreSQL, it retries with exponential backoff (5s, 15s, 45s) before moving to the Dead Letter Queue (DLQ). | Attendance recorded with delay. |

## 4. Observability Failures

| Scenario | Component | Fallback Behavior | Impact |
|----------|-----------|-------------------|--------|
| OTLP Collector Down | Tracing/Metrics | **No-Op:** The OpenTelemetry SDK drops spans/metrics if the collector is unreachable. | Loss of visibility during the outage. Application performance is unaffected. |
