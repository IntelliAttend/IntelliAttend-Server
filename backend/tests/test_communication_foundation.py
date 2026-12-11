"""
Communication foundation: super-admin settings (institution_modules.config)
→ plan fallback → enforcement in the send paths.

Covers: merge precedence (institution override beats plan quota, defaults
on/unlimited), channel-disabled and quota-exceeded blocking, SMS→quota
accounting via the delivery log, and the settings write path.
"""

import os

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

import pytest

from app.models.institution_module import InstitutionModule
from app.models.messaging import SmsMessage
from app.services.messaging_service import (
    CommunicationBlockedError,
    MessagingService,
    merge_communication_config,
)

INST = "inst-school"


@pytest.fixture
async def module_row(db_session):
    row = InstitutionModule(
        institution_id=INST,
        module_code="notifications",
        access_mode="active",
        enabled=True,
        config={},
    )
    db_session.add(row)
    await db_session.flush()
    return row


# ── merge precedence (pure) ───────────────────────────────────────────


class TestMergeConfig:
    def test_defaults_all_on_unlimited(self):
        eff = merge_communication_config(None, {})
        assert eff["channels"] == {
            "whatsapp": True,
            "sms": True,
            "email": True,
            "app": True,
        }
        assert eff["quotas"] == {
            "whatsapp_messages": None,
            "sms_messages": None,
            "email_messages": None,
        }

    def test_institution_override_beats_plan_quota(self):
        cfg = {
            "communication": {
                "channels": {"email": False},
                "quotas": {"sms_messages": 50},
            }
        }
        eff = merge_communication_config(cfg, {"sms_messages": 500, "whatsapp_messages": 9})
        assert eff["channels"]["email"] is False
        assert eff["channels"]["sms"] is True
        assert eff["quotas"]["sms_messages"] == 50
        assert eff["quotas"]["whatsapp_messages"] == 9

    def test_negative_and_bool_quotas_fall_back_to_plan(self):
        cfg = {"communication": {"quotas": {"sms_messages": -1, "email_messages": True}}}
        eff = merge_communication_config(cfg, {"sms_messages": 7, "email_messages": 3})
        assert eff["quotas"]["sms_messages"] == 7
        assert eff["quotas"]["email_messages"] == 3


# ── enforcement + usage (db) ──────────────────────────────────────────


class TestEnforcement:
    async def test_channel_disabled_blocks(self, db_session, module_row, tenant_context):
        await MessagingService.set_communication_settings(
            db_session, institution_id=INST, channels={"sms": False}
        )
        with pytest.raises(CommunicationBlockedError) as exc:
            await MessagingService.assert_can_send(db_session, INST, "sms")
        assert exc.value.reason == "channel_disabled"

    async def test_quota_exceeded_blocks_and_exempt_passes(
        self, db_session, module_row, tenant_context
    ):
        await MessagingService.set_communication_settings(
            db_session, institution_id=INST, quotas={"sms_messages": 1}
        )
        db_session.add(
            SmsMessage(
                institution_id=INST,
                phone="9876543210",
                body="hi",
                status="sent",
            )
        )
        await db_session.flush()

        with pytest.raises(CommunicationBlockedError) as exc:
            await MessagingService.assert_can_send(db_session, INST, "sms")
        assert exc.value.reason == "quota_exceeded"
        assert exc.value.limit == 1 and exc.value.used == 1

        # Auth-critical sends (guardian OTP) are quota-exempt.
        await MessagingService.assert_can_send(
            db_session, INST, "sms", quota_exempt=True
        )

    async def test_failed_attempts_do_not_consume_quota(
        self, db_session, module_row, tenant_context
    ):
        await MessagingService.set_communication_settings(
            db_session, institution_id=INST, quotas={"sms_messages": 1}
        )
        db_session.add(
            SmsMessage(
                institution_id=INST, phone="9876543210", body="hi", status="failed"
            )
        )
        await db_session.flush()
        await MessagingService.assert_can_send(db_session, INST, "sms")

    async def test_status_reports_usage_and_limit(
        self, db_session, module_row, tenant_context
    ):
        await MessagingService.set_communication_settings(
            db_session, institution_id=INST, quotas={"whatsapp_messages": 100}
        )
        payload = await MessagingService.communication_status(db_session, INST)
        assert payload["channels"]["whatsapp"]["limit"] == 100
        assert payload["channels"]["whatsapp"]["used_this_month"] == 0
        assert payload["channels"]["email"]["enabled"] is True

    async def test_set_rejects_unknown_channel_and_resource(
        self, db_session, module_row, tenant_context
    ):
        from app.services.messaging_service import MessagingError

        with pytest.raises(MessagingError):
            await MessagingService.set_communication_settings(
                db_session, institution_id=INST, channels={"pigeon": True}
            )
        with pytest.raises(MessagingError):
            await MessagingService.set_communication_settings(
                db_session, institution_id=INST, quotas={"pigeons": 3}
            )

    async def test_send_sms_blocked_when_channel_off(
        self, db_session, module_row, tenant_context
    ):
        await MessagingService.set_communication_settings(
            db_session, institution_id=INST, channels={"sms": False}
        )
        with pytest.raises(CommunicationBlockedError):
            await MessagingService.send_sms(
                phone="9876543210", body="hi", session=db_session
            )

    async def test_send_email_logs_and_sends(self, db_session, module_row, tenant_context):
        class FakeGateway:
            name = "fake"

            async def send(self, recipient, subject, body):
                return {"status": "sent", "provider": "fake", "provider_message_id": None}

        result = await MessagingService.send_email(
            recipient="parent@example.com",
            subject="Holiday tomorrow",
            body="School closed",
            session=db_session,
            gateway=FakeGateway(),
        )
        assert result["status"] == "sent"
        usage = await MessagingService.monthly_usage(db_session, INST)
        assert usage["email"] == 1
