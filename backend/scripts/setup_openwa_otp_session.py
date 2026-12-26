#!/usr/bin/env python3
"""Bootstrap the OpenWA WhatsApp session used for admission guardian OTPs.

One-time operator script (run from ``backend/``)::

    OPENWA_API_KEY=... python scripts/setup_openwa_otp_session.py

or point ``OPENWA_API_KEY_FILE`` at the gateway's ``data/.api-key`` file.

What it does:

1. Finds (or creates) the ``intelliattend-otp`` session on the gateway.
2. Starts it if it is not running.
3. Prints the session UUID to set as ``OPENWA_SESSION_ID`` on the server.
4. If the session needs pairing, saves the QR code PNG (``--qr-out``).

Scanning the QR with the dedicated sender number (WhatsApp -> Linked
devices) is a manual step only a human with the phone can do; re-run the
script afterwards to confirm the status reaches ``ready``. Exit codes:
0 = ready, 2 = awaiting QR scan, 1 = error. The API key is never printed.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def _request(
    base_url: str, api_key: str, method: str, path: str, body: dict | None = None
) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json", "X-API-Key": api_key},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"message": raw[:300]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=os.environ.get("OPENWA_API_URL", "http://localhost:2785"))
    parser.add_argument("--name", default="intelliattend-otp")
    parser.add_argument("--qr-out", default="openwa-otp-qr.png")
    args = parser.parse_args()

    api_key = os.environ.get("OPENWA_API_KEY", "")
    key_file = os.environ.get("OPENWA_API_KEY_FILE", "")
    if not api_key and key_file:
        api_key = Path(key_file).read_text().strip()
    if not api_key:
        print("OPENWA_API_KEY (or OPENWA_API_KEY_FILE) is required", file=sys.stderr)
        return 1

    status, sessions = _request(args.base_url, api_key, "GET", f"/api/sessions?name={args.name}")
    if status != 200:
        print(f"GET /api/sessions failed: HTTP {status} {sessions.get('message', '')}", file=sys.stderr)
        return 1
    session = next(
        (s for s in sessions if isinstance(s, dict) and s.get("name") == args.name), None
    )
    if session is None:
        status, session = _request(
            args.base_url, api_key, "POST", "/api/sessions", {"name": args.name}
        )
        if status != 201:
            print(f"POST /api/sessions failed: HTTP {status} {session.get('message', '')}", file=sys.stderr)
            return 1
        print(f"Created session {args.name!r}")
    session_id = str(session.get("id", ""))
    if not session_id:
        print("Gateway response carried no session id", file=sys.stderr)
        return 1

    state = str(session.get("status", ""))
    if state in ("", "created", "disconnected", "failed"):
        status, body = _request(
            args.base_url, api_key, "POST", f"/api/sessions/{session_id}/start"
        )
        if status == 400 and "already" in str(body.get("message", "")).lower():
            pass  # already starting/started — status poll below decides
        elif status != 200:
            print(f"POST start failed: HTTP {status} {body.get('message', '')}", file=sys.stderr)
            return 1

    status, current = _request(args.base_url, api_key, "GET", f"/api/sessions/{session_id}")
    state = str(current.get("status", state)) if status == 200 else state
    print(f"OPENWA_SESSION_ID={session_id}")
    print(f"session={args.name} status={state}")
    print("Set OPENWA_SESSION_ID above (UUID, not the name) in the server .env, with OPENWA_ENABLED=true.")

    if state == "ready":
        print("Session is paired and ready to send.")
        return 0
    if state in ("qr_ready", "authenticating", "initializing", "created"):
        status, qr = _request(args.base_url, api_key, "GET", f"/api/sessions/{session_id}/qr")
        qr_code = qr.get("qrCode") or qr.get("qr_code") or ""
        if status == 200 and qr_code:
            if "," in qr_code:
                qr_code = qr_code.split(",", 1)[1]
            Path(args.qr_out).write_bytes(base64.b64decode(qr_code))
            print(f"QR saved to {args.qr_out} — scan it with the dedicated sender number")
            print("(WhatsApp -> Settings -> Linked devices -> Link a device).")
            print("QR codes expire/rotate; re-run this script for a fresh one, then re-run to confirm 'ready'.")
        else:
            print("QR not ready yet; wait a few seconds and re-run this script.")
        return 2
    print(f"Session is in state {state!r}; check OpenWA dashboard logs.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
