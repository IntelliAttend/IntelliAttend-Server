"""
Fast IATT token validator — <10ms per token.

Reads session from Redis, derives SmartBoard's half2 using hardware_id,
validates HMAC-SHA256(session_secret, base64_payload)[:16].

Usage:
    python verify_iatt.py IATT::<b64_payload>::<signature>
    python verify_iatt.py --batch < tokens.txt
"""
import base64
import hashlib
import hmac
import json
import sys
import time

import redis as redis_lib

_r = None
def _redis():
    global _r
    if _r is None:
        _r = redis_lib.Redis(host="localhost", port=6379, db=0, decode_responses=True)
    return _r

# Known SmartBoards: board_id -> hardware_id (populated from smart_boards collection)
HARDWARE_IDS = {"IASB-4208": "24b7fc146fc07bb785558998dbc2848b26b6e93629f3cc05299ac4223fb209df"}


def verify(token: str) -> dict:
    t0 = time.perf_counter_ns()

    parts = token.strip().split("::")
    if len(parts) != 3 or parts[0] != "IATT":
        return {"valid": False, "error": "bad format"}

    _, b64, sig = parts
    try:
        payload_raw = base64.b64decode(b64).decode()
    except Exception:
        return {"valid": False, "error": "bad base64"}

    fields = payload_raw.split("|")
    session_id = fields[0]

    # Redis lookup (~1ms)
    data = _redis().get(f"session:{session_id}")
    if not data:
        return {"valid": False, "error": f"session {session_id} not found", "payload": payload_raw}

    session = json.loads(data)
    secret = session.get("session_secret")
    if not secret:
        return {"valid": False, "error": "no session_secret", "payload": payload_raw}

    half1 = secret[:22]

    # Try hardware_id derivation for each known SmartBoard
    board_id = session.get("smart_board_id", "")
    hw_id = HARDWARE_IDS.get(board_id)
    candidates = [hw_id, board_id, "IASB-4208", "24b7fc146fc07bb785558998dbc2848b26b6e93629f3cc05299ac4223fb209df"]
    for cid in candidates:
        if not cid:
            continue
        h2 = hmac.new(cid.encode(), half1.encode(), hashlib.sha256).hexdigest()[:16]
        full = half1 + h2
        expected = hmac.new(full.encode(), b64.encode(), hashlib.sha256).hexdigest()
        if expected[:16] == sig:
            elapsed = (time.perf_counter_ns() - t0) / 1_000_000
            return {"valid": True, "session_id": session_id, "board_id": board_id, "ms": elapsed}

    elapsed = (time.perf_counter_ns() - t0) / 1_000_000
    return {"valid": False, "error": "HMAC mismatch", "session_id": session_id, "payload": payload_raw, "ms": elapsed}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--batch":
        for line in sys.stdin:
            line = line.strip()
            if line:
                r = verify(line)
                s = "✅" if r["valid"] else "❌"
                print(f"{s} {r.get('session_id','?'):22s} {r.get('ms',0):6.1f}ms  {r.get('error','ok')}")
    elif len(sys.argv) > 1:
        r = verify("".join(sys.argv[1:]))
        s = "✅ VALID" if r["valid"] else "❌ INVALID"
        print(f"{s}  ({r.get('ms',0):.1f}ms)")
        for k, v in r.items():
            if k != "valid":
                print(f"  {k}: {v}")
    else:
        print("Usage: python verify_iatt.py IATT::<b64>::<sig>")
