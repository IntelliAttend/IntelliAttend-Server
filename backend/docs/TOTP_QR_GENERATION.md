# TOTP QR Code Generation — SmartBoard Offline Token Engine

## Overview

Server-side token rotation has been **eliminated**. The SmartBoard generates QR codes locally using a **signed timestamp payload** — embedding its own Unix timestamp inside the QR code and cryptographically signing it with HMAC-SHA256. Titan only validates; it never generates QR tokens after T-0.

### Why Signed Timestamp (vs epoch-windowed TOTP)

| Property | Epoch-Windowed (legacy) | Signed Timestamp (current) |
|---|---|---|
| QR payload | `HMAC(secret, floor(now/5s))` — bare 64-char hash | `"timestamp\|" + HMAC(secret, str(timestamp))` |
| Network tolerance | 3-slot window (~15s) centered on **receive time** — penalizes latency | `abs(server_time - qr_timestamp) ≤ 15s` — decoupled from network delay |
| Window-boundary bug | QR at epoch 1, received at epoch 3 → epoch 1 not in [2,3,4] → rejected | Timestamp embedded in payload → no boundary dependency |
| Clock drift | Handled by ±1 epoch window (±5s) | Handled by symmetric 15s age window (±15s) |
| Server validation | 3 HMAC attempts per scan | 1 HMAC attempt per scan — 3x CPU savings |

### Before vs After

| Before (Server Rotation) | After (TOTP) |
|---|---|
| APScheduler runs every 5s on Titan | Zero server-side work during session |
| Firestore write every 5s per session | Zero Firestore writes for token delivery |
| SmartBoard listens via `on_snapshot` | SmartBoard computes tokens locally |
| Token delivery breaks if network is slow | QR generation continues even if Wi-Fi drops |
| 14,400+ Firestore writes/day | Zero writes |

---

## Algorithm

```
payload = "{unix_timestamp}|{hmac_hexdigest}"

Where:
  hmac_hexdigest = HMAC-SHA256(
      key    = normalize(session_secret),
      data   = str(unix_timestamp),
  ).hexdigest()  → 64-character hex string

  normalize(secret) = secret.lower().replace("-", "")
```

**Example QR output:** `1715318400|a8f5b9c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d7e8f9`

---

## SmartBoard Implementation (Flutter/Dart)

### TOTP Engine

```dart
import 'dart:convert';
import 'package:crypto/crypto.dart';

class TOTPEngine {
  /// Generate a signed timestamp QR payload.
  ///
  /// Format: "{unix_seconds}|{HMAC-SHA256(secret, unix_seconds)}"
  /// The embedded timestamp lets Titan decouple crypto validation from
  /// network arrival time — no epoch-window boundary issues.
  static String generateSignedPayload(String sessionSecret, {int? timestampS}) {
    final now = timestampS ?? (DateTime.now().millisecondsSinceEpoch / 1000).floor();

    final normalizedSecret = sessionSecret
        .toLowerCase()
        .replaceAll('-', '');

    final key = utf8.encode(normalizedSecret);
    final message = utf8.encode(now.toString());

    final hmacSha256 = Hmac(sha256, key);
    final digest = hmacSha256.convert(message);

    return '$now|${hex.encode(digest.bytes)}';
  }
}
```

### QR Widget

```dart
class QrDisplay extends StatefulWidget {
  final String sessionSecret;
  QrDisplay({required this.sessionSecret});

  @override
  State<QrDisplay> createState() => _QrDisplayState();
}

class _QrDisplayState extends State<QrDisplay> {
  late Timer _timer;
  String _currentPayload = '';

  @override
  void initState() {
    super.initState();
    _refreshPayload();
    _timer = Timer.periodic(Duration(seconds: 1), (_) => _refreshPayload());
  }

  void _refreshPayload() {
    final newPayload = TOTPEngine.generateSignedPayload(widget.sessionSecret);
    if (newPayload != _currentPayload) {
      setState(() => _currentPayload = newPayload);
    }
  }

  @override
  void dispose() {
    _timer.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_currentPayload.isEmpty) {
      return Text("Waiting for session...");
    }
    return QrImageView(
      data: _currentPayload,
      version: QrVersions.auto,
      size: 300,
    );
  }
}
```

---

## Titan Validation (Server-Side)

See `app/utils/totp_validator.py`:

### Gate 1 of the Trust Engine — Cryptographic Integrity & Temporal Aperture

