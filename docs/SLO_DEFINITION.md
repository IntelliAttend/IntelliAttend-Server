# Service Level Objectives (SLOs) - v1.0

This document defines the reliability targets for the IntelliAttend Server.

## 1. Availability SLO
*   **Target:** 99.5% per month.
*   **Definition:** Percentage of successful (non-5xx) requests over total requests.
*   **Indicator (SLI):** `sum(rate(http_requests_total{status_code!~"5.."}[30d])) / sum(rate(http_requests_total[30d]))`

## 2. Latency SLO
*   **Target:** P95 latency < 500ms.
*   **Definition:** 95% of all HTTP requests should be processed in less than 500ms.
*   **Indicator (SLI):** `histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[5m])) by (le))`

## 3. Error Rate SLO
*   **Target:** < 1% per hour.
*   **Definition:** Percentage of 5xx errors should be less than 1% of total traffic.
*   **Indicator (SLI):** `sum(rate(http_requests_total{status_code=~"5.."}[1h])) / sum(rate(http_requests_total[1h]))`

---

## 4. Error Budgets & Burn Rates

Based on the 99.5% Availability SLO, the monthly error budget is **0.5%**.

| Alert Type | Threshold | Lookback Window | Severity |
|------------|-----------|-----------------|----------|
| Fast Burn  | 10x Burn Rate | 1h             | Critical |
| Slow Burn  | 3x Burn Rate  | 6h             | Warning  |

**Alerting Policy:**
*   **Critical:** Immediate page/notification to on-call engineer.
*   **Warning:** Notification to Slack/Email for investigation during business hours.
