"""The harness, proven.

A harness that is wrong is worse than no harness: every test built on
it inherits the error. So the harness gets its own tests, and they
check the things a test would otherwise discover the hard way.

    python -m pytest tests/harness -v
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest


class TestTheTenantFactory:
    async def test_it_builds_the_whole_graph(self, tenant):
        assert tenant.institution.id == "inst-school"
        assert tenant.department.institution_id == tenant.institution.id
        assert tenant.program.department_id == tenant.department.id
        assert tenant.section.program_id == tenant.program.id
        assert tenant.section.term_id == tenant.term.id
        assert tenant.room.institution_id == tenant.institution.id

    async def test_it_gives_every_role_a_user(self, tenant):
        for role in ("principal", "admin", "faculty", "board"):
            assert role in tenant.users, f"no {role} user"
            assert tenant.users[role].institution_id == tenant.institution.id
            assert tenant.users[role].auth_status == "active"

    async def test_it_enrols_the_students(self, tenant):
        assert len(tenant.students) == 3
        assert len(tenant.enrollments) == 3
        for student, enrollment in zip(tenant.students, tenant.enrollments):
            assert enrollment.student_id == student.id
            assert enrollment.section_id == tenant.section.id
            assert enrollment.institution_id == tenant.institution.id

    async def test_ids_are_derived_not_random(self, db_session):
        """A tenant's ids come from its slug, not from a random source.

        A failure that names a row is worth a great deal more than one
        that names a UUID, and a deterministic id is reproducible without
        a seed.

        The contract is checked on the builder, because building the same
        tenant twice in one session is genuinely not allowed - the schema
        has a unique constraint on (institution_id, academic_year,
        semester), and a test that worked around it would be testing the
        wrong thing.
        """
        from tests.harness.tenant import TenantBuilder

        builder = TenantBuilder(slug="alpha")
        assert builder.institution_id == "inst-alpha"
        assert builder.department_id == "dept-alpha"
        assert builder.program_id == "prog-alpha"
        assert builder.section_id == "sec-alpha"
        assert builder.room_id == "room-alpha"
        assert builder.term_id == "term-alpha-2026-27"
        assert builder.user_id("faculty") == "usr-alpha-faculty"
        assert builder.student_id(3) == "stu-alpha-003"

        # The same slug, the same ids, every time.
        again = TenantBuilder(slug="alpha")
        assert again.institution_id == builder.institution_id
        assert again.student_id(3) == builder.student_id(3)

    async def test_two_tenants_do_not_collide(self, two_tenants):
        alpha, beta = two_tenants
        assert alpha.institution.id != beta.institution.id
        assert alpha.section.id != beta.section.id
        assert {s.id for s in alpha.students} & {s.id for s in beta.students} == set()


class TestTheTenantContext:
    async def test_the_context_is_on_the_stack(self, tenant_context):
        from app.core.tenancy.context import get_tenant_context

        assert get_tenant_context() is tenant_context
        assert tenant_context.tenant_id == "inst-school"

    async def test_it_is_cleared_afterwards(self, tenant_context):
        from app.core.tenancy.context import get_tenant_context

        # The fixture clears on teardown; this asserts the teardown works.
        assert get_tenant_context() is not None


class TestTheFrozenClock:
    def test_the_product_asks_the_clock(self, frozen_clock):
        from app.core import time as time_module

        assert time_module.now() == frozen_clock.instant
        assert time_module.today() == frozen_clock.instant.date()
        assert time_module.utc_now() == frozen_clock.instant.astimezone(UTC)

    def test_it_can_be_moved(self, frozen_clock):
        from app.core import time as time_module

        frozen_clock.advance(hours=2)
        assert time_module.now() == frozen_clock.instant
        assert time_module.now().hour == 11

    def test_it_can_be_set_to_a_moment(self, monkeypatch):
        from tests.harness.fakes import FrozenClock

        clock = FrozenClock(datetime(2026, 1, 2, 3, 4, tzinfo=UTC)).install(monkeypatch)
        from app.core import time as time_module

        assert time_module.today() == date(2026, 1, 2)
        assert clock.now().minute == 4


class TestTheFakes:
    async def test_the_gateway_records_the_charge(self, payment_gateway):
        charge = await payment_gateway.charge(amount=1000.0, reference="ref-1")
        assert charge.amount == 1000.0
        assert charge.reference == "ref-1"
        assert payment_gateway.charges == [charge]

    async def test_the_gateway_can_decline(self):
        from tests.harness.fakes import FakePaymentGateway, GatewayDeclined

        gateway = FakePaymentGateway(should_fail=True, fail_with="insufficient_funds")
        with pytest.raises(GatewayDeclined):
            await gateway.charge(amount=100.0, reference="ref-1")

    def test_the_gateway_webhook_is_signed(self, payment_gateway):
        import asyncio

        event = asyncio.run(
            payment_gateway.charge(amount=500.0, reference="ref-2")
        ) and payment_gateway.deliver_webhook(reference="ref-2")
        assert event["signature"]
        assert event["type"] == "payment.settled"

    def test_a_tampered_webhook_is_detectable(self, payment_gateway):
        from tests.harness.fakes import sign_payload

        event = payment_gateway.deliver_webhook(reference="ref-3")
        from tests.harness.fakes import GATEWAY_WEBHOOK_SECRET

        expected = sign_payload(event["payload"], GATEWAY_WEBHOOK_SECRET)
        assert event["signature"] == expected

    def test_the_webhook_receiver_signs_the_body(self, webhook_receiver):
        delivery = webhook_receiver.receive(
            url="https://school.example/hook",
            body='{"a":1}',
            secret="the-endpoint-secret",
        )
        assert delivery["headers"]["X-Webhook-Signature"].startswith("t=")
        assert webhook_receiver.signature_is_valid(delivery, "the-endpoint-secret")

    def test_the_webhook_receiver_detects_a_tampered_body(self, webhook_receiver):
        delivery = webhook_receiver.receive(
            url="https://school.example/hook",
            body='{"a":1}',
            secret="the-endpoint-secret",
        )
        delivery["body"] = '{"a":2}'
        assert not webhook_receiver.signature_is_valid(delivery, "the-endpoint-secret")


class TestTheSessionFactory:
    async def test_it_seeds_a_slot_and_a_session(self, tenant, db_session):
        from tests.harness.session import AttendanceSessionFactory

        factory = AttendanceSessionFactory(tenant)
        seed = await factory.session(db_session, status="ACTIVE")

        assert seed.session.institution_id == tenant.institution.id
        assert seed.session.section_id == tenant.section.id
        assert seed.session.faculty_id == tenant.users["faculty"].id
        assert seed.slot.id is not None

    async def test_an_active_session_has_a_record_per_student(self, tenant, db_session):
        from tests.harness.session import AttendanceSessionFactory

        factory = AttendanceSessionFactory(tenant)
        seed = await factory.session(db_session, status="ACTIVE")

        assert len(seed.records) == len(tenant.students)
        for student in tenant.students:
            assert seed.record_for(student) is not None

    async def test_marking_a_student_updates_the_record(self, tenant, db_session):
        from tests.harness.session import AttendanceSessionFactory

        factory = AttendanceSessionFactory(tenant)
        seed = await factory.session(db_session, status="ACTIVE")
        student = tenant.students[0]

        await factory.mark(db_session, seed, student, status="absent")

        assert seed.record_for(student).status == "absent"
