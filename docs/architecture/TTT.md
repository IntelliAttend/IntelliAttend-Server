
T-3: SmartBoard Preflight
SmartBoard                          Server
   │    GET /api/v1/board/preflight?slot_id=xxx    │
   │───────────────────────────────────────────────>│
   │                                                 │  Derives deterministic session_id
   │                                                 │  Checks Redis precreated:{id}
   │                                                 │  Checks Firestore sessions/{id}
   │    { "status": "ready",                         │
   │      "session_id": "a1b2c3..." }                │
   │<───────────────────────────────────────────────│
- Returns only session_id — no secret, no websocket URL
- SmartBoard now knows the session_id for the upcoming class

So in this phase, instead of just giving the session ID, let's give some important things like Roster account faculty details number of people in the class. Nothing but roster count., subject, name session ID server time, and best possible metadata you need to suggest me that OK you need to ask me the questions and let's place the best possible things here because the server will have very valuable of three minutes here so anything can be done here we can add VHS like whether the class is scheduled class regular one or it adhoc it was assigned for a other faculty because the faculty was absent. Something like that status

















T-0: Faculty Presses Start
Faculty Phone                       Server
   │    POST /api/v1/faculty/start_session          │
   │───────────────────────────────────────────────>│
   │                                                 │  IgnitionService.request_ignition():
   │                                                 │    • Creates OTP (6 digits)
   │                                                 │    • Creates session_secret_half1
   │                                                 │    • Stores atomically in Redis (180s TTL)
   │                                                 │    • Fires _instant_activation() async
   │    { "otp": "483921",                           │
   │      "session_id": "a1b2c3...",                 │
   │      "expires_at": "...",                       │
   │      "seconds_remaining": 180 }                 │
   │<───────────────────────────────────────────────│













Faculty sees OTP on phone → types it on SmartBoard.
OTP Verify: SmartBoard Sends OTP → Gets Credentials
SmartBoard                          Server
   │    POST /api/v1/board/session/initiate         │
   │    { "otp": "483921" }                         │
   │───────────────────────────────────────────────>│
   │                                                 │  IgnitionService.activate_session():
   │                                                 │    1. Looks up OTP in Redis index
   │                                                 │    2. Verifies OTP match + board_id
   │                                                 │    3. Deletes one-time-use keys
   │                                                 │    4. Marks status=ACTIVE in Firestore
   │                                                 │    5. Publishes session_activated to Redis
   │                                                 │    6. Broadcasts otp_verified via WebSocket
   │                                                 │    7. Generates access_token (JWT, 4h)
   │                                                 │    8. Builds websocket_url
   │    { "status": "success",                      │
   │      "session_id": "a1b2c3...",                │
   │      "session_secret_half1": "22-char...",      │  ← for QR HMAC
   │      "access_token": "<jwt>",                   │  ← for WebSocket auth
   │      "websocket_url": "ws://host/ws/board      │
   │        ?session_id=a1b2c3&token=<jwt>",         │  ← for WebSocket connect
   │      "websocket_protocol": "v3.1",             │
   │      "server_timestamp_ms": 1778666400000,      │
   │      "course_name": "DS",                      │
   │      "faculty_name": "Dr. Smith",              │
   │      "roster_count": 60,                       │
   │      "context_ids": {...} }                    │
   │<───────────────────────────────────────────────│






At this point the SmartBoard shows the seat grid — already-marked students show as present.
During Class: Real-Time Events
All events flow through the session_{id} room via manager.broadcast_to_room():
┌─────────────────────────────────────────────────────┐
│  Room: session_a1b2c3                                │
│                                                      │
│  SmartBoard (ws)       Faculty Phone (ws)            │
│  ┌──────────┐          ┌──────────────┐              │
│  │  WS conn │◄────────►│  WS conn     │              │
│  └──────────┘    Pub    └──────────────┘              │
│       │          /Sub          │                      │
│       │         Redis           │                     │
│       │      backplane          │                     │
│       │         │               │                     │
│  ┌────▼─────────▼───────────────▼────┐               │
│  │      Cloud Run Instances          │               │
│  │  (all subscribe to ws:room:*)     │               │
│  └───────────────────────────────────┘               │
└─────────────────────────────────────────────────────┘
Event	When	Payload
otp_verified	OTP verified ✓	{"type":"otp_verified","session_id":"...","status":"active"}
session_activated	Session → ACTIVE	{"type":"session_activated","session_id":"...","status":"active"}
ATTENDANCE_MARKED	Student scans QR	{"type":"ATTENDANCE_MARKED","roll_number":"...","student_name":"...","grid_index":...,"total_present":N}
ATTENDANCE_MARKED	Faculty manual mark	Same shape, marked_by: "manual_faculty"
heartbeat	Every 30s (server→client)	{"type":"heartbeat","ts":"..."}
ping / pong	Client keep-alive	{"type":"ping"} → {"type":"pong"}
The Redis backplane (websocket_manager.py:212) ensures all Cloud Run instances receive every event — even if the connected socket lives on a different instance.





End of Class: Session Termination
SmartBoard                          Server
   │    POST /api/v1/board/session/terminate        │
   │    { "session_id": "a1b2c3..." }               │
   │───────────────────────────────────────────────>│
   │                                                 │  SessionService.end_session():
   │                                                 │    1. ActiveSessionsService.end_active_session()
   │                                                 │       → deletes Redis keys
   │                                                 │       → marks Firestore as terminal
   │                                                 │       → archives to sessions collection
   │                                                 │    2. Reconciles orphaned pending scans
   │    {"success":true,"message":"Session ended"}   │
   │<───────────────────────────────────────────────│
   │                                                 │
   │    WS disconnect                                │
   │════════════════════════════════════════════════X│
   │                                                 │  ConnectionManager.disconnect()
   │                                                 │  removes from room + active_sockets
No explicit "session_ended" WebSocket broadcast currently exists — the SmartBoard detects the session end via the REST response and closes its WebSocket connection. The ConnectionManager.heartbeat() background task (30s interval) prunes any stale sockets that weren't cleanly disconnected.