# Engineering Decision Log

**Date:** July 22, 2026
**Auditor:** Engineering Validation Program (EVP) — Stage 1
**Purpose:** Why each technology and architectural choice was made, what alternatives were considered, and what risks were accepted.

---

## Decision #1: Redis for Session Cache

| Property | Value |
|---|---|
| **Decision** | Use Redis as the acceleration layer for session metadata and token validation |
| **Why** | QR scan requires <5ms validation; PostgreSQL query takes ~50ms; Redis provides sub-millisecond reads |
| **Alternative** | PostgreSQL-only (no Redis) — simpler but 10x slower for hot path |
| **Risk** | Redis restart loses all cached sessions; system degrades to PG-only |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Complexity + operational overhead vs. 10x performance improvement on attendance hot path |

---

## Decision #2: WebSocket over SSE

| Property | Value |
|---|---|
| **Decision** | Use WebSocket for real-time bidirectional communication |
| **Why** | SmartBoard needs to send attendance updates (bidirectional); SSE is server→client only |
| **Alternative** | SSE + HTTP POST for board→server (more RESTful but higher latency) |
| **Risk** | WebSocket connection management complexity; room-based routing |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Simplicity of SSE vs. real-time bidirectionality of WebSocket |

---

## Decision #3: PostgreSQL over MongoDB

| Property | Value |
|---|---|
| **Decision** | Use PostgreSQL as the primary database |
| **Why** | ACID transactions; relational data model (students→sections→courses→faculty); unique constraints for attendance |
| **Alternative** | MongoDB — flexible schema but no ACID, no JOINs, weaker consistency |
| **Risk** | Schema migrations required; less flexible for rapid prototyping |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Schema rigidity vs. data integrity and relational queries |

---

## Decision #4: OTP for Board Authentication

| Property | Value |
|---|---|
| **Decision** | Use 6-digit OTP for SmartBoard ignition (faculty enters OTP on board) |
| **Why** | SmartBoard has no keyboard; simple numeric entry; familiar pattern (like hotel check-in) |
| **Alternative** | QR-only (no OTP) — but board needs to prove physical presence |
| **Risk** | OTP can be shared verbally; no hardware binding at OTP stage |
| **Date** | 2025 |
| **Owner** | Product Team |
| **Tradeoff** | Security (hardware binding) vs. usability (simple OTP entry) |

---

## Decision #5: BookMyShow Grid UI

| Property | Value |
|---|---|
| **Decision** | Use a grid/card-based UI for attendance (like BookMyShow seat selection) |
| **Why** | Familiar pattern for Indian users; faculty can visually identify and tap students; color-coded present/absent |
| **Alternative** | List view — more data-dense but less visual; harder to tap on large screens |
| **Risk** | Requires larger screen (SmartBoard); may not work well on small mobile screens |
| **Date** | 2025 |
| **Owner** | Product Team |
| **Tradeoff** | Visual clarity vs. information density |

---

## Decision #6: Faculty-First MVP

| Property | Value |
|---|---|
| **Decision** | Build faculty flow first; students are passive participants (scan QR) |
| **Why** | Faculty controls the session; students just scan; faculty needs the most complex UI |
| **Alternative** | Student-first — students initiate attendance; faculty approves (more complex) |
| **Risk** | Student app has fewer features; may feel incomplete |
| **Date** | 2025 |
| **Owner** | Product Team |
| **Tradeoff** | Feature completeness vs. time-to-market for pilot |

---

## Decision #7: Docker on Host (not Kubernetes)

| Property | Value |
|---|---|
| **Decision** | Deploy backend in Docker container on a single DigitalOcean droplet |
| **Why** | Simple deployment; low cost; single-server is sufficient for college pilot (10 boards, 50 faculty) |
| **Alternative** | Kubernetes — auto-scaling, self-healing, but 10x cost and complexity |
| **Risk** | Single point of failure; no auto-scaling; manual failover |
| **Date** | 2025 |
| **Owner** | Infra Team |
| **Tradeoff** | Operational simplicity vs. high availability |

---

## Decision #8: Firebase Auth

| Property | Value |
|---|---|
| **Decision** | Use Firebase Authentication for user login (phone OTP, email/password) |
| **Why** | Quick setup; phone auth for students; JWT tokens for API; push notifications via FCM |
| **Alternative** | Custom auth (Django auth, Auth0) — more control but more development time |
| **Risk** | Vendor lock-in; cost at scale; Firebase project configuration complexity |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Development speed vs. vendor independence |

---

## Decision #9: Uvicorn 4 Workers

