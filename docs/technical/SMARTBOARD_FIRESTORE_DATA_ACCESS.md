# SmartBoard Firestore Data Access v1.0

**Data flow:** Server writes to Firestore (Admin SDK) → Firestore pushes real-time snapshot → SmartBoard listener updates UI

The SmartBoard **does not call REST APIs** for timetable/classroom data. It reads Firestore collections directly using the Firebase SDK real-time listeners.

---

## 1. Authentication

The SmartBoard authenticates via Firebase Auth. After registration, it uses the **custom token** to sign in:

```dart
// After POST /api/v1/device/register/complete response:
await FirebaseAuth.instance.signInWithCustomToken(response['custom_token']);
// Board is now authenticated with firebase_uid
```

Once signed in, `request.auth != null` is `true` in Firestore rules, granting access to authenticated-only collections.

---

## 2. Core Data: Weekly Timetable

### Collection: `timetable_slots`

The SmartBoard attaches a **real-time listener** filtered by `smart_board_id`:

```dart
import 'package:cloud_firestore/cloud_firestore.dart';

Stream<QuerySnapshot> getTimetableStream() {
  return FirebaseFirestore.instance
      .collection('timetable_slots')
      .where('smart_board_id', isEqualTo: 'IASB-4208')
      .snapshots();
}
```

### Document Schema

```dart
{
  "slot_id": "SLOT_CSE-AIML-A_2025_Monday_P1",  // unique slot ID
  "smart_board_id": "IASB-4208",                   // filter field — your board ID
  "board_id": "IASB-4208",                         // alias
  "section_id": "CSE-AIML-A_2025",                 // academic section
  "classroom_id": "room_4208",                     // physical room
  "day_of_week": "Monday",                         // Monday-Sunday
  "period": 1,                                      // period number (1-6)
  "start_time": "09:30",                           // 24h format
  "end_time": "10:20",                             // 24h format
  "subject_id": "R22A0517",                        // FK → subjects collection
  "subject_name": "Big Data Analytics",            // denormalized for display
  "subject_code": "R22A0517",
  "subject_abbreviation": "BDA",
  "faculty_id": "fac03@mrcet.ac.in",               // FK → faculties collection
  "faculty_emails": ["fac03@mrcet.ac.in"],
  "slot_type": "L",                                 // L=Lecture, LAB=Lab
  "is_lab": false,
  "is_break": false
}
```

### Grouping by Day

```dart
Map<String, List<DocumentSnapshot>> groupByDay(QuerySnapshot snapshot) {
  const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  final grouped = <String, List<DocumentSnapshot>>{};
  for (final day in days) {
    grouped[day] = [];
  }
  for (final doc in snapshot.docs) {
    final day = doc.get('day_of_week') as String;
    if (grouped.containsKey(day)) {
      grouped[day]!.add(doc);
    }
  }
  // Sort each day by period number
  for (final day in grouped.keys) {
    grouped[day]!.sort((a, b) => (a.get('period') as int).compareTo(b.get('period') as int));
  }
  return grouped;
}
```

---

## 3. Faculty Names

### Collection: `faculties`

Timetable slots store `faculty_id` (email). Look up the display name:

```dart
DocumentSnapshot facultyDoc = await FirebaseFirestore.instance
    .collection('faculties')
    .doc('fac03@mrcet.ac.in')
    .get();

String facultyName = facultyDoc.get('name') as String; // "DR GURUNADHAM"
```

**Schema:**
```dart
{
  "name": "DR GURUNADHAM",
  "email": "fac03@mrcet.ac.in",
  "department_id": "dept_cse_001",
  "title": "Prof."
}
```

**Rule:** `allow read: if isSignedIn()` — board must be authenticated.

---

## 4. Subject Details

### Collection: `subjects`

```dart
DocumentSnapshot subjectDoc = await FirebaseFirestore.instance
    .collection('subjects')
    .doc('R22A0517')
    .get();

String name = subjectDoc.get('name') as String;        // "Big Data Analytics"
String code = subjectDoc.get('code') as String;         // "R22A0517"
```

**Schema:**
```dart
{
  "subject_id": "R22A0517",
  "name": "Big Data Analytics",
  "subject_name": "Big Data Analytics",
  "code": "R22A0517",
  "subject_code": "R22A0517",
  "short_name": "BDA",
  "department_id": "dept_cse_001",
  "type": "theory"
}
```

**Rule:** `allow read: if true` — public, no auth needed.

---

## 5. Classroom / Room Info

### Collection: `classrooms`

Your board's bound classroom:

```dart
DocumentSnapshot roomDoc = await FirebaseFirestore.instance
    .collection('classrooms')
    .doc('room_4208')
    .get();

String roomName = roomDoc.get('name') as String;        // "IASB-4208" (display name)
String building = roomDoc.get('building') as String;    // "Main Block"
int capacity = roomDoc.get('capacity') as int;           // 70
String sectionId = roomDoc.get('section_id') as String; // "CSE-AIML-A_2025"
double lat = roomDoc.get('latitude') as double;         // 17.5567
double lng = roomDoc.get('longitude') as double;        // 78.562
```

**Schema:**
```dart
{
  "classroom_id": "room_4208",
  "room_number": "4208",
  "name": "IASB-4208",
  "building": "Main Block",
  "floor": 2,
  "capacity": 70,
  "section_id": "CSE-AIML-A_2025",     // linked academic section
  "board_id": "IASB-4208",
  "smartboard_id": "IASB-4208",
  "latitude": 17.5567,
  "longitude": 78.562,
  "room_type": "theory",
  "campus_id": "mrcet_main",
  "block_id": "block_4",
  "floor_id": "block4_floor2"
}
```

**Rule:** `allow read: if true` — public.

