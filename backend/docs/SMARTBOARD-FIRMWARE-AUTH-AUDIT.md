# SmartBoard Firmware — Firebase Auth Implementation Audit

## Purpose

Understand how the SmartBoard firmware currently handles Firebase Authentication,
identify why tokens are not refreshing, and align with the server's unified auth
path.

---

## Questions for the Firmware Team

### 1. Firebase Auth SDK

- Are you using the official `firebase_auth` Dart/Flutter package?
- If yes, which version?
- If not, what are you using instead? (raw HTTP, REST API, custom client?)

### 2. Sign-in Method

- How do you obtain the ID token that is sent in the `Authorization: Bearer` header?
- Code snippet of the sign-in call would be ideal.

### 3. Token Storage & Refresh

- Where is the ID token stored after sign-in? (in-memory variable, file, secure
  storage like flutter_secure_storage?)
- When the server returns a 401, what does the firmware do?
- Are you using `idTokenChanges()` or `authStateChanges()` streams from the SDK?

### 4. Expected Behaviour vs Actual

- What behaviour do you expect from the token lifecycle?
- What actually happens? (describe the failure — 401 after how long? any error
  logs?)

### 5. HTTP Client Setup

- How do you attach the Bearer token to outgoing requests?
- Is the token read fresh before each request, or is it set once at startup?

---

## What the Server Expects

The server (FastAPI) now uses the exact same auth path for SmartBoard as for
faculty and student mobile apps:

```
Request → Authorization: Bearer <Firebase ID Token>
       → get_current_user() verifies via firebase_admin.verify_id_token()
       → role_checker(["board"]) confirms role
       → handler gets UserProfile with board_id, room_id, etc.
```

This will work 24/7/365 **provided the token sent is not expired**. A Firebase
ID Token expires 1 hour after issuance.

---

## How Firebase Auth SDK Works (Correct Usage)

The Firebase Auth SDK for Flutter handles refresh automatically:

```dart
// Step 1: Sign in once
final userCredential = await FirebaseAuth.instance
    .signInWithEmailAndPassword(
        email: boardEmail,
        password: boardPassword,
    );

// Step 2: Listen for token refreshes (fires ~every 55 min)
FirebaseAuth.instance.idTokenChanges().listen((User? user) async {
    if (user != null) {
        final freshToken = await user.getIdToken();
        // Store freshToken and use it in all requests
    }
});

// Step 3: Use token in HTTP calls
Future<http.Response> authenticatedGet(String url) async {
    final user = FirebaseAuth.instance.currentUser;
    if (user == null) throw Exception("Not signed in");
    final token = await user.getIdToken();  // returns fresh or cached
    return http.get(
        Uri.parse(url),
        headers: {'Authorization': 'Bearer $token'},
    );
}
```

### Key Points

- `signInWithEmailAndPassword` returns a credential with a **365-day refresh
  token** (Firebase handles this internally)
- `idTokenChanges()` fires automatically when the SDK refreshes the ID token
  (~55 min) — **no manual refresh needed**
- `getIdToken()` returns a cached token when valid, fetches a new one when
  expired
- The SDK persists the refresh token across app restarts on the device
- The only way to get a 401 is if the token sent is expired — which means the
  SDK's auto-refresh is either not set up or the board is using a stale
  in-memory copy

---

## Next Steps

1. Firmware team answers the questions above.
2. We review the implementation together.
3. Fix is typically 5–10 lines of Dart code to wire up `idTokenChanges()`.
4. Verify with a 24-hour soak test that the board never hits a 401.