```python
class TOTPValidator:
    MAX_QR_AGE_SECONDS = 15  # symmetric age window

    @staticmethod
    def validate_token(secret, token, current_timestamp_ms=None):
        # Auto-detect: "|" → signed timestamp, else → legacy epoch-windowed
        if "|" in token:
            return TOTPValidator._validate_signed_timestamp(
                secret, token, server_time_s,
            )
        return TOTPValidator._validate_epoch_window(
            secret, token, current_timestamp_ms,
        )

    @staticmethod
    def _validate_signed_timestamp(secret, token, server_time_s):
        # 1. Split payload: "timestamp|hash"
        raw_ts, provided_hash = token.split("|", 1)
        qr_timestamp = int(raw_ts)

        # 2. Symmetric time window — forgives network latency + clock drift
        if abs(server_time_s - qr_timestamp) > MAX_QR_AGE_SECONDS:
            return False  # too old or NTP drift

        # 3. HMAC verification — constant-time comparison
        expected = HMAC-SHA256(normalize(secret), str(qr_timestamp)).hexdigest()
        return hmac.compare_digest(expected, provided_hash)
```

### Why the 15-second window is secure

| Attack | Defense |
|---|---|
| WhatsApp relay (10-20s transfer) | Age check: `abs(server - qr) > 15s` → rejects stale QRs |
| Time-machine (client clock manipulation) | Titan uses **only** the QR's embedded timestamp + Titan's own clock |
| Replay within 15s window | SADD idempotency — student can only mark present once |
| Brute-force rainbow table | Rate limiting (3 scans/10s) + HMAC session_secret unknown to student |
| Forged payload | HMAC-SHA256 requires the session_secret — never in Firestore, only in Redis RAM |

---

## Threat Matrix

### Category 1: Physical & Spatial Attacks

| Scenario | Attack | Defense |
|---|---|---|
| WhatsApp Relay | Photo of QR sent to dorm group | Time (15s age kills relay), GPS (100m geofence), Device binding |
| GPS Spoofer | Mock location app | OS-level attestation (SafetyNet/DeviceCheck) |
| Emulator Farm | 20 Android emulators scanning | Hardware TEE — emulators can't replicate secure keystore |

### Category 2: Cryptographic & Temporal Exploits

| Scenario | Attack | Defense |
|---|---|---|
| Time Machine | Student sets phone clock to past | Titan ignores client time — uses QR embedded timestamp only |
| Math Forger | Python script generating fake `timestamp\|hash` | HMAC-SHA256 requires session_secret — brute-force infeasible |
| Session Replay (≤15s) | Replay same payload within window | SADD idempotency + rate limiting |

### Category 3: Infrastructure & Edge Cases

| Scenario | Attack | Defense |
|---|---|---|
| Database Breach | Firestore credentials stolen | Split-knowledge: session_secret never in Firestore, only in Redis |
| API DDoS | 10,000 req/s to /scan | Gate 1 (pure CPU) drops forgeries before Redis I/O |
| Wi-Fi Apocalypse | Fiber cut to building | Offline TOTP: SmartBoard continues generating QRs locally, students use 4G |
| Zombie Class | Professor forgets to end session | Dynamic TTL: Redis auto-evicts session_secret at scheduled end + 15min |
| Redis Breach | Attacker gains Redis access | VPC isolation + in-memory only + session_secret auto-evicts via TTL |

---

## Migration Guide

### Phase 1 (current — SmartBoard must update to signed payload)

The server accepts **both** formats:
- **Signed timestamp (new):** `"1715318400\|a8f5b9c2..."` — validated via `_validate_signed_timestamp()`
- **Epoch-windowed (legacy):** bare 64-char hex hash — validated via `_validate_epoch_window()`

### Phase 2 (after all boards deploy signed timestamp)

Remove the legacy epoch-windowed path from `TOTPValidator._validate_epoch_window()` and the `|` auto-detect in `validate_token()`.

---

## Security Properties

| Property | Guarantee |
|---|---|
| Token validity | 15s max (symmetric age window) |
| Replay protection | SADD idempotency + rate limiting (3/10s) |
| Key material | `session_secret` never in Firestore — only in Redis + SmartBoard RAM |
| Timing attack | `hmac.compare_digest()` — constant-time comparison |
| DDoS resilience | Gate 1 drops forged payloads with pure CPU math — no Redis I/O |
| Offline resilience | SmartBoard generates tokens without network |
| Clock drift tolerance | ±15s symmetric window |
