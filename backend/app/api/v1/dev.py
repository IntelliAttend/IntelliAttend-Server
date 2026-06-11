import asyncio
import json
import logging
import time
from datetime import datetime

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from passlib.context import CryptContext

from app.core.config import settings
from app.services.dev.otp_watch import recent, subscribe, unsubscribe

logger = logging.getLogger(__name__)
pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

router = APIRouter()


def _dev_only():
    if settings.ENVIRONMENT != "development":
        raise HTTPException(status_code=404, detail="Not found")


async def _fetch_user_state(email: str) -> dict:
    state = {"email": email}
    for coll in ("users", "students", "student_profiles"):
        doc = await _db().collection(coll).document(email).get()
        if doc.exists:
            d = doc.to_dict()
            state[coll] = {
                "account_status": d.get("account_status"),
                "is_registered": d.get("is_registered"),
                "firebase_uid": d.get("firebase_uid"),
                "device_id": d.get("device_id"),
                "device_fingerprint": d.get("device_fingerprint"),
                "pin_verified_at": str(d.get("pin_verified_at", "")) if d.get("pin_verified_at") else None,
                "has_password": bool(d.get("password_hash")),
            }
        else:
            state[coll] = None
    try:
        from firebase_admin import auth as firebase_auth
        fb = firebase_auth.get_user_by_email(email)
        state["firebase_auth"] = {"uid": fb.uid, "exists": True}
    except Exception:
        state["firebase_auth"] = {"exists": False}
    return state


def _db():
    from app.core.firebase import db
    return db


def _normalize(identifier: str) -> str:
    raw = identifier.strip().lower().replace("@mrcet.ac.in", "")
    return f"{raw}@mrcet.ac.in"


@router.get("")
async def dev_dashboard():
    _dev_only()
    return HTMLResponse(_DASHBOARD_HTML)


@router.get("/user-state")
async def dev_user_state(identifier: str):
    _dev_only()
    email = _normalize(identifier)
    return await _fetch_user_state(email)


@router.post("/reset-user")
async def dev_reset_user(identifier: str = Body(...), password: str = Body("1234567890")):
    _dev_only()
    from app.core.firebase import db
    from firebase_admin import auth as firebase_auth
    from google.cloud.firestore import FieldFilter

    email = _normalize(identifier)
    before = await _fetch_user_state(email)

    # Delete Firebase Auth user
    try:
        fb = firebase_auth.get_user_by_email(email)
        firebase_auth.delete_user(fb.uid)
    except firebase_auth.UserNotFoundError:
        pass
    except Exception as e:
        logger.warning("Firebase delete failed: %s", e)

    # Reset docs
    password_hash = pwd_context.hash(password)
    reset = {
        "device_id": None,
        "device_fingerprint": None,
        "device_brand": None,
        "device_model": None,
        "device_manufacturer": None,
        "os_version": None,
        "is_rooted": False,
        "biometrics_enabled": False,
        "firebase_uid": None,
        "pin_verified_at": None,
        "last_device_registration_at": None,
        "account_status": "PENDING_REGISTRATION",
        "is_registered": False,
        "password_hash": password_hash,
        "updated_at": datetime.utcnow(),
    }
    for coll in ("users", "students", "student_profiles"):
        ref = db.collection(coll).document(email)
        doc = await ref.get()
        if doc.exists:
            await ref.update(reset)
        else:
            await ref.set({"email": email, "role": "student", "created_at": datetime.utcnow(), **reset})

    # Clear Redis OTPs
    try:
        from app.core.redis import redis_client
        if redis_client:
            keys = await redis_client.keys(f"otp:auth:*:{email}")
            if keys:
                await redis_client.delete(*keys)
    except Exception:
        pass

    after = await _fetch_user_state(email)
    return {"success": True, "email": email, "password": password, "before": before, "after": after}


@router.get("/otp/events")
async def otp_watch_events(limit: int = 50):
    _dev_only()
    return recent(limit=limit)


