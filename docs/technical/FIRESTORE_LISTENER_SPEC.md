# Firestore Listener Implementation Plans

## Server-side changes deployed. No backend work needed for these features — only client/frontend code required.

---

## 1. Sentinel (SmartBoard) — Ghost Class Auto-Re-Router

### What the server now provides

| Endpoint | Method | Description |
|---|---|---|
| `GET /api/v1/board/overrides` | `GET` | Returns today's timetable overrides for the board's classroom |

Requires board auth token. Response format:
```json
{
  "status": "success",
  "data": [
    {
      "id": "override_doc_id",
      "slot_id": "slot_abc123",
      "date": "2026-05-10",
      "type": "SUBSTITUTION",
      "substitute_id": "faculty_42",
      "handshake_code": "XYZ789",
      "message": "Class moved to Room 4102",
      "slot_room_id": "room_4208",
      "status": "APPROVED"
    }
  ]
}
```

### SmartBoard implementation plan

1. **On boot**: Call `GET /api/v1/board/overrides` to load any existing overrides for today
2. **Attach Firestore real-time listener**:
   ```javascript
   // Web (Firebase Web SDK v9+)
   import { query, where, onSnapshot, collection } from "firebase/firestore";
   
   const overridesQuery = query(
     collection(db, "timetable_overrides"),
     where("date", "==", todayStr),
     where("slot_room_id", "==", myClassroomId)
   );
   
   onSnapshot(overridesQuery, (snapshot) => {
     snapshot.docChanges().forEach((change) => {
       if (change.type === "added" || change.type === "modified") {
         const override = change.doc.data();
         // Override types:
         //   "CANCELLATION" → show banner: "Class Cancelled"
         //   "SUBSTITUTION" → show banner: "Moved to Room X"
         displayOverrideBanner(override);
       }
       if (change.type === "removed") {
         hideOverrideBanner();
       }
     });
   });
   ```
3. **Override banner UI**: Full-screen banner that appears for 10 seconds, then minimizes to a persistent bar. Include the `message` field from the override document.
4. **Room 4102 behavior**: The board receiving a substitution for its room should auto-wake and load the incoming professor's timetable from `GET /api/v1/board/sync-context`.

### Firestore security (already deployed)
```javascript
match /timetable_overrides/{overrideId} {
  allow read: if true;   // Anyone can listen
  allow write: if false;  // Server-only
}
```

---

## 2. Sentinel (SmartBoard) — Live Trust Ring Roster

### What the server already provides

The Shadow Worker writes to `ActiveSessions/{sessionId}/Attendance/{studentId}` with:
```json
{
  "status": "PRESENT",
  "trust_score": 85,
  "recorded_at": <SERVER_TIMESTAMP>
}
```

The `trust_score` is 0-100:
- **70+** (>= ACCEPT threshold) → Green ring
- **40-69** (below accept, above flag) → Yellow ring (flags: GPS slightly off, device mismatch)
- **< 40** → Would have been rejected, should not appear

### SmartBoard implementation plan

1. **Attach Firestore listener to subcollection**:
   ```javascript
   const attendanceQuery = query(
     collection(db, "ActiveSessions", sessionId, "Attendance"),
     orderBy("recorded_at", "asc")
   );
   
   onSnapshot(attendanceQuery, (snapshot) => {
     snapshot.docChanges().forEach((change) => {
       if (change.type === "added") {
         const record = change.doc.data();
         const ringColor = record.trust_score >= 70 ? "green" : "yellow";
         showStudentRing(change.doc.id, ringColor, record.trust_score);
       }
     });
   });
   ```

2. **Render approach**: Show student profile pictures (or initials) in a grid/waterfall. New arrivals pop in at the top with their trust ring animating in.
3. **Already existing**: This subcollection already has the trust_score data. Zero server changes needed.

---

## 3. Catalyst (Faculty Phone) — Class Full Haptic Pulse

### What the server now provides

When all students have scanned (`present_count >= expected_count`), the server auto-ends the session and sets:

- `ActiveSessions/{sessionId}` → `status: "COMPLETED"` (NEW — previously was `"expired"`)
- `ActiveSessions/{sessionId}` → `endedAt: <SERVER_TIMESTAMP>`
- `sessions/{sessionId}` → `status: "ended"`

The faculty app listens to `ActiveSessions/{sessionId}` for the `COMPLETED` status change.

### Faculty app implementation plan

