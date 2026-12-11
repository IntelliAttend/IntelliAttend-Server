"""
Unit tests for WhatsApp faculty-PIN delivery.

Covers:
  - phone → OpenWA JID normalization (all common stored formats)
  - PIN message formatting (grouped PIN, IST expiry, do-not-share warning)
  - delivery routing: disabled / faculty_not_found / no_phone_on_file /
    invalid_phone / gateway_error / success
  - the guarantee that the plaintext PIN never appears in logs

No DB or gateway required — contact loading and send_text are monkeypatched.
"""

import logging
import os

# ── Environment ── (must be set BEFORE importing app modules)
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from datetime import UTC, datetime, timedelta

from app.core.config import settings
from app.services import whatsapp_service
from app.services.whatsapp_service import (
    extract_connected_number,
    format_pin_message,
    normalize_number,
    phone_to_jid,
    send_faculty_pin,
    send_whatsapp_text,
)

FUTURE_EXPIRY = datetime.now(UTC) + timedelta(hours=72)
ISO_EXPIRY = FUTURE_EXPIRY.isoformat()


# ── phone_to_jid ─────────────────────────────────────────────────────


class TestPhoneToJid:
    def test_ten_digit_number_gets_default_country_code(self):
        assert phone_to_jid("9876543210") == "919876543210@c.us"

    def test_plus_prefixed_country_code(self):
        assert phone_to_jid("+91 98765 43210") == "919876543210@c.us"

    def test_leading_zero_stripped_then_country_code_added(self):
        assert phone_to_jid("09876543210") == "919876543210@c.us"

    def test_already_country_coded(self):
        assert phone_to_jid("919876543210") == "919876543210@c.us"

    def test_dashes_and_spaces_removed(self):
        assert phone_to_jid("98765-43210") == "919876543210@c.us"

    def test_international_dialout_prefix(self):
        assert phone_to_jid("00919876543210") == "919876543210@c.us"

    def test_custom_country_code(self, monkeypatch):
        monkeypatch.setattr(settings, "WHATSAPP_DEFAULT_COUNTRY_CODE", "44")
        assert phone_to_jid("07911123456") == "447911123456@c.us"

    def test_empty_and_none(self):
        assert phone_to_jid("") is None
        assert phone_to_jid(None) is None
        assert phone_to_jid("   ") is None

    def test_non_numeric(self):
        assert phone_to_jid("not-a-phone") is None

    def test_too_short(self):
        assert phone_to_jid("12345") is None

    def test_too_long(self):
        assert phone_to_jid("91987654321098765432") is None


# ── format_pin_message ───────────────────────────────────────────────


class TestFormatPinMessage:
    def test_contains_grouped_pin_name_expiry(self):
        msg = format_pin_message("Priya Sharma", "482917", FUTURE_EXPIRY)
        assert "*482 917*" in msg
        assert "Priya Sharma" in msg
        assert "IST" in msg
        assert "Do not share" in msg
        assert settings.APP_NAME in msg

    def test_accepts_iso_string(self):
        # 11:30 naive-UTC == 17:00 IST
        msg = format_pin_message("Priya", "123456", "2026-09-06T11:30:00")
        assert "*123 456*" in msg
        assert "05:00 PM" in msg

    def test_pin_grouped_not_raw(self):
        # The PIN must appear as grouped digits (readable), never raw
        msg = format_pin_message("Priya", "482917", FUTURE_EXPIRY)
        assert "482917" not in msg
        assert "482 917" in msg


# ── send_faculty_pin ─────────────────────────────────────────────────


def _enable(monkeypatch):
    monkeypatch.setattr(settings, "OPENWA_ENABLED", True)
    monkeypatch.setattr(settings, "PIN_WHATSAPP_ENABLED", True)