@router.get("/otp/stream")
async def otp_watch_stream(request: Request):
    _dev_only()
    async def event_stream():
        q = subscribe()
        try:
            for event in reversed(recent(limit=20)):
                yield f"data: {json.dumps(event)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(q.get(), timeout=5)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield f": keepalive {time.time()}\n\n"
        finally:
            unsubscribe(q)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


_DASHBOARD_HTML = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>IntelliAttend Pilot Dashboard</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    background: #0f172a; color: #e2e8f0; padding: 20px;
    max-width: 1200px; margin: 0 auto;
  }
  .header { display: flex; align-items: center; gap: 12px; margin-bottom: 24px; }
  .header h1 { font-size: 22px; font-weight: 700; }
  .badge {
    font-size: 10px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em;
    background: #1e293b; color: #94a3b8; padding: 3px 8px; border-radius: 4px;
  }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 16px; }
  @media (max-width: 800px) { .grid { grid-template-columns: 1fr; } }
  .card {
    background: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 16px;
  }
  .card h2 { font-size: 14px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em;
             color: #94a3b8; margin-bottom: 12px; }
  .card h2 .hint { font-weight: 400; text-transform: none; color: #64748b; font-size: 12px; }

  /* Form */
  .field { margin-bottom: 10px; }
  .field label { display: block; font-size: 12px; color: #94a3b8; margin-bottom: 4px; }
  .field input, .field select {
    width: 100%; padding: 8px 10px; border-radius: 6px; border: 1px solid #475569;
    background: #0f172a; color: #e2e8f0; font-size: 14px; font-family: inherit;
  }
  .field input:focus { outline: none; border-color: #3b82f6; }
  .btn-row { display: flex; gap: 8px; margin-top: 4px; }
  .btn {
    padding: 8px 16px; border: none; border-radius: 6px; font-size: 13px;
    font-weight: 600; cursor: pointer; font-family: inherit;
  }
  .btn:disabled { opacity: .5; cursor: not-allowed; }
  .btn-primary { background: #2563eb; color: #fff; }
  .btn-primary:hover:not(:disabled) { background: #3b82f6; }
  .btn-danger { background: #dc2626; color: #fff; }
  .btn-danger:hover:not(:disabled) { background: #ef4444; }
  .btn-sm { padding: 5px 10px; font-size: 11px; }

  /* Messages — always visible when populated */
  .msg {
    padding: 12px 14px; border-radius: 6px; font-size: 13px; margin-top: 10px;
    display: none; white-space: pre-wrap; font-family: 'SF Mono', 'Fira Code', monospace;
    line-height: 1.6; max-height: 400px; overflow-y: auto; border: 2px solid transparent;
  }
  .msg.show { display: block; }
  .msg.success { background: #064e3b; border-color: #059669; color: #6ee7b7; }
  .msg.error { background: #450a0a; border-color: #dc2626; color: #fca5a5; }
  .msg.info { background: #1e3a5f; border-color: #3b82f6; color: #93c5fd; }
  .msg .key { color: #facc15; font-weight: 600; }
  .msg .val-null { color: #64748b; font-style: italic; }
  .msg .val-set { color: #4ade80; font-weight: 600; }

  /* OTP table */
  .otp-scroll { max-height: 320px; overflow-y: auto; }
  .otp-scroll::-webkit-scrollbar { width: 4px; }
  .otp-scroll::-webkit-scrollbar-thumb { background: #475569; border-radius: 2px; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th {
    text-align: left; padding: 6px 8px; font-size: 10px; font-weight: 600;
    text-transform: uppercase; letter-spacing: .04em; color: #64748b;
    background: #0f172a; border-bottom: 1px solid #334155; position: sticky; top: 0;
  }
  td { padding: 6px 8px; border-bottom: 1px solid #1e293b; font-variant-numeric: tabular-nums; }
  tr:hover td { background: #334155; }
  .otp-code { font-family: 'SF Mono', 'Fira Code', monospace; font-size: 15px; font-weight: 700; letter-spacing: 2px; color: #facc15; }
  .purpose-tag {
    display: inline-block; padding: 1px 6px; border-radius: 3px; font-size: 10px; font-weight: 500;
  }
  .purpose-tag.registration { background: #1e3a5f; color: #60a5fa; }
  .purpose-tag.password_reset { background: #3b1f3b; color: #c084fc; }
  .purpose-tag.board { background: #1a3b2e; color: #4ade80; }
  .time-col { color: #94a3b8; white-space: nowrap; }
  .status-line { display: flex; align-items: center; gap: 6px; font-size: 12px; color: #64748b; margin-bottom: 10px; }
  .dot { width: 7px; height: 7px; border-radius: 50%; display: inline-block; }
  .dot.live { background: #22c55e; }
  .dot.paused { background: #eab308; }
  .empty-otp { text-align: center; padding: 24px; color: #475569; font-size: 13px; }
</style>
</head>
<body>

<div class="header">
  <h1>IntelliAttend Pilot</h1>
  <span class="badge">dev</span>
  <span class="badge" id="envBadge"></span>
</div>

<!-- Toast notification -->
<div id="toast"></div>

<div class="grid">

  <!-- Left column -->
  <div>

    <!-- OTP Watch -->
    <div class="card" style="margin-bottom: 16px;">
      <h2>OTP Watch <span class="hint">— live</span></h2>
      <div class="status-line">
        <span class="dot live" id="otpDot"></span>
        <span id="otpStatus">Connected</span>
      </div>
      <div class="otp-scroll">
        <table>
          <thead><tr><th>Time</th><th>User</th><th>OTP</th><th>Purpose</th></tr></thead>
          <tbody id="otpBody"></tbody>
        </table>
        <div class="empty-otp" id="otpEmpty">Waiting for OTPs...</div>
      </div>
    </div>

    <!-- User State -->
    <div class="card">
      <h2>Check User</h2>
      <div class="field">
        <label>Roll number or Email</label>
        <input type="text" id="checkInput" placeholder="e.g. 23n31a6645" />
      </div>
      <div class="btn-row">
        <button class="btn btn-primary btn-sm" id="checkBtn">Check State</button>
      </div>
      <div class="msg info" id="checkMsg"></div>
    </div>

  </div>

  <!-- Right column -->
  <div>

    <!-- Reset User -->
    <div class="card" style="margin-bottom: 16px;">
      <h2>Reset User <span class="hint">— factory reset to PENDING_REGISTRATION</span></h2>
      <div class="field">
        <label>Roll number or Email</label>
        <input type="text" id="resetInput" placeholder="e.g. 23n31a6645" />
      </div>
      <div class="field">
        <label>New password</label>
        <input type="text" id="resetPassword" value="1234567890" />
      </div>
      <div class="btn-row">
        <button class="btn btn-danger btn-sm" id="resetBtn">Reset User</button>
      </div>
      <div class="msg success" id="resetMsg"></div>
    </div>

  </div>
</div>

<script>
const API = '/api/v1/dev';

// ── Utilities ──
function esc(s) { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

function jsonColorize(obj) {
  let html = '';
  for (const [k, v] of Object.entries(obj)) {
    let val;
    if (v === null || v === undefined) val = '<span class="val-null">null</span>';
    else if (typeof v === 'boolean') val = v ? '<span class="val-set">true</span>' : '<span class="val-null">false</span>';
    else if (typeof v === 'object') {
      if (v.exists !== undefined) val = v.exists ? '<span class="val-set">EXISTS</span>' : '<span class="val-null">not found</span>';
      else val = esc(JSON.stringify(v));
    }
    else val = esc(String(v));
    html += `<span class="key">${esc(k)}</span>: ${val}\n`;
  }
  return html;
}

// ── OTP Watch ──
const otpBody = document.getElementById('otpBody');
const otpStatus = document.getElementById('otpStatus');
const otpDot = document.getElementById('otpDot');
const otpEmpty = document.getElementById('otpEmpty');

function purposeClass(p) {
  if (!p) return '';
  if (p.includes('Registration')) return 'registration';
  if (p.includes('Password')) return 'password_reset';
  if (p.includes('Board')) return 'board';
  return '';
}

function fmtTime(ts) {
  return new Date(ts * 1000).toLocaleTimeString('en-IN', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function addOtpRow(e) {
  otpEmpty.style.display = 'none';
  const tr = document.createElement('tr');
  tr.innerHTML = `
    <td class="time-col">${fmtTime(e.timestamp)}</td>
    <td>${esc(e.user_id)}</td>
    <td><span class="otp-code">${esc(e.otp)}</span></td>
    <td><span class="purpose-tag ${purposeClass(e.purpose)}">${esc(e.purpose || '—')}</span></td>
  `;
  otpBody.prepend(tr);
  if (otpBody.children.length > 100) otpBody.lastChild.remove();
}

fetch(`${API}/otp/events`)
  .then(r => r.json())
  .then(events => { events.reverse().forEach(addOtpRow); });

const evtSource = new EventSource(`${API}/otp/stream`);
evtSource.onmessage = e => {
  if (e.data) {
    addOtpRow(JSON.parse(e.data));
    otpStatus.textContent = 'Live';
    otpDot.className = 'dot live';
  }
};
evtSource.onerror = () => {
  otpStatus.textContent = 'Reconnecting...';
  otpDot.className = 'dot paused';
};

// ── Check User ──
async function checkUser() {
  const el = document.getElementById('checkInput');
  const msg = document.getElementById('checkMsg');
  const val = el.value.trim();
  if (!val) return;
  msg.className = 'msg info show';
  msg.textContent = 'Loading...';
  try {
    const r = await fetch(`${API}/user-state?identifier=${encodeURIComponent(val)}`);
    if (!r.ok) { msg.className = 'msg error show'; msg.textContent = `Error ${r.status}: ${(await r.json()).detail}`; return; }
    const data = await r.json();
    let html = '';
    for (const [coll, state] of Object.entries(data)) {
      if (coll === 'email') continue;
      html += `── ${coll} ──\n`;
      if (state === null) { html += '  <not found>\n'; continue; }
      html += jsonColorize(state);
    }
    msg.className = 'msg info show';
    msg.innerHTML = html;
  } catch (e) {
    msg.className = 'msg error show';
    msg.textContent = String(e);
  }
}

// ── Reset User ──
async function resetUser() {
  const identEl = document.getElementById('resetInput');
  const pwEl = document.getElementById('resetPassword');
  const msg = document.getElementById('resetMsg');
  const ident = identEl.value.trim();
  const pw = pwEl.value.trim() || '1234567890';
  if (!ident) return;

  msg.className = 'msg info show';
  msg.textContent = `Resetting ${ident}...`;

  try {
    const r = await fetch(`${API}/reset-user`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ identifier: ident, password: pw }),
    });
    if (!r.ok) {
      msg.className = 'msg error show';
      msg.textContent = `Error ${r.status}: ${JSON.stringify(await r.json(), null, 2)}`;
      return;
    }
    const data = await r.json();
    let html = `✅ Reset complete for ${esc(data.email)}\nPassword: ${esc(data.password)}\n\n── BEFORE ──\n`;
    for (const [coll, state] of Object.entries(data.before)) {
      if (coll === 'email') continue;
      html += `${coll}:\n`;
      if (state === null) { html += '  <not found>\n'; continue; }
      html += jsonColorize(state);
    }
    html += `\n── AFTER ──\n`;
    for (const [coll, state] of Object.entries(data.after)) {
      if (coll === 'email') continue;
      html += `${coll}:\n`;
      if (state === null) { html += '  <not found>\n'; continue; }
      html += jsonColorize(state);
    }
    msg.className = 'msg success show';
    msg.innerHTML = html;
  } catch (e) {
    msg.className = 'msg error show';
    msg.textContent = String(e);
  }
}

// Button clicks + Enter key on inputs
document.getElementById('checkBtn').addEventListener('click', checkUser);
document.getElementById('resetBtn').addEventListener('click', resetUser);
document.getElementById('checkInput').addEventListener('keydown', e => { if (e.key === 'Enter') checkUser(); });
document.getElementById('resetInput').addEventListener('keydown', e => { if (e.key === 'Enter') resetUser(); });
</script>
</body>
</html>
"""