| Property | Value |
|---|---|
| **Decision** | Run FastAPI with 4 uvicorn workers |
| **Why** | Handle concurrent requests from multiple boards and faculty; leverage multiple CPU cores |
| **Alternative** | Single worker — simpler but can't handle concurrent load |
| **Risk** | 4x memory usage; each worker has own in-memory state (WS rooms, L1 cache) |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Memory usage vs. concurrent request handling |

---

## Decision #10: Background Commit for QR Scans

| Property | Value |
|---|---|
| **Decision** | Return 200 OK immediately on QR scan; commit attendance to DB in background |
| **Why** | QR scan must feel instant (<200ms); DB write takes ~50ms; background commit eliminates perceived latency |
| **Alternative** | Synchronous commit — simpler but 200ms+ latency per scan |
| **Risk** | TOCTOU window (~50ms-5s) where session could end between 200 OK and commit |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Perceived performance vs. absolute consistency (mitigated by TOCTOU guards) |

---

## Decision #11: L1 In-Memory Cache with PubSub Invalidation

| Property | Value |
|---|---|
| **Decision** | Add 15-second in-memory cache for session:{id} HSET reads, with Redis PubSub invalidation on session end |
| **Why** | 60-student class = 60 identical HGETALL calls; L1 cache eliminates 59 redundant Redis reads |
| **Alternative** | Redis-only (no L1) — simpler but 60x more Redis traffic per scan wave |
| **Risk** | Stale data window (15s); multi-worker inconsistency (mitigated by PubSub) |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Complexity vs. 60x reduction in Redis traffic during scan waves |

---

## Decision #12: Board Attendance Queue (Redis LIST)

| Property | Value |
|---|---|
| **Decision** | Queue board scans in Redis LIST; worker drains asynchronously |
| **Why** | Board scan hot path must not block on DB writes; queue decouples scan from persistence |
| **Alternative** | Synchronous DB write on board tap — simpler but blocks board UI |
| **Risk** | Worker failure loses queued items; no TTL on queue (unbounded growth) |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Hot-path latency vs. persistence reliability |

---

## Decision #13: Session Sweeper as Background Task

| Property | Value |
|---|---|
| **Decision** | Run session sweeper as asyncio background task (not external cron) |
| **Why** | Simple deployment; no external dependencies; runs within the FastAPI process |
| **Alternative** | External cron job (systemd timer, Kubernetes CronJob) — more reliable but more ops overhead |
| **Risk** | Task dies if process crashes; no distributed locking (mitigated by Redis lock) |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Operational simplicity vs. task reliability |

---

## Decision #14: Host Network Mode for Docker

| Property | Value |
|---|---|
| **Decision** | Docker container runs with `network_mode: host` |
| **Why** | Access PostgreSQL and Redis on localhost directly; no Docker networking overhead |
| **Alternative** | Docker bridge network with port mapping — more isolated but more config |
| **Risk** | Container has full network access; port conflicts possible |
| **Date** | 2025 |
| **Owner** | Infra Team |
| **Tradeoff** | Network isolation vs. deployment simplicity |

---

## Decision #15: Sentry for Error Tracking

| Property | Value |
|---|---|
| **Decision** | Use Sentry for error tracking and performance monitoring |
| **Why** | Real-time error alerts; stack traces; performance insights; free tier sufficient |
| **Alternative** | Custom logging + Grafana — more control but more setup |
| **Risk** | Vendor dependency; data privacy (sends stack traces to Sentry) |
| **Date** | 2025 |
| **Owner** | Backend Team |
| **Tradeoff** | Third-party dependency vs. rapid error visibility |

---

## Summary: Technology Stack Rationale

| Layer | Choice | Rationale |
|---|---|---|
| **API Framework** | FastAPI | Async support; automatic OpenAPI docs; Pydantic validation |
| **Database** | PostgreSQL | ACID; relational model; unique constraints for attendance |
| **Cache** | Redis | Sub-millisecond reads; PubSub for WS backplane; atomic counters |
| **Auth** | Firebase | Quick setup; phone OTP; JWT; push notifications |
| **Real-time** | WebSocket | Bidirectional; room-based routing; board sends attendance |
| **Deployment** | Docker | Simple; single-server; low cost for pilot |
| **Monitoring** | Grafana + Prometheus | Industry standard; free; rich dashboards |
| **Error Tracking** | Sentry | Real-time alerts; stack traces; performance |
| **SmartBoard** | Flutter | Cross-platform (Windows, macOS, web); rich UI |
| **Mobile** | React Native | Cross-platform (Android, iOS); code sharing |
| **Admin Dashboard** | React + Vite | Modern SPA; fast builds; Cloudflare Pages |
