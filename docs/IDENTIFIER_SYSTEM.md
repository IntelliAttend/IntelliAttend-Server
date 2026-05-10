# Identifier System Documentation

**Date:** May 7, 2026  
**Status:** CRITICAL - Read before implementing any API calls  
**Impact:** Incorrect identifiers cause 403 errors and broken attendance flows

---

## 🚨 Golden Rule

**EMAIL is the ONLY valid identifier for ALL API calls.**

```
✅ CORRECT:   23n31a6645@mrcet.ac.in
✅ CORRECT:   fac03@mrcet.ac.in
❌ WRONG:     23N31A6645 (roll number)
❌ WRONG:     fac03 (without domain)
❌ WRONG:     firebase-uid-12345 (Firebase UID)
```

---

## Why This Matters

### The 10-Second Delay & 403 Error Lesson (May 2026)

**Problem:** Flutter app sent `student_id: 23N31A6645` (roll number) to `/api/v1/student/attendance/verify`

**Result:**
```json
{"detail": "Student ID mismatch. You can only mark attendance for yourself."}
Status: 403 Forbidden
```

**Root Cause:** 
- Server extracts `email` from JWT token: `23n31a6645@mrcet.ac.in`
- Client sent `student_id: 23N31A6645` (roll number)
- Server compared: `"23n31a6645@mrcet.ac.in" != "23N31A6645"` → 403

**Fix:** Always use email from Firebase token, never roll numbers.

---

## Identifier Hierarchy

| Level | Identifier | Format | Usage |
|-------|-------------|--------|-------|
| **1. Primary** | **Email** | `user@mrcet.ac.in` | ALL API calls, DB document IDs, JWT token |
| 2. Display | Roll Number | `23N31A6645` | UI display only, NOT for API calls |
| 3. Internal | Firebase UID | `abc123def456...` | Firebase Auth only, NOT for DB lookups |
| 4. Legacy | Faculty ID | `fac03` | Deprecated, use email |

---

## Database Schema

### Document ID Pattern (Firestore)

```
Collection: students
  Document ID: "23n31a6645@mrcet.ac.in"  ✅ (email as ID)
  
Collection: faculties  
  Document ID: "fac03@mrcet.ac.in"  ✅ (email as ID)

Collection: users
  Document ID: "23n31a6645@mrcet.ac.in"  ✅ (email as ID)
```

**Never use roll number as document ID!**

---

## JWT Token Structure

```json
{
  "email": "23n31a6645@mrcet.ac.in",  // ✅ ALWAYS use this
  "id": "23N31A6645",                   // ⚠️ Roll number - display only!
  "role": "student",
  "name": "BalaSeetharamanjaneyulu",
  "firebase_uid": "abc123..."             // ⚠️ Internal only!
}
```

**Server-side extraction (`app/core/security.py`):**
```python
async def get_current_user(token: str = Depends(security)):
    decoded = jwt.decode(token, options={"verify_signature": False})
    
    return UserProfile(
        email=decoded["email"],  # ✅ This is the canonical identifier
        id=decoded.get("id"),      # Roll number (display only)
        role=decoded.get("role")
    )
```

---

## API Endpoint Reference

### ✅ Correct Usage

#### Student Endpoints
```dart
// Flutter - Student Attendance
await dio.post('/api/v1/student/attendance/verify', data: {
  'student_id': firebaseUser.email,  // ✅ "23n31a6645@mrcet.ac.in"
  'session_id': sessionId,
  // ...
});

// Server-side validation (session_service.py)
if current_user.email != request.student_id:
    raise HTTPException(403, "Student ID mismatch")
```

#### Faculty Endpoints
```dart
// Flutter - Start Session
await dio.post('/api/v1/faculty/start_session', data: {
  'slot_id': slotId,
  // NO need to send faculty_id - extracted from JWT token
});

// Server-side (faculty.py:169)
faculty_id = current_user.email  # ✅ "fac03@mrcet.ac.in"
```

---

## Code Inconsistencies to Fix

### ⚠️ Known Issues in Codebase

| File | Line | Issue | Fix |
|------|------|-------|-----|
| `app/api/v1/faculty.py` | 51 | `faculty_id = current_user.id` | Change to `current_user.email` |
| `app/api/v1/faculty.py` | 109 | `get_faculty_schedule(current_user.id, ...)` | Use `current_user.email` |
| `app/api/v1/faculty.py` | 119 | `FieldFilter("faculty_id", "==", faculty_id)` | Ensure faculty_id is email |

**Why this matters:** `current_user.id` may return roll number (23N31A6645) instead of email!