---

## 6. Your Board's Metadata

### Collection: `smart_boards`

```dart
DocumentSnapshot boardDoc = await FirebaseFirestore.instance
    .collection('smart_boards')
    .doc('IASB-4208')
    .get();

String classroomId = boardDoc.get('classroom_id') as String; // "room_4208"
String status = boardDoc.get('status') as String;            // "ACTIVE"
String firebaseUid = boardDoc.get('firebase_uid') as String;
```

**Rule:** `allow read: if true` — public.

---

## 7. Active Sessions (Live Attendance Display)

### Collection: `ActiveSessions`

During an active class, listen for real-time attendance updates:

```dart
Stream<DocumentSnapshot> getActiveSessionStream(String sessionId) {
  return FirebaseFirestore.instance
      .collection('ActiveSessions')
      .doc(sessionId)
      .snapshots();
}

// Subcollection: live roster with attendance status
Stream<QuerySnapshot> getRosterStream(String sessionId) {
  return FirebaseFirestore.instance
      .collection('ActiveSessions')
      .doc(sessionId)
      .collection('Attendance')
      .snapshots();
}
```

**Rules:** `allow read: if true` — public (kiosk mode).

---

## 8. Timetable Overrides (Cancellations / Substitutions)

### Collection: `timetable_overrides`

Listen for same-day changes:

```dart
String today = DateFormat('yyyy-MM-dd').format(DateTime.now());

Stream<QuerySnapshot> getTodayOverrides() {
  return FirebaseFirestore.instance
      .collection('timetable_overrides')
      .where('slot_room_id', isEqualTo: 'room_4208')
      .where('date', isEqualTo: today)
      .snapshots();
}
```

**Schema:**
```dart
{
  "date": "2026-05-11",
  "slot_id": "SLOT_CSE-AIML-A_2025_Monday_P3",
  "slot_room_id": "room_4208",
  "type": "CANCELLATION",           // CANCELLATION or SUBSTITUTION
  "reason": "Holiday",
  "message": "Class cancelled",
  "substitute_id": "fac99@mrcet.ac.in"  // only for SUBSTITUTION type
}
```

**Rule:** `allow read: if true` — public.

---

## 9. Practical: Full Idle Screen Data Load

```dart
Future<void> loadIdleScreenData() async {
  // 1. Get board metadata
  final boardDoc = await FirebaseFirestore.instance
      .collection('smart_boards')
      .doc('IASB-4208')
      .get();
  final classroomId = boardDoc.get('classroom_id');

  // 2. Get classroom info
  final roomDoc = await FirebaseFirestore.instance
      .collection('classrooms')
      .doc(classroomId)
      .get();

  // 3. Listen to weekly timetable (real-time)
  FirebaseFirestore.instance
      .collection('timetable_slots')
      .where('smart_board_id', isEqualTo: 'IASB-4208')
      .snapshots()
      .listen((snapshot) {
        // Group by day, sort by period, update UI
        final schedule = groupByDay(snapshot);
        setState(() => this.schedule = schedule);
      });

  // 4. Listen to today's overrides (real-time)
  final today = DateFormat('yyyy-MM-dd').format(DateTime.now());
  FirebaseFirestore.instance
      .collection('timetable_overrides')
      .where('slot_room_id', isEqualTo: classroomId)
      .where('date', isEqualTo: today)
      .snapshots()
      .listen((snapshot) {
        // Apply overrides to schedule (grey out cancelled, update substituted)
      });
}
```

---

## 10. Firestore Security Rules Summary

| Collection | Read Rule | Auth Required |
|---|---|---|
| `timetable_slots` | `if true` | No |
| `timetable_overrides` | `if true` | No |
| `classrooms` | `if true` | No |
| `subjects` | `if true` | No |
| `smart_boards` | `if true` | No |
| `ActiveSessions` | `if true` | No |
| `ActiveSessions/*/Attendance` | `if true` | No |
| `sessions` | `if true` | No |
| `faculties` | `if isSignedIn()` | Yes |
| `users` | `if isSignedIn()` | Yes |
| `students` | `if isSignedIn()` | Yes |

All collections your SmartBoard needs are accessible. No special setup required.

---

## 11. Canonical REST Endpoints (SmartBoard)

The SmartBoard uses only these server API calls. All other data is read directly from Firestore.

| Endpoint | Purpose | Auth |
|---|---|---|
| `POST /api/v1/device/register/login` | Step 1: Firebase ID Token → OTP trigger | Firebase Auth |
| `POST /api/v1/device/register/verify` | Step 2: Verify IT Admin OTP | None (board_id + OTP) |
| `POST /api/v1/device/register/complete` | Step 3: Hardware binding + custom token | Verification token |
| `POST /api/v1/device/heartbeat` | Periodic telemetry + health report | Firebase Auth |
| `GET /api/v1/board/preflight` | Per-session warm-up → deterministic session ID | Firebase Auth |
| `GET /api/v1/board/time` | UTC milliseconds clock sync | None |
| `POST /api/v1/board/sync/vault` | Batch offline attendance sync | Firebase Auth (optional) |
| `POST /api/v1/board/session/attendance/record-live` | Single real-time attendance scan | Firebase Auth (optional) |
| `POST /api/v1/board/session/terminate` | End active session | Firebase Auth (optional) |

---

**Version:** 1.1  
**Date:** 2026-05-11  
**For:** SmartBoard App Team — Firestore SDK Integration  
**Changes in v1.1:** Added canonical REST API reference. Removed `/board/telemetry` — use `/device/heartbeat` instead. Legacy JWT registration flow (`/board/register/*`, `/board/refresh`, `/board/session/initiate`) removed — Firebase Auth is the sole registration path.
