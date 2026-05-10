# Mobile App Development Guide - Identifier System & Authentication

**Version:** 2.0.0 (Unified Email ID System)  
**Date:** May 7, 2026  
**Status:** ✅ PRODUCTION READY  
**Audience:** Flutter Mobile App Developers  

---

## 🚨 CRITICAL CHANGE (May 2026)

### Before (Broken):
- Students: Used roll number (`23N31A6645`) for `student_id`
- Faculty: Used email (`fac03@mrcet.ac.in`) for `faculty_id`
- **Result:** 422 errors, 403 mismatches, 10+ second delays

### After (Current - FIXED):
- **ALL USERS (Student + Faculty): Use EMAIL as identifier**
- `student_id` now accepts email (not just roll number)
- `faculty_id` continues to use email
- **Result:** Consistent, fast, reliable

---

## 📧 The Golden Rule

```
✅ ALWAYS USE:  user@mrcet.ac.in  (lowercase email)
❌ NEVER USE:   23N31A6645          (roll number)
❌ NEVER USE:   fac03                (short ID without domain)
❌ NEVER USE:   firebase-uid-abc123  (Firebase UID)
```

---

## 1. Authentication Flow

### Step 1: Firebase Login (Same for All)

```dart
import 'package:firebase_auth/firebase_auth.dart';

final FirebaseAuth auth = FirebaseAuth.instance;
final User? user = auth.currentUser;

if (user == null) {
  throw Exception("No authenticated user");
}

// ✅ ALWAYS use email from Firebase
final String userEmail = user.email!;  
// Example: "23n31a6645@mrcet.ac.in" or "fac03@mrcet.ac.in"

// ❌ DON'T use:
// user.displayName  (name, not ID)
// user.uid           (Firebase UID, not for DB lookups)
```

### Step 2: Extract Token & User Info

```dart
import 'dart:convert';
import 'package:jwt_decoder/jwt_decoder.dart';

// Get Firebase ID Token
final String? idToken = await user.getIdToken();

// Decode JWT to get user info
final Map<String, dynamic> decoded = JwtDecoder.decode(idToken!);

print("=== USER INFO FROM JWT ===");
print("email: ${decoded['email']}");        // ✅ "23n31a6645@mrcet.ac.in"
print("id: ${decoded['id']}");              // ⚠️ "23N31A6645" (roll number - DISPLAY ONLY!)
print("role: ${decoded['role']}");          // ✅ "student" or "faculty"
print("name: ${decoded['name']}");          // ✅ Display name
```

### Step 3: Setup Dio Interceptor (FOR ALL REQUESTS)

```dart
import 'package:dio/dio.dart';

class AuthInterceptor extends Interceptor {
  final FirebaseAuth _auth = FirebaseAuth.instance;

  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) async {
    try {
      final user = _auth.currentUser;
      if (user != null) {
        // Attach Firebase token
        final token = await user.getIdToken();
        options.headers['Authorization'] = 'Bearer $token';
        
        // ✅ CRITICAL: Attach device ID (MUST be present)
        // This should be stored during device registration
        final deviceId = await _getStoredDeviceId();
        if (deviceId != null) {
          options.headers['X-Device-ID'] = deviceId;
        }
        
        print("🔐 AUTH HANDSHAKE: Firebase ID Token Attached");
        print("Authorization: Bearer ${token.substring(0, 20)}...");
        print("X-Device-ID: $deviceId");
      }
      handler.next(options);
    } catch (e) {
      handler.reject(DioError(requestOptions: options, error: e));
    }
  }
}
```

---

## 2. Student Endpoints

### 2.1 Get Timetable

```dart
// ✅ No need to send student_id - extracted from JWT token server-side
Future<Map<String, dynamic>> getTimetable() async {
  final response = await dio.get('/api/v1/student/timetable');
  return response.data;
}
```

### 2.2 Verify Attendance (QR Scan)

**⚠️ CRITICAL: This was the main source of bugs!**