---

## Flutter App Best Practices

### 1. Always Extract Email from Firebase Token

```dart
// ✅ CORRECT
final firebaseUser = FirebaseAuth.instance.currentUser!;
final userEmail = firebaseUser.email;  // 23n31a6645@mrcet.ac.in

// ❌ WRONG
final rollNumber = userEmail.split('@')[0].toUpperCase();  // 23N31A6645
```

### 2. Create a Helper Class

```dart
class UserIdentifier {
  static String getEmail(User? user) {
    if (user?.email == null) throw Exception("No email found");
    return user!.email!;  // 23n31a6645@mrcet.ac.in
  }
  
  static String getRollNumber(String email) {
    // Only for display!
    return email.split('@')[0].toUpperCase();  // 23N31A6645
  }
}

// Usage
final email = UserIdentifier.getEmail(firebaseUser);
await api.verifyAttendance(studentId: email);  // ✅
```

### 3. Never Use Roll Number in API Calls

```dart
// ❌ WRONG - Causes 403
await dio.post('/api/v1/student/attendance/verify', data: {
  'student_id': '23N31A6645',  // Roll number - WRONG!
});

// ✅ CORRECT
await dio.post('/api/v1/student/attendance/verify', data: {
  'student_id': '23n31a6645@mrcet.ac.in',  // Email - CORRECT!
});
```

---

## Timetable/Schedule System

### How Schedules are Queried

**Students:** Schedule is by section, not email
```python
# 1. Get student's section from students/{email}
student_doc = await db.collection("students").document(email).get()
section_id = student_doc.to_dict()["section_id"]  # "CSE-AIML-A_2025"

# 2. Query timetable_slots by section_id
slots = db.collection("timetable_slots").where("section_id", "==", section_id)
```

**Faculty:** Schedule is by email (faculty_emails array)
```python
# Query timetable_slots by faculty_emails array
slots = db.collection("timetable_slots").where(
    filter=FieldFilter("faculty_emails", "array_contains", faculty_email)
)
```

---

## Real-World Impact Examples

### Example 1: The 10-Second Delay (May 2026)

**Symptom:** OTP delivery taking 10+ seconds  
**Actual Cause:** Cloudflare tunnel + wrong identifier → 403 error → retry loop  
**Solution:** 
1. Use correct identifier (email)
2. Deploy without tunnel for < 200ms response

### Example 2: Attendance Verification Failure

**Request:**
```json
{
  "student_id": "23N31A6645",
  "session_id": "abc123"
}
```

**Response:** `403 Student ID mismatch`  
**Fix:** Change to `"student_id": "23n31a6645@mrcet.ac.in"`

---

## Quick Reference Card

```
┌─────────────────────────────────────────────────────────┐
│  IDENTIFIER QUICK REFERENCE                       │
├─────────────────────────────────────────────────────────┤
│  ✅ Database Document ID:  user@mrcet.ac.in       │
│  ✅ JWT Token Claim:     email                     │
│  ✅ API Parameter:       student_id / faculty_id  │
│  ❌ Roll Number:          23N31A6645 (display only)│
│  ❌ Firebase UID:         abc123... (internal)     │
└─────────────────────────────────────────────────────────┘
```

---

## Migration Checklist for Developers

When working with user identifiers:

- [ ] Am I using email (user@mrcet.ac.in) as the identifier?
- [ ] Am I avoiding roll numbers in API calls?
- [ ] Does the JWT token extraction use `email` field?
- [ ] Are Firestore document IDs emails, not roll numbers?
- [ ] Is the Flutter app sending email, not roll number?
- [ ] Did I check `current_user.email` vs `current_user.id` usage?

---

## Emergency Debugging

If you get 403 "ID mismatch" errors:

1. **Check JWT Token:**
```bash
echo "eyJhbG..." | base64 -d | jq .email
# Should output: 23n31a6645@mrcet.ac.in
```

2. **Check API Request:**
```bash
# Look at Flutter logs
grep "student_id" flutter_logs.txt
# Should be email, NOT roll number
```

3. **Check Server Logs:**
```bash
grep "Student ID mismatch" logs/app.log
# Find the offending identifier
```

---

## Contact & History

**Document Maintainer:** IntelliAttend Core Team  
**Last Updated:** May 7, 2026  
**Next Review:** When adding new user roles  

**Changelog:**
- 2026-05-07: Initial creation after 403 error debugging session
- Lesson learned: Email is canonical, roll numbers are display-only

---

**Remember: When in doubt, use the email! 📧**