1. **On session start**: The faculty app already knows the `sessionId` from the active session context.
2. **Attach Firestore listener**:
   ```javascript
   import { doc, onSnapshot } from "firebase/firestore";
   
   const sessionRef = doc(db, "ActiveSessions", sessionId);
   
   onSnapshot(sessionRef, (snapshot) => {
     if (!snapshot.exists()) return;
     const data = snapshot.data();
     
     if (data.status === "COMPLETED" && !alreadyNotified) {
       alreadyNotified = true;
       // Trigger haptic + sound
       navigator.vibrate([100, 100, 200, 100, 500]); // long pulse
       playSound("class_complete.mp3");
       showToast("✅ Class full — all students present");
     }
   });
   ```

3. **Edge case — app opened late**: On connect, check `data.status === "COMPLETED"` immediately. If already completed, show "Class already completed" instead of waiting for a change event.
4. **Edge case — reconnection**: Firestore SDK re-fires the latest snapshot on reconnect. Check `alreadyNotified` flag to prevent duplicate haptics.

### Firestore security (already deployed)
```javascript
match /ActiveSessions/{sessionId} {
  allow read: if true;
  allow write: if false;
}
```

---

## 4. Zero-K Courier (Student Phone) — Rogue Device Kill-Switch

### What the server now provides

| Endpoint | Method | Description |
|---|---|---|
| `POST /api/v1/admin/recovery/revoke-device` | `POST` | Revokes a specific device for a user (admin only) |
| `POST /api/v1/admin/recovery/revoke-user-session` | `POST` | Revokes ALL tokens for a user |

The admin endpoint sets `account_status: "BLOCKED"` on the user's `users/{email}` document and fires a Redis-level kill switch.

### Student app implementation plan

1. **Attach Firestore listener to own profile**:
   ```javascript
   const userRef = doc(db, "users", userEmail); // userEmail from auth
   
   onSnapshot(userRef, (snapshot) => {
     if (!snapshot.exists()) return;
     const userData = snapshot.data();
     
     // Check 1: Account suspended
     if (userData.account_status === "BLOCKED" || userData.account_status === "SUSPENDED") {
       forceLogout("Your account has been suspended by administration.");
       return;
     }
     
     // Check 2: Device revoked
     const currentDeviceFingerprint = getDeviceFingerprint();
     const devices = userData.devices || [];
     const myDevice = devices.find(d => d.fingerprint === currentDeviceFingerprint);
     if (myDevice && myDevice.device_status === "REVOKED") {
       forceLogout("This device has been deactivated. Contact IT support.");
       return;
     }
     
     // Check 3: Account locked (never-logged-in user)
     if (userData.account_locked === true) {
       forceLogout("Account locked. Contact administration.");
       return;
     }
   });
   ```

2. **`forceLogout()` function**:
   - Delete local JWT token from secure storage
   - Clear async storage (timetable cache, session state)
   - Navigate to login screen
   - Show non-dismissable alert with the reason message
   - Do NOT auto-logout silently — the student must see WHY

3. **Edge case — already revoked on connect**: The `onSnapshot` callback fires immediately with current data. Handle this same as a live change.

### Firestore security (already deployed)
```javascript
match /users/{email} {
  allow read: if isSignedIn();
  allow write: if false;  // Server updates status
}
```

Note: The student can read their own doc (and only their own, since `email` matches their auth UID). They cannot write to it.

---

## 5. IT Admin Dashboard — DEFCON Live Config Tuning

### What the server now provides

The server polls `configs/trust_engine` every 30 seconds and hot-reloads parameters into the scan service.

**Config document schema** (create at `configs/trust_engine`):
```json
{
  "gps_geofence_radius_meters": 50,
  "gps_max_accuracy_meters": 50,
  "trust_score_accept": 60,
  "trust_score_flag": 40,
  "require_gps": true,
  "play_integrity_required": false,
  "defcon_level": 5,
  "config_version": 1
}
```

The server picks up changes within 30 seconds with NO restart or deploy.

### IT Dashboard implementation plan

1. **Admin UI page**: "Live System Configuration" with a slider-based form
2. **Fields to expose**:
   - GPS Geofence Radius (slider: 10-500m)
   - GPS Max Accuracy (slider: 10-200m)
   - Trust Score Accept Threshold (slider: 0-100)
   - Require GPS (toggle)
   - Require Play Integrity (toggle)
   - DEFCON Level (selector: 1-5 with descriptions)
3. **Write via Admin SDK** (server function, not direct client write):
   - Call `POST /api/v1/super-admin/configs` with `{ section: "trust_engine", data: { ... } }`
   - Or use Firebase Admin SDK on the backend (recommended)
4. **DEFCON level descriptions**:
   | Level | Meaning | Server behavior |
   |---|---|---|
   | 5 | Normal | Standard GPS radius, standard thresholds |
   | 4 | Caution | Tighten GPS radius by 20% |
   | 3 | Elevated | Radius 50%, require GPS, require Play Integrity |
   | 2 | High | Radius 25m, max accuracy 25m, reject ALL mocked |
   | 1 | Severe | Lock: reject all scans, force manual roll-call |