```dart
Future<Map<String, dynamic>> verifyAttendance({
  required String sessionId,
  required String qrPayload,
  required String qrSignature,
  required double gpsLatitude,
  required double gpsLongitude,
  required double gpsAccuracy,
  required String deviceFingerprint,
  required int timestamp,
  required bool biometricVerified,
}) async {
  // ✅ CORRECT: Use email from Firebase token
  final user = FirebaseAuth.instance.currentUser!;
  final email = user.email!;  // "23n31a6645@mrcet.ac.in"
  
  final data = {
    // ✅ EMAIL - This is what the server expects now!
    'student_id': email,  
    
    // Session from QR scan
    'session_id': sessionId,
    
    // QR token parts (decomposed)
    'qr_payload': qrPayload,
    'qr_signature': qrSignature,
    
    // GPS (required)
    'gps_latitude': gpsLatitude,
    'gps_longitude': gpsLongitude,
    'gps_accuracy': gpsAccuracy,
    
    // Device
    'device_fingerprint': deviceFingerprint,
    'timestamp': timestamp,
    'biometric_verified': biometricVerified,
    'is_offline': false,
  };

  try {
    final response = await dio.post(
      '/api/v1/student/attendance/verify',
      data: data,
      options: Options(
        headers: {
          'Idempotency-Key': 'scan_${timestamp}_${deviceFingerprint.substring(0, 8)}',
        }
      )
    );
    return response.data;
  } on DioError catch (e) {
    if (e.response?.statusCode == 422) {
      print("❌ Validation Error: ${e.response?.data}");
      // Common error: "student_id must be a UID or roll number"
      // Fix: Make sure you're sending EMAIL
    }
    rethrow;
  }
}
```

### ❌ WRONG Way (Causes 422 Error):

```dart
// ❌ THIS CAUSES 422 ERROR!
final data = {
  'student_id': '23N31A6645',  // ❌ Roll number - REJECTED!
  // ...
};
```

### ✅ CORRECT Way (Works):

```dart
// ✅ THIS WORKS!
final data = {
  'student_id': '23n31a6645@mrcet.ac.in',  // ✅ Email - ACCEPTED!
  // ...
};
```

---

## 3. Faculty Endpoints

### 3.1 Start Session (Generate OTP)

```dart
Future<Map<String, dynamic>> startSession({
  required String slotId,
}) async {
  final data = {
    'slot_id': slotId,
    // ❌ No need to send faculty_id - extracted from JWT token
  };

  final response = await dio.post('/api/v1/faculty/start_session', data: data);
  
  // Response includes:
  // {
  //   'otp': '123456',
  //   'session_id': 'abc123...',
  //   'expires_at': '2026-05-07T...',
  //   'seconds_remaining': 300
  // }
  
  return response.data;
}
```

### 3.2 Verify OTP (SmartBoard)

```dart
Future<Map<String, dynamic>> verifyOtpOnSmartBoard({
  required String otp,
  required String boardId,  // From SmartBoard
}) async {
  final data = {
    'otp': otp,
    // ❌ No faculty_id needed - server finds by OTP
  };

  // Use X-Board-ID header
  final response = await dio.post(
    '/api/v1/session/verify-otp',
    data: data,
    options: Options(
      headers: {
        'X-Board-ID': boardId,
      }
    )
  );
  
  return response.data;
}
```

---

## 4. Registration Flow

### 4.1 Initiate Registration

```dart
Future<Map<String, dynamic>> initiateRegistration({
  required String email,
  required String password,
}) async {
  // Step 1: Initiate with email
  final response = await dio.post(
    '/api/v1/auth/faculty/register/initiate',  // or /student/register/initiate
    data: {
      'email': email,      // ✅ "fac03@mrcet.ac.in"
      'password': password,
    }
  );
  
  // Response includes:
  // {
  //   'status': 'success',
  //   'message': 'A 6-digit PIN has been sent...',
  //   'debug_otp': '123456',  // In dev only!
  //   'id': 'fac03@mrcet.ac.in'
  // }
  
  return response.data;
}
```

### 4.2 Verify OTP

```dart
Future<bool> verifyOtp({
  required String email,
  required String otp,
}) async {
  try {
    final response = await dio.post(
      '/api/v1/auth/faculty/register/verify',  // or /student/register/verify
      data: {
        'email': email,
        'otp': otp,
      }
    );
    return response.data['status'] == 'success';
  } catch (e) {
    print("❌ OTP verification failed: $e");
    return false;
  }
}
```

### 4.3 Complete Registration (Device Binding)

```dart
Future<bool> completeRegistration({
  required String email,
  required String password,
  required Map<String, dynamic> deviceInfo,
}) async {
  try {
    final response = await dio.post(
      '/api/v1/auth/faculty/register/complete',  // or /student/register/complete
      data: {
        'email': email,
        'password': password,
        'device_info': {
          'device_id': deviceInfo['device_id'],
          'device_fingerprint': deviceInfo['device_fingerprint'],
          'brand': deviceInfo['brand'],
          'model': deviceInfo['model'],
          'os_version': deviceInfo['os_version'],
          'is_rooted': deviceInfo['is_rooted'] ?? false,
          'biometrics_enabled': deviceInfo['biometrics_enabled'] ?? false,
        }
      }
    );
    
    // ✅ CRITICAL: Store device_id locally for future requests
    final deviceId = response.data['device_id'] ?? deviceInfo['device_id'];
    await _storeDeviceId(deviceId);
    
    return response.data['is_registered'] == true;
  } catch (e) {
    print("❌ Registration failed: $e");
    return false;
  }
}
```