class TestSendFacultyPin:
    async def test_disabled_skips_send(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENWA_ENABLED", False)
        sent = []

        async def _fake_send(chat_id, text):
            sent.append((chat_id, text))
            return {"ok": True}

        monkeypatch.setattr(whatsapp_service, "send_text", _fake_send)

        result = await send_faculty_pin(
            "f@school.edu", "482917", ISO_EXPIRY, faculty_name="A", phone="9876543210"
        )
        assert result == {"delivered": False, "reason": "disabled", "masked_phone": None}
        assert sent == []

    async def test_pin_whatsapp_kill_switch(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENWA_ENABLED", True)
        monkeypatch.setattr(settings, "PIN_WHATSAPP_ENABLED", False)

        result = await send_faculty_pin("f@school.edu", "482917", ISO_EXPIRY)
        assert result["delivered"] is False
        assert result["reason"] == "disabled"

    async def test_no_phone_on_file(self, monkeypatch):
        _enable(monkeypatch)

        async def _fake_contact(fid):
            return ("Priya Sharma", None)

        monkeypatch.setattr(whatsapp_service, "_get_faculty_contact", _fake_contact)

        result = await send_faculty_pin("f@school.edu", "482917", ISO_EXPIRY)
        assert result == {
            "delivered": False,
            "reason": "no_phone_on_file",
            "masked_phone": None,
        }

    async def test_faculty_not_found(self, monkeypatch):
        _enable(monkeypatch)

        async def _fake_contact(fid):
            return (None, None)

        monkeypatch.setattr(whatsapp_service, "_get_faculty_contact", _fake_contact)

        result = await send_faculty_pin("ghost@school.edu", "482917", ISO_EXPIRY)
        assert result["reason"] == "faculty_not_found"

    async def test_invalid_phone(self, monkeypatch):
        _enable(monkeypatch)

        result = await send_faculty_pin(
            "f@school.edu", "482917", ISO_EXPIRY, faculty_name="A", phone="abc"
        )
        assert result["delivered"] is False
        assert result["reason"] == "invalid_phone"
        assert result["masked_phone"] == "***"

    async def test_gateway_error_never_logs_pin_or_phone(self, monkeypatch, caplog):
        _enable(monkeypatch)

        async def _fake_send(chat_id, text):
            return None  # gateway failure

        monkeypatch.setattr(whatsapp_service, "send_text", _fake_send)

        with caplog.at_level(logging.DEBUG, logger="app.services.whatsapp_service"):
            result = await send_faculty_pin(
                "f@school.edu", "482917", ISO_EXPIRY, faculty_name="A", phone="9876543210"
            )

        assert result == {
            "delivered": False,
            "reason": "gateway_error",
            "masked_phone": "***210",
        }
        assert "482917" not in caplog.text  # plaintext PIN never logged
        assert "9876543210" not in caplog.text  # full phone never logged

    async def test_success_sends_formatted_message(self, monkeypatch):
        _enable(monkeypatch)
        sent = {}

        async def _fake_contact(fid):
            return ("Priya Sharma", "9876543210")

        async def _fake_send(chat_id, text):
            sent["chat_id"] = chat_id
            sent["text"] = text
            return {"id": "msg-1"}

        monkeypatch.setattr(whatsapp_service, "_get_faculty_contact", _fake_contact)
        monkeypatch.setattr(whatsapp_service, "send_text", _fake_send)

        result = await send_faculty_pin(
            "f@school.edu", "482917", ISO_EXPIRY, faculty_name="Priya Sharma"
        )

        assert result["delivered"] is True
        assert result["reason"] is None
        assert sent["chat_id"] == "919876543210@c.us"
        assert "*482 917*" in sent["text"]
        assert "Priya Sharma" in sent["text"]
        assert "Do not share" in sent["text"]

    async def test_contact_loaded_from_db_when_not_passed(self, monkeypatch):
        _enable(monkeypatch)
        sent = {}

        async def _fake_contact(fid):
            assert fid == "f@school.edu"
            return ("Ravi Kumar", "+91 99999 11111")

        async def _fake_send(chat_id, text):
            sent["chat_id"] = chat_id
            return {"id": "msg-2"}

        monkeypatch.setattr(whatsapp_service, "_get_faculty_contact", _fake_contact)
        monkeypatch.setattr(whatsapp_service, "send_text", _fake_send)

        result = await send_faculty_pin("f@school.edu", "111222", ISO_EXPIRY)

        assert result["delivered"] is True
        assert sent["chat_id"] == "919999911111@c.us"


# ── regression guard: pin_service untouched behaviour ────────────────


class TestNormalizeNumber:
    def test_agrees_with_phone_to_jid_for_all_formats(self):
        for raw in ("9876543210", "+91 98765 43210", "09876543210", "919876543210"):
            assert normalize_number(raw) == "919876543210"
            assert phone_to_jid(raw) == "919876543210@c.us"

    def test_company_number(self):
        assert normalize_number("+91 94936 15849") == "919493615849"

    def test_invalid_inputs(self):
        assert normalize_number("abc") is None
        assert normalize_number("") is None
        assert normalize_number(None) is None
        assert normalize_number("12345") is None


class TestExtractConnectedNumber:
    """The gateway session's number must be findable across payload variants."""

    def test_me_dict_with_user(self):
        info = {"me": {"user": "9493615849", "server": "c.us"}, "status": "connected"}
        assert extract_connected_number(info) == "9493615849"

    def test_me_string_jid(self):
        assert extract_connected_number({"me": "9493615849@c.us"}) == "9493615849@c.us"

    def test_wid_fallback(self):
        assert extract_connected_number({"wid": {"user": "9493615849"}}) == "9493615849"

    def test_flat_number_fallback(self):
        assert extract_connected_number({"number": "9493615849"}) == "9493615849"

    def test_absent(self):
        assert extract_connected_number({"status": "connected"}) is None


# ── regression guard: pin_service untouched behaviour ────────────────


# ── send_whatsapp_text (ad-hoc admin message) ────────────────────────


class TestSendWhatsappText:
    async def test_disabled_skips_send(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENWA_ENABLED", False)
        sent = []

        async def _fake_send(chat_id, text):
            sent.append((chat_id, text))
            return {"ok": True}

        monkeypatch.setattr(whatsapp_service, "send_text", _fake_send)

        result = await send_whatsapp_text("9876543210", "Hello parents")
        assert result["delivered"] is False
        assert result["reason"] == "disabled"
        assert sent == []

    async def test_invalid_phone_skips_send(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENWA_ENABLED", True)
        result = await send_whatsapp_text("not-a-phone", "Hello")
        assert result["delivered"] is False
        assert result["reason"] == "invalid_phone"

    async def test_gateway_error(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENWA_ENABLED", True)

        async def _fake_send(chat_id, text):
            return None

        monkeypatch.setattr(whatsapp_service, "send_text", _fake_send)
        result = await send_whatsapp_text("9876543210", "Hello")
        assert result["delivered"] is False
        assert result["reason"] == "gateway_error"

    async def test_success_sends_to_individual_jid(self, monkeypatch):
        monkeypatch.setattr(settings, "OPENWA_ENABLED", True)
        sent = []

        async def _fake_send(chat_id, text):
            sent.append((chat_id, text))
            return {"ok": True, "id": "wamid.1"}

        monkeypatch.setattr(whatsapp_service, "send_text", _fake_send)
        result = await send_whatsapp_text("+91 98765-43210", "Fee reminder")
        assert result["delivered"] is True
        assert result["reason"] is None
        assert result["masked_phone"] == "***210"
        assert sent == [("919876543210@c.us", "Fee reminder")]


class TestPinServiceConstants:
    def test_pin_length_and_no_ttl(self):
        from app.services.pin_service import PIN_LENGTH

        assert PIN_LENGTH == 6
        # PINs no longer expire by TTL; they persist until faculty changes them.
        import app.services.pin_service as pin_service

        assert not hasattr(pin_service, "PIN_TTL_HOURS")
