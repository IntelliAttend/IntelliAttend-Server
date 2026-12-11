"""
Unit tests for guardian phone OTP (admissions) and the WhatsApp template catalog.

No DB or gateway required — Redis and the WhatsApp/SMS senders are faked.
Covers: code stored hashed (never plain), WhatsApp-first delivery with SMS
fallback, wrong-code lockout, single-use consumption, template rendering.
"""

import hashlib
import os

# ── Environment ── (must be set BEFORE importing app modules)
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

import pytest

from app.core import redis as redis_core
from app.services import guardian_otp_service
from app.services.guardian_otp_service import (
    GuardianOtpError,
    send_guardian_otp,
    verify_guardian_otp,
)
from app.services.whatsapp_templates import list_templates, render_template


class FakeRedis:
    """Minimal async stand-in for the decode_responses=True client."""

    def __init__(self):
        self.store: dict[str, str] = {}

    async def set(self, key, value, ex=None):
        self.store[key] = str(value)
        return True

    async def get(self, key):
        return self.store.get(key)

    async def delete(self, *keys):
        for key in keys:
            self.store.pop(key, None)
        return len(keys)

    async def incr(self, key):
        self.store[key] = str(int(self.store.get(key, "0")) + 1)
        return int(self.store[key])

    async def expire(self, key, ttl):
        return key in self.store


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(redis_core, "redis_client", fake)
    return fake


def _whatsapp_ok(monkeypatch, sent):
    async def _fake_send(phone, text):
        sent.append((phone, text))
        return {"delivered": True, "reason": None, "masked_phone": "***210"}

    monkeypatch.setattr(guardian_otp_service, "send_whatsapp_text", _fake_send)


def _whatsapp_disabled(monkeypatch):
    async def _fake_send(phone, text):
        return {"delivered": False, "reason": "disabled", "masked_phone": None}

    monkeypatch.setattr(guardian_otp_service, "send_whatsapp_text", _fake_send)


# ── send_guardian_otp ────────────────────────────────────────────────


class TestSendGuardianOtp:
    async def test_sends_code_via_whatsapp_and_stores_only_its_hash(
        self, monkeypatch, fake_redis
    ):
        sent = []
        _whatsapp_ok(monkeypatch, sent)

        result = await send_guardian_otp("+91 98765-43210")

        assert result["sent"] is True
        assert result["channel"] == "whatsapp"
        assert result["masked_phone"] == "***210"
        code = result["code"]
        assert len(code) == 6 and code.isdigit()
        # The message carries the code; the store carries only its hash.
        assert sent[0][1].startswith(f"{code} is your verification code")
        assert code not in fake_redis.store.values()
        assert hashlib.sha256(code.encode()).hexdigest() in fake_redis.store.values()

    async def test_falls_back_to_sms_when_whatsapp_unavailable(
        self, monkeypatch, fake_redis
    ):
        _whatsapp_disabled(monkeypatch)

        async def _fake_sms(**kwargs):
            assert kwargs["event"] == "guardian_otp"
            return {"id": "1", "status": "sent", "phone": kwargs["phone"]}

        monkeypatch.setattr(
            guardian_otp_service.MessagingService, "send_sms", staticmethod(_fake_sms)
        )

        result = await send_guardian_otp("9876543210")
        assert result["sent"] is True
        assert result["channel"] == "sms"

    async def test_invalid_phone_rejected(self, fake_redis):
        with pytest.raises(GuardianOtpError) as exc:
            await send_guardian_otp("not-a-phone")
        assert exc.value.reason == "invalid_phone"

    async def test_unavailable_when_redis_down(self, monkeypatch):
        monkeypatch.setattr(redis_core, "redis_client", None)
        with pytest.raises(GuardianOtpError) as exc:
            await send_guardian_otp("9876543210")
        assert exc.value.reason == "unavailable"


# ── verify_guardian_otp ──────────────────────────────────────────────


class TestVerifyGuardianOtp:
    async def test_correct_code_verifies_once(self, monkeypatch, fake_redis):
        _whatsapp_ok(monkeypatch, [])
        sent = await send_guardian_otp("9876543210")
        code = sent["code"]

        verified_at = await verify_guardian_otp("9876543210", code)
        assert verified_at  # ISO timestamp returned for the audit trail

        # Consumed: the same code cannot verify twice.
        with pytest.raises(GuardianOtpError) as exc:
            await verify_guardian_otp("9876543210", code)
        assert exc.value.reason == "invalid_or_expired"

    async def test_wrong_code_counts_toward_lockout(self, monkeypatch, fake_redis):
        _whatsapp_ok(monkeypatch, [])
        await send_guardian_otp("9876543210")

        for _ in range(5):
            with pytest.raises(GuardianOtpError):
                await verify_guardian_otp("9876543210", "000000")

        with pytest.raises(GuardianOtpError) as exc:
            await verify_guardian_otp("9876543210", "000000")
        assert exc.value.reason == "too_many_attempts"

    async def test_no_code_sent_is_invalid(self, fake_redis):
        with pytest.raises(GuardianOtpError) as exc:
            await verify_guardian_otp("9876543210", "123456")
        assert exc.value.reason == "invalid_or_expired"


# ── template catalog ─────────────────────────────────────────────────


class TestWhatsappTemplates:
    def test_catalog_has_auth_and_utility_templates(self):
        templates = {t["key"]: t for t in list_templates()}
        assert templates["guardian_otp"]["category"] == "authentication"
        for key in ("absence_alert", "exam_alert", "holiday_notice", "fee_due_reminder"):
            assert templates[key]["category"] == "utility"
            assert templates[key]["status"] == "draft"

    def test_render_substitutes_variables_in_order(self):
        text = render_template("absence_alert", ["Asha", "11 Dec 2026", "5-B"])
        assert text == (
            "Asha was marked absent on 11 Dec 2026 (5-B). "
            "Reply to this message if you have any questions."
        )

    def test_render_rejects_wrong_variable_count(self):
        with pytest.raises(ValueError):
            render_template("absence_alert", ["Asha"])

    def test_render_rejects_unknown_key(self):
        with pytest.raises(ValueError):
            render_template("marketing_blast", ["x"])