### Firestore security (already deployed)
```javascript
match /configs/{configId} {
  allow read, write: if false;  // Server-only access
}
```

The dashboard writes through a backend API, not directly from the browser.

---

## 6. Catalyst (Faculty Phone) — Real-Time Timetable Sync via Firestore Listener

### What the server now provides

The `timetable_views` collection has been migrated to a **subcollection architecture**:

```
timetable_views/{faculty_id}                  ← Meta doc (profile + cohorts + last_updated)
timetable_views/{faculty_id}/schedule/{day}   ← Per-day schedule (e.g., "monday", "tuesday")
timetable_views/{faculty_id}/rosters/{key}    ← Per-cohort student rosters
timetable_views/{faculty_id}/adhoc/{id}       ← Ad-hoc session assignments
```

**Meta doc schema** (`timetable_views/{faculty_id}`):
```json
{
  "faculty_id": "faculty@mrcet.ac.in",
  "name": "Dr. Smith",
  "email": "faculty@mrcet.ac.in",
  "department_id": "CSE",
  "designation": "Professor",
  "cohorts": [
    {"year": 3, "section_id": "SEC_A", "section_name": "A", "subject_id": "SUB_ML", "subject_name": "Machine Learning", "subject_code": "CS501"}
  ],
  "last_updated": "2026-05-11T10:30:00.000Z",
  "timezone": "UTC"
}
```

**Schedule subcollection doc** (`timetable_views/{faculty_id}/schedule/monday`):
```json
{
  "day": "Monday",
  "classes": [
    {"slot_id": "...", "subject_name": "Machine Learning", "start_time": "09:00", "end_time": "10:00", "room_number": "CI-301", "status": "upcoming", "can_start": false}
  ]
}
```

**Roster subcollection doc** (`timetable_views/{faculty_id}/rosters/SEC_A_SUB_ML`):
```json
{
  "cohort_key": "SEC_A_SUB_ML",
  "section_id": "SEC_A",
  "subject_id": "SUB_ML",
  "students": [
    {"student_id": "STU001", "name": "Alice", "roll_number": "21R01A0501", "email": "alice@mrcet.ac.in", "section_id": "SEC_A", "subject_id": "SUB_ML"}
  ]
}
```

### What this replaces

| Before | After |
|---|---|
| Faculty app calls `GET /api/v1/faculty/sync?since=` periodically | Faculty app subscribes to `timetable_views/{faculty_id}` via `on_snapshot` |
| Server-side 3-tier cache (Redis → Firestore → rebuild) | Meta doc read + subcollection assembly (Tier 2 only) |
| FCM silent ping every timetable change | Firestore SDK delivers the `last_updated` bump in real-time |
| Monolithic 150KB document download per sync | Meta doc is ~5KB; subcollections loaded on demand |

The `/api/v1/faculty/sync` HTTP endpoint is **kept for backward compatibility** during migration but is no longer the primary delivery mechanism.

### Faculty app implementation plan

#### Phase 1: Listen to meta doc for change detection

```dart
// Flutter / Firebase
import 'package:cloud_firestore/cloud_firestore.dart';

class FacultySyncService {
  StreamSubscription? _metaSub;
  String? _lastUpdated;

  void startListening(String facultyId) {
    _metaSub = FirebaseFirestore.instance
        .collection('timetable_views')
        .doc(facultyId)
        .snapshots()
        .listen((snapshot) {
      if (!snapshot.exists) return;

      final data = snapshot.data()!;
      final newLastUpdated = data['last_updated'] as String?;

      if (newLastUpdated != null && newLastUpdated != _lastUpdated) {
        _lastUpdated = newLastUpdated;
        _onTimetableChanged(data);
      }
    });
  }

  void stopListening() {
    _metaSub?.cancel();
    _scheduleSub?.cancel();
    _rostersSub?.cancel();
    _adhocSub?.cancel();
  }
}
```

#### Phase 2: Subscribe to subcollections for full data

When the meta doc changes (or on initial load), load the subcollections the app needs:

