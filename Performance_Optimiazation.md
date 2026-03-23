📄 Performance Optimization Plan: Timetable Sync Service
Project: IntelliAttend Ecosystem
Status: High Priority / Defcon-1 Fix
Target Goal: Reduce API response time from ~1.8s (Warm) to < 100ms.

Executive Summary
Recent benchmarking scripts revealed critical latency bottlenecks in the /api/v1/faculty/sync endpoint, with average warm requests taking ~1.5 to 1.8 seconds, and cold starts exceeding 7 seconds. This latency threatens the 3.5-second TOTP cryptographic window for Smart Board QR attendance. This document outlines the four mandatory architectural phases to eliminate thread starvation and achieve sub-100ms response times.

Phase 1: Infrastructure & Auth Optimization (Backend)
Currently, every Firestore operation has a baseline overhead of ~500ms, and the system performs redundant fallback queries.

1.1 GCP Region Alignment
The Issue: A 500ms baseline database read indicates geographical latency. The Cloud Run/FastAPI instance is likely hosted in a different region than the Firestore database.

Action: Audit the Google Cloud Console. Ensure the FastAPI compute instances are deployed in the exact same region as the Firestore database (e.g., both in asia-south1).

1.2 Eliminate Sequential Fallbacks
The Issue: The profile fetch sequentially checks the faculty collection, and if it fails, checks the users collection, doubling the latency to ~1000ms.

Action: The /sync endpoint must inherently trust the JWT. Since the refactored Auth system writes "role": "faculty" into the token, the backend must strictly query the faculty collection. Remove the fallback logic entirely; if the ID is missing in the faculty collection, return a 404 Not Found.

Phase 2: Database Query Flattening (Backend)
The benchmarking logs flagged a critical UserWarning in schedule_service.py:340 regarding day_of_week.

2.1 Eradicate the N+1 Query Loop
The Issue: The backend is currently looping through days of the week and making separate network calls to Firestore for each day to build the Weekly Schedule.

Action: Refactor schedule_service.py. Execute a single Firestore query to pull all assigned sessions for the faculty_id.

Implementation:

Python
# Execute ONE network call
docs = db.collection("schedule").where("faculty_id", "==", fac_id).get()

# Group by day_of_week in memory (Python)
schedule_dict = {"Monday": [], "Tuesday": [], ...}
for doc in docs:
    data = doc.to_dict()
    schedule_dict[data["day_of_week"]].append(data)
Phase 3: The Caching Layer (Backend)
Firestore should not be queried for every app open. Timetables are highly static.

3.1 Implement Redis Cache-Aside
The Issue: Re-computing the timetable payload on every request wastes database reads and CPU cycles.

Action: Integrate a Redis instance (or in-memory cache).

Logic: 1. Check redis.get(f"timetable:{faculty_id}"). If it exists, return it instantly (expected time: ~5ms).
2. If missing, perform the optimized Firestore fetch (from Phase 2), cache the JSON result with a 12-hour TTL (Time-To-Live), and return to the client.

(Note: Cache invalidation for "Unexpected Classes" will be handled via the Admin mutation endpoints as outlined in the Dynamic Timetable Architecture doc).

Phase 4: Client-Side Optimization (Mobile - Kotlin)
The mobile application must protect the user interface from network-bound operations.

4.1 Non-Blocking Background Sync
The Issue: If the app waits for a synchronous HTTP response before rendering the dashboard, the user experiences a "frozen" screen or infinite spinner.

Action: Implement an Offline-First rendering strategy in Android.

Logic:

On app launch, immediately render the Home Dashboard using the locally cached timetable (Room/SQLite database).

Launch a background Coroutine/WorkManager task to hit the /api/v1/faculty/sync endpoint.

If the server returns a 200 OK with new data (or a cache hash mismatch), seamlessly update the Room database and silently refresh the UI state using StateFlow or LiveData without interrupting the user.

Success Metrics & QA Validation
Once these four phases are implemented, run the measure_sync_perf.py script again. The required acceptance criteria for PR merges are:

