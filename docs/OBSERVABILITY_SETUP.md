# IntelliAttend Observability & Telemetry Stack

This document details the configuration, usage, and architecture of the monitoring and telemetry infrastructure for the `IntelliAttend-Server` project. The stack provides absolute visibility into the backend's availability, latencies, logs, and distributed traces.

---

## 1. Architecture Overview

The observability stack consists of **five** primary Dockerized components running alongside the host machine's FastAPI backend:

### A. Metrics Pipeline (Prometheus + Grafana)
- **FastAPI backend** uses the `prometheus_client` library to expose an ASGI endpoint at `http://localhost:8000/metrics`.
- **Prometheus** scrapes exactly this endpoint (`localhost:8000`) every 15 seconds.
- **Grafana** retrieves historical metric datasets directly from Prometheus.

### B. Logging Pipeline (Promtail + Loki)
- **FastAPI backend** streams structured rotating logs via Python's standard `logging` library into `backend/logs/app.log`.
- **Promtail** is configured with volume mounts to read `/var/log/app/app.log`. It tags these logs with labels (e.g., `job="varlogs"`) and pushes them using chunking.
- **Loki** operates as the ingestor, securely indexing and maintaining the chunked structured logs.
- **Grafana** queries the Loki datasource via LogQL to instantly retrieve application errors or audit logs.

### C. Distributed Tracing Pipeline (OTel SDK + OTel Collector + Jaeger)
- **FastAPI backend** uses the OpenTelemetry Python SDK `FastAPIInstrumentor` to generate contextual traces for every incoming request.
- The `OTLP_ENDPOINT` environment variable directs the backend to send span payloads to **OTel Collector** listening at `http://localhost:4317` (gRPC).
- **OTel Collector** acts as the ingestion buffer, formats the payloads using the `otlp` exporter, and pushes to Jaeger natively across the bridge network.
- **Jaeger All-In-One** receives and stores the completed traces safely. The UI visualizes spans across different controller boundaries.

---

## 2. Component Configuration Details

All services are orchestrated via the singular `docker-compose.yml` situated in the `monitoring/` directory of the project root.

| Service | Port | Endpoint | Purpose |
|---------|------|----------|---------|
| **FastAPI Backend** | `8000` | `http://localhost:8000/metrics` | Exposes application Prometheus metrics |
| **Prometheus** | `9090` | `http://localhost:9090` | Time-series database |
| **Grafana** | `3000` | `http://localhost:3000` | Visualization Engine (Login: `admin` / `admin`) |
| **Loki** | `3100` | `http://localhost:3100` | Log Aggregation system |
| **Jaeger (UI)** | `16686`| `http://localhost:16686` | Distributed Tracing UI |
| **OTel Collector** | `4317` | `http://localhost:4317` | Backend ingestion proxy (Host network) |

### Networking
* `prometheus`, `grafana`, `loki`, and `promtail` utilize native `network_mode: "host"` to easily interact with the host boundary resources.
* `jaeger` and `otel-collector` utilize a dedicated docker **Bridge Network**. This actively isolates Jaeger's internal `.4317` receiver and allows `otel-collector` sole ownership of the machine's `4317` ingress port, dropping trace collisions natively.

---

## 3. Usage & Deployment Guide

### Spinning up the Stack
To initialize the telemetry environment, spin up the Docker Compose stack inside the monitoring directory:
```bash
cd monitoring/
docker-compose up -d
```
All dependencies, persistent volumes for databases (`prometheus_data`, `loki_data`, `grafana_data`), and configurations will be constructed automatically.

### Configuring Grafana
1. Navigate to **http://localhost:3000**
2. Login with valid credentials (`admin`:`admin`).
3. Add Data Sources explicitly:
   - **Prometheus**: URL = `http://localhost:9090`
   - **Loki**: URL = `http://localhost:3100`

### Instrumentation (Backend)
To guarantee your backend feeds data to the monitoring pipeline, verify `backend/.env` possesses the configuration:
```env
OTLP_ENDPOINT="http://localhost:4317"
```

---

## 4. Verification & Troubleshooting

### Fast Verification Checks
Run these cURL validations to certify components are functioning smoothly:
- **Backend Metrics Alive:** `curl -s http://localhost:8000/metrics | head -n 5`
- **Prometheus Alive:** `curl -s http://localhost:9090/-/healthy`
- **Loki Alive:** `curl -s http://localhost:3100/ready`
- **Jaeger Alive:** `curl -I http://localhost:16686/search`

### Common Solutions
1. **No Traces displaying in Jaeger Dashboard**:
   - Confirm backend `OTLP_ENDPOINT` is accurate. OpenTelemetry defaults to console printing if `.env` fails to mount. Restart standard `uvicorn` backend execution.
2. **Prometheus Target states Backend `DOWN`**:
   - Ensure the backend FastAPI server sits bound to `0.0.0.0` inside `main.py` allowing Docker network proxies to tunnel back to the host process correctly.
3. **No App.log tail metrics**:
   - `promtail-config.yml` requires direct root permissions or shared read bounds on `/var/log/app/app.log`. Verify your terminal execution context permits Promtail to index it.