---

## 5. Common Errors & Solutions

### Error 1: 422 Unprocessable Entity

**Symptom:**
```
Response: {"detail":[{"msg": "Value error, student_id must be a UID or roll number..."}]}
```

**Cause:** Sending email in `student_id` (old validator) OR sending roll number (new validator)

**Solution:**
```dart
// ✅ NOW CORRECT - Send email
'student_id': user.email,  // "23n31a6645@mrcet.ac.in"
```

---

### Error 2: 403 Forbidden - Student ID Mismatch

**Symptom:**
```
Response: {"detail": "Student ID mismatch. You can only mark attendance for yourself."}
```

**Cause:** `student_id` in request doesn't match `current_user.email` from JWT

**Solution:**
```dart
// Make sure student_id matches the authenticated user's email
final user = FirebaseAuth.instance.currentUser!;
final data = {
  'student_id': user.email,  // ✅ Must match JWT email
};
```

---

### Error 3: 10+ Second Delay

**Symptom:** OTP takes forever to arrive

**Cause:** 
1. Using Cloudflare tunnel (8-10s overhead)
2. Wrong identifier causing retries

**Solution:**
1. **Test locally:** Use `http://localhost:8000` instead of `https://api-dev.balaseetharamanjulu.com`
2. **Production:** Deploy to cloud server (AWS/GCP) without tunnel
3. **Use correct email identifier** to avoid 403 → retry loop

---

## 6. Quick Reference Card

```
┌─────────────────────────────────────────────────────────────┐
│  MOBILE APP IDENTIFIER QUICK REFERENCE              │
├─────────────────────────────────────────────────────────────┤
│  ✅ FOR ALL API CALLS:                               │
│     student_id / faculty_id = user@mrcet.ac.in      │
│                                                        │
│  ❌ NEVER USE FOR API:                               │
│     • Roll number (23N31A6645)                      │
│     • Short ID (fac03)                              │
│     • Firebase UID (abc123...)                        │
│                                                        │
│  📱 HOW TO GET IT:                                 │
│     final email = FirebaseAuth.instance   │
│                    .currentUser?.email;             │
│     // "23n31a6645@mrcet.ac.in" ✅              │
└─────────────────────────────────────────────────────────────┘
```

---

## 7. Testing Checklist

Before submitting PR, verify:

- [ ] All API calls use `user@mrcet.ac.in` format (lowercase)
- [ ] `student_id` in attendance verify = Firebase user email
- [ ] No roll numbers (`23N31A6645`) in API requests
- [ ] Device ID attached in `X-Device-ID` header
- [ ] Biometric verification status sent correctly
- [ ] GPS coordinates sent with attendance verification
- [ ] Idempotency-Key set for scan requests
- [ ] Error handling for 422, 403, 401 status codes

---

## 8. Server-Side Changes (For Reference)

### What Changed in v2.0.0:

**File: `app/schemas/student_schema.py`**
```python
# OLD (Rejected emails):
@field_validator("student_id")
def reject_email(cls, v):
    if "@" in v:
        raise ValueError("student_id must be a UID or roll number...")
    return v

# NEW (Accepts emails):
@field_validator("student_id")
def normalize_student_id(cls, v):
    if isinstance(v, str):
        return v.strip().lower()  # ✅ Accept and normalize
    return v
```

**File: `app/api/v1/student.py`**
```python
# OLD (Compared with current_user.id = roll number):
if request.student_id.upper() != current_user.id.upper():
    raise 403

# NEW (Compared with current_user.email = email):
if request.student_id != current_user.email:
    raise 403
```

---

## 9. Emergency Debugging

### If you get 422 or 403 errors:

1. **Check what you're sending:**
```dart
print("student_id being sent: ${data['student_id']}");
// Should be: "23n31a6645@mrcet.ac.in"
// NOT: "23N31A6645"
```

2. **Check JWT token:**
```dart
final decoded = JwtDecoder.decode(token!);
print("JWT email: ${decoded['email']}");  
print("JWT id: ${decoded['id']}");  // Roll number - display only!
```

3. **Check server logs:**
```bash
cd backend && tail -f logs/app.log | grep "student_id\|mismatch"
```

---

## 10. Contact & Support

**Backend Team:** intelliattend-backend@mrcet.ac.in  
**Documentation:** `/docs/IDENTIFIER_SYSTEM.md`  
**Last Updated:** May 7, 2026  

---

**Remember: When in doubt, use the EMAIL! 📧✅**