Warm Sync (Cache Hit): < 15ms

Warm Sync (Cache Miss, Firestore Fetch): < 150ms

Cold Start Initialization: < 3.0s



# 📄 Architecture Doc: Dynamic Timetable & Cache Invalidation

## 1. The Strategy: Cache-Aside with Targeted Eviction
We will use a standard Cache-Aside pattern using Redis, but the Admin Dashboard holds the "Kill Switch" for the cache.

**The Normal Flow (99% of the time):**
1. Faculty opens app ➡️ Requests `/api/v1/faculty/sync`.
2. Server checks Redis for key `timetable:FAC05`.
3. If it exists, return it (2ms).
4. If it doesn't, fetch from Firestore, group the data, save to Redis for 12 hours, and return it (100ms).

**The "Unexpected Class" Flow (The 1%):**
1. The HOD uses the Admin Web Dashboard to assign an ad-hoc class or substitution to Prof. Rao.
2. The Admin Dashboard sends a `POST /api/v1/admin/schedule/ad-hoc` request to the server.
3. The server writes the new class to the Firestore `schedule` collection.
4. **The Critical Step:** Before returning a success message to the Admin, the server explicitly deletes Prof. Rao's cached timetable from Redis: `redis.delete("timetable:FAC05")`.

*Result:* The very next time Prof. Rao opens his app, the server will see the cache is empty, fetch the fresh data from Firestore (including the new class), and build a new 12-hour cache.

---

## 2. The Silent Sync Protocol (FCM)
Relying on the professor to manually "pull-to-refresh" is dangerous. The mobile app needs to know the schedule changed *before* he even looks at his phone. 

We achieve this using **Firebase Cloud Messaging (FCM) Data Messages**.

**The Logic:**
Right after the server deletes the Redis cache (Step 4 above), it fires a silent, background data payload to the specific Faculty member's phone.

**The FCM JSON Payload (Sent by Server):**
```json
{
  "message": {
    "token": "prof_rao_device_fcm_token",
    "data": {
      "action": "INVALIDATE_LOCAL_DB",
      "target": "timetable",
      "message": "You have been assigned a new class."
    }
  }
}
```

**The Mobile Action (Kotlin/Android):**
1. The Kotlin app's `FirebaseMessagingService` receives this payload in the background. (It does not show a visible notification to the user yet).
2. The app reads `"action": "INVALIDATE_LOCAL_DB"`.
3. The app silently wakes up, hits the `/api/v1/faculty/sync` endpoint in the background.
4. Because the server cache was just cleared, the app receives the fresh timetable.
5. *Optional Polish:* The mobile app then triggers a local Android notification: *"Schedule Update: You have a new substitution class at 1:00 PM."*

---

## 3. Implementation Blueprint (The Code Requirements)

To make this a reality, here is the exact checklist for the backend and frontend teams.

### Backend (FastAPI) Requirements
* **Redis Integration:** Spin up a Redis instance (Memorystore on GCP or a standard Redis container) and connect it to FastAPI.
* **Sync Endpoint Update:** Wrap the logic in `/api/v1/faculty/sync` to check Redis first. 
* **Admin Mutation Endpoints:** Any endpoint that *alters* a faculty schedule (`POST`, `PUT`, `DELETE` or `PATCH` on a schedule/cohort) MUST include the cache invalidation command: `await redis.delete(f"timetable:{faculty_id}")`.
* **FCM Service:** Create a utility function `send_silent_sync_ping(faculty_id)` that grabs their device token from Firestore and fires the FCM data message.

### Mobile (Kotlin) Requirements
* **FCM Setup:** Integrate the Firebase SDK and ensure the device FCM token is sent to the backend during the `POST /login` flow.
* **Background Receiver:** Implement `onMessageReceived` in Kotlin to intercept `data` payloads.
* **Worker Thread:** When the `INVALIDATE_LOCAL_DB` flag is received, launch an Android `WorkManager` task to hit the sync endpoint, update the local SQLite/Room database, and refresh the UI state if the app happens to be open.