```dart
StreamSubscription? _scheduleSub;
StreamSubscription? _rostersSub;
StreamSubscription? _adhocSub;

void _subscribeSubcollections(String facultyId) {
  // Schedule — subscribe to ALL day docs
  _scheduleSub = FirebaseFirestore.instance
      .collection('timetable_views')
      .doc(facultyId)
      .collection('schedule')
      .snapshots()
      .listen((snapshot) {
    for (final change in snapshot.docChanges) {
      if (change.type == DocumentChangeType.added || change.type == DocumentChangeType.modified) {
        final dayData = change.doc.data()!;
        _updateDaySchedule(dayData['day'] as String, dayData['classes'] as List);
      }
    }
  });

  // Rosters — subscribe to all cohort docs
  _rostersSub = FirebaseFirestore.instance
      .collection('timetable_views')
      .doc(facultyId)
      .collection('rosters')
      .snapshots()
      .listen((snapshot) {
    for (final change in snapshot.docChanges) {
      if (change.type == DocumentChangeType.added || change.type == DocumentChangeType.modified) {
        final data = change.doc.data()!;
        _updateRoster(data['cohort_key'] as String, data['students'] as List);
      }
    }
  });

  // Adhoc — subscribe to all adhoc session docs
  _adhocSub = FirebaseFirestore.instance
      .collection('timetable_views')
      .doc(facultyId)
      .collection('adhoc')
      .snapshots()
      .listen((snapshot) {
    for (final change in snapshot.docChanges) {
      if (change.type == DocumentChangeType.added) {
        _addAdhocSession(change.doc.data()!);
      }
      if (change.type == DocumentChangeType.removed) {
        _removeAdhocSession(change.doc.id);
      }
    }
  });
}
```

#### Phase 3: Initial hydration on fresh install

First-time users need the full dataset. Call the HTTP endpoint once, then switch to Firestore listeners:

```dart
Future<void> initialHydrate(String facultyId) async {
  // One-time HTTP call to get full data
  final response = await http.get(
    Uri.parse('$apiBase/api/v1/faculty/sync'),
    headers: {'Authorization': 'Bearer $token'},
  );
  final data = jsonDecode(response.body);

  // Populate local stores
  _store.saveCohorts(data['cohorts']);
  _store.saveWeeklySchedule(data['weekly_schedule']);
  _store.saveStudentRosters(data['student_rosters']);
  _store.saveAdhocSessions(data['adhoc_sessions']);

  // Switch to live Firestore listener
  startListening(facultyId);
}
```

### Edge cases

| Scenario | Behavior |
|---|---|
| **App boots fresh (no local data)** | Call `/sync` once for initial hydration, then subscribe to Firestore listeners |
| **App already has data, comes foreground** | Meta doc `on_snapshot` fires immediately with latest `last_updated`. If same as local, no-op. If different, subcollections deliver deltas. |
| **Timetable changed (admin reassigned slot)** | `FacultyService.invalidate_cache()` rebuilds view → bumps `last_updated` → Firestore SDK fires meta doc change → app detects `last_updated` changed → reads subcollection deltas |
| **Ad-hoc session assigned** | New doc appears in `adhoc` subcollection → `on_snapshot` fires with `added` type → app shows notification |
| **Wi-Fi drops for 30 seconds** | Firestore SDK queues changes. On reconnect, meta doc fires latest state. Subcollection listeners fire with all changes that occurred during offline period. |
| **Multiple tabs/devices** | Each client has its own listener. All receive the same updates independently. No server-side fan-out needed. |
| **Roster changes (new student added)** | Roster subcollection doc updates → `modified` change event → app updates local roster |

### Migration path

1. **Week 1**: Keep calling `/api/v1/faculty/sync` for all data. Add Firestore listener for meta doc only — log when `last_updated` changes but don't act on it.
2. **Week 2**: Implement subcollection listeners. Use Firestore data as primary source with HTTP sync as fallback for initial hydration.
3. **Week 3**: Remove HTTP sync polling entirely. Only call `/sync` on fresh install.

### Firestore security (already deployed)
```javascript
match /timetable_views/{facultyId}/{document=**} {
  allow read: if isSignedIn();   // Faculty app reads via onSnapshot
  allow write: if false;          // Only Admin SDK (Titan) writes
}
```

---

## Summary of what's deployed vs what teams need to build

| Feature | Server work | Client platform | Client effort |
|---|---|---|---|---|
| Ghost Class Overrides | ✅ `GET /api/v1/board/overrides` | SmartBoard (Web) | ~50 lines + Firestore listener |
| Live Trust Ring | ✅ Already deployed | SmartBoard (Web) | ~80 lines + subcollection listener |
| Class Full Haptic | ✅ `COMPLETED` status now set | Faculty App (Flutter) | ~30 lines + single-doc listener |
| Rogue Device Kill-Switch | ✅ Admin endpoint + user doc status | Student App (Flutter) | ~40 lines + single-doc listener |
| DEFCON Config Tuning | ✅ ConfigWatcher polling | IT Dashboard (Web) | ~100 lines form + backend API call |
| Faculty Timetable Sync | ✅ `timetable_views` subcollection split | Faculty App (Flutter) | ~120 lines + 3 subcollection listeners |
| TOTP QR Generation | ✅ Server scheduler removed; validation via `TOTPValidator` | SmartBoard (Flutter) | ~30 lines local `TOTPEngine` (no Firestore listener needed) |
