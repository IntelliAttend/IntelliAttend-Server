# SmartBoard Implementation Guide: Alphanumeric Offline Ignition (v4.1)

This guide provides the deterministic logic required for the SmartBoard (Flutter/Dart) to verify 6-digit alphanumeric ignition codes **completely offline**.

## 1. The Mathematical Protocol
The SmartBoard must use the `room_secret` (shipped in the 4-month snapshot) to verify input codes. The math must match the Python server implementation exactly.

### Required Inputs:
- `room_secret`: From the room metadata in the local vault.
- `date_str`: Current date in `YYYY-MM-DD` format (e.g., "2026-04-16").
- `slot_id`: The ID of the current timetable slot (e.g., "mon_0900_cse_a").

### Algorithm:
1.  **Compose Message**: `message = lowercase("${date_str}|${slot_id}")`
2.  **Calculate HMAC**: `digest = HMAC-SHA256(key: room_secret, message: message)`
3.  **Extract Integer**: Take the **first 8 bytes** of the digest and convert to a 64-bit Big-Endian integer.
4.  **Base36 Truncation**:
    - `modulo_val = integer % (36^6)`
    - Convert `modulo_val` to a 6-character string using the alphabet: `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ`.

---

## 2. Shared Reference Implementation (Dart/Flutter)

```dart
import 'dart:convert';
import 'dart:math';
import 'package:crypto/crypto.dart';

class HandshakeEngine {
  static const String alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";

  static String generateIgnitionCode(String roomSecret, String dateStr, String slotId) {
    // 1. Message Composition
    final message = "$dateStr|$slotId".toLowerCase();
    final key = utf8.encode(roomSecret.trim().toLowerCase());
    final bytes = utf8.encode(message);

    // 2. HMAC-SHA256
    final hmacSha256 = Hmac(sha256, key);
    final digest = hmacSha256.convert(bytes);
    
    // 3. Extract 8-byte Integer
    // Convert first 8 bytes to a BigInt
    BigInt val = BigInt.zero;
    for (int i = 0; i < 8; i++) {
        val = (val << 8) | BigInt.from(digest.bytes[i]);
    }

    // 4. Base36 Encoding (6 digits)
    BigInt limit = BigInt.from(pow(36, 6));
    BigInt temp = val % limit;
    
    List<String> result = [];
    for (int i = 0; i < 6; i++) {
        int index = (temp % BigInt.from(36)).toInt();
        result.add(alphabet[index]);
        temp = temp ~/ BigInt.from(36);
    }
    
    return result.reversed.join();
  }
}
```

---

## 3. Workflow for Offline Substitution
1.  Board is Offline.
2.  Faculty clicks **"Substitution Mode"**.
3.  Board shows the current Date and Slot ID to the Faculty (for reference).
4.  Faculty enters the 6-digit code received from their phone.
5.  Board runs `generateIgnitionCode`.
6.  If `input == calculated`, the Board **Locally Ignites**:
    - Starts the 3.5s QR Rotation.
    - Captures scans into the **Isar Local Vault**.
    - Marks scans with the `slot_id` and `timestamp`.

## 4. Sync-Back Phase
When internet returns:
1.  Board calls `POST /api/v1/board/sync-vault`.
2.  Server receives the scans.
3.  Server sees it was an "Offline Ignition" for Slot X.
4.  Server checks its own `timetable_overrides` and maps the scans to the correct **Substitute Professor**.
