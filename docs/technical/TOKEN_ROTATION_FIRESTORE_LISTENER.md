# Token Rotation via Firestore Listener

> **SUPERSEDED** — This architecture has been replaced by TOTP offline QR generation.
> See `TOTP_QR_GENERATION.md` for the current approach.
>
> The server-side scheduler (`token_rotation_scheduler.py`) has been deleted.
> SmartBoard now generates QR codes locally using HMAC-SHA256 time-windowed tokens.
> Titan validates using the same math — no server-side rotation, no Firestore listener for tokens.

## What changed (server-side, deployed)

**`app/services/token_rotation_scheduler.py`** — 3 changes:

| Before | After |
|---|---|
| Imported `websocket_manager` | Import removed |
| `sync_to_firestore = (seq % 6 == 0)` (every 30s) | `sync_to_firestore=True` (every 5s) |
| `await self._broadcast_token_update(...)` — WebSocket push | Removed entirely |
| `_broadcast_token_update` method — 25 lines | Deleted |

Titan now writes `current_token` to `ActiveSessions/{session_id}` in Firestore on every 5-second rotation. The WebSocket broadcast path is gone.

---

## SmartBoard implementation (Flutter)

### 1. Subscribe to your session document

The board knows its `classroom_id` from the pre-flight context. When a session is ignited, listen to that specific document:

```dart
import 'package:cloud_firestore/cloud_firestore.dart';

class TokenListener {
  StreamSubscription? _sub;

  void startListening(String sessionId) {
    _sub = FirebaseFirestore.instance
        .collection('ActiveSessions')
        .doc(sessionId)
        .snapshots()
        .listen((snapshot) {
      if (!snapshot.exists) return;

      final data = snapshot.data()!;
      final newToken = data['current_token'] as String?;
      final expiresAt = data['current_token_expires_at'] as int?;

      if (newToken != null && newToken != _lastToken) {
        _lastToken = newToken;
        _renderQrCode(newToken, expiresAt);
      }
    });
  }

  void stopListening() {
    _sub?.cancel();
  }

  void _renderQrCode(String token, int? expiresAt) {
    // Update the QR widget
    qrController.data = token;
    qrController.repaint();
  }
}
```

### 2. Render the QR

```dart
// Inside your widget build method
StreamBuilder<DocumentSnapshot>(
  stream: FirebaseFirestore.instance
      .collection('ActiveSessions')
      .doc(sessionId)
      .snapshots(),
  builder: (context, snapshot) {
    if (!snapshot.hasData || !snapshot.data!.exists) {
      return Text("No active session");
    }

    final token = snapshot.data!['current_token'] as String?;
    if (token == null) return Text("Waiting for token...");

    return QrImageView(
      data: token,
      version: QrVersions.auto,
      size: 300,
    );
  },
)
```

### 3. Edge cases

| Scenario | Behavior |
|---|---|
| **Wi-Fi drops for 10 seconds** | Firestore SDK queues the missed token. On reconnect, it fires with the latest `current_token`. The QR jumps to the current token (one frame skip is fine — token was already expired anyway). |
| **Session ends** | The `ActiveSessions/{id}` document gets `status: "COMPLETED"`. The snapshot fires with `data['status'] == "COMPLETED"`. Show "Class Complete" screen. |
| **Board boots mid-session** | The listener fires immediately on attach with the current document state. The board gets the *latest* `current_token` without waiting for the next 5-second rotation. |
| **Multiple boards same room** | The room selector query `.where('room_id', isEqualTo: myRoom)` (if using query-based listen) filters correctly. Each board sees only its own session. |

### 4. Security

The Firestore rule already deployed:
```javascript
match /ActiveSessions/{sessionId} {
  allow read: if true;  // Board reads via onSnapshot
  allow write: if false;  // Only Admin SDK (Titan) writes
}
```

The `current_token` is a 5-second self-destructing payload. Even if intercepted:
- Token expires in 5 seconds (HMAC validation on Titan rejects it after 3.5s grace)
- The student still needs the matching `device_fingerprint` + GPS position
- The `session_secret` is NEVER in Firestore — it stays in the board's RAM + Titan's Redis

### 5. Migration path

No cutover needed. The server no longer broadcasts WebSockets. The Firestore path is the only delivery channel. Boards that haven't updated their listener yet will show a blank QR until the first Flutter update is deployed.

**Timeline:**
1. Update SmartBoard Flutter app with the `StreamBuilder` / `snapshots()` listener
2. Deploy to all boards (side-loaded or OTA)
3. Within one rotation cycle (5s), every board is receiving tokens via Firestore
