"""FeeService - structures, agreements, collection, refunds, and the ledger.

The rule that shapes this module: **there is no stored "due" column.**

Dues are computed: agreed - paid - adjustments. A stored due goes stale the
moment a receipt lands, and every school that has been burned by a stale
balance sheet learns this the hard way. So the ledger always recomputes.

What a student owes is therefore always explainable:

    agreed   from the agreement snapshot (per head)
    paid     from the receipts (allocated to a head, or general)
    adjusted from waivers and legacy corrections
    due      agreed - paid - adjusted

Stages of the spine this serves: Stage 2 (fee agreement and first payment)
and the refund path that runs alongside it.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.outbox import Outbox
from app.core.tenancy.repository import guard_fetch_or_none, scope_select, stamp_instance
from app.core.workflow import WorkflowEngine
from app.models.fee import (
    FeeAdjustment,
    FeeAgreement,
    FeeAgreementLine,
    FeeFirm,
    FeeHead,
    FeeInstalment,
    FeeReceipt,
    FeeRefund,
    FeeStructure,
    FeeStructureLine,
)
from app.services.system.document_series_service import DocumentSeriesService

logger = logging.getLogger(__name__)

RECEIPT_SERIES = "fee_receipt"
REFUND_WORKFLOW = "fee.refund"


class FeeError(Exception):
    """Base class for fee failures."""


class FeeNotFoundError(FeeError):
    """No firm, head, structure, agreement or receipt matched."""


class FeeStateError(FeeError):
    """The requested operation is not legal in the current state."""


def _round(value: float) -> float:
    """Money to two decimals. Repeated float sums drift without this."""
    return round(float(value or 0) + 1e-9, 2)


class FeeService:
    """Stateless helpers over the fee tables."""

    # ------------------------------------------------------------------
    # catalogue
    # ------------------------------------------------------------------
    @staticmethod
    async def create_firm(
        *,
        code: str,
        name: str,
        description: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await FeeService._create_firm_in(
                session, code=code, name=name, description=description
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._create_firm_in(
                own, code=code, name=name, description=description
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_firm_in(
        session: AsyncSession, *, code: str, name: str, description: str | None
    ) -> dict[str, Any]:
        existing = (
            await session.execute(
                scope_select(select(FeeFirm).where(FeeFirm.code == code), FeeFirm)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise FeeStateError(f"A fee firm with code {code!r} already exists")
        firm = FeeFirm(code=code, name=name, description=description, is_active=True)
        stamp_instance(firm)
        session.add(firm)
        await session.flush()
        return {"id": firm.id, "code": firm.code, "name": firm.name}

    @staticmethod
    async def create_head(
        *,
        firm_code: str,
        code: str,
        name: str,
        recurrence: str = "once",
        is_mandatory: bool = True,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await FeeService._create_head_in(
                session,
                firm_code=firm_code,
                code=code,
                name=name,
                recurrence=recurrence,
                is_mandatory=is_mandatory,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._create_head_in(
                own,
                firm_code=firm_code,
                code=code,
                name=name,
                recurrence=recurrence,
                is_mandatory=is_mandatory,
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_head_in(
        session: AsyncSession,
        *,
        firm_code: str,
        code: str,
        name: str,
        recurrence: str,
        is_mandatory: bool,
    ) -> dict[str, Any]:
        firm = (
            await session.execute(
                scope_select(select(FeeFirm).where(FeeFirm.code == firm_code), FeeFirm)
            )
        ).scalar_one_or_none()
        if firm is None:
            raise FeeNotFoundError(f"No fee firm {firm_code!r}")
        head = FeeHead(
            firm_id=firm.id,
            code=code,
            name=name,
            recurrence=recurrence,
            is_mandatory=is_mandatory,
            is_active=True,
        )
        stamp_instance(head)
        session.add(head)
        await session.flush()
        return {"id": head.id, "code": head.code, "name": head.name, "firm": firm_code}

    @staticmethod
    async def list_structures(
        session: AsyncSession,
    ) -> list[dict[str, Any]]:
        """Every fee structure, with its total."""
        from app.models.fee import FeeStructureLine

        structures = list(
            (
                await session.execute(
                    scope_select(
                        select(FeeStructure).where(FeeStructure.is_active.is_(True)),
                        FeeStructure,
                    )
                )
            )
            .scalars()
            .all()
        )
        out: list[dict[str, Any]] = []
        for structure in structures:
            lines = list(
                (
                    await session.execute(
                        scope_select(
                            select(FeeStructureLine).where(
                                FeeStructureLine.structure_id == structure.id
                            ),
                            FeeStructureLine,
                        )
                    )
                )
                .scalars()
                .all()
            )
            out.append(
                {
                    "id": structure.id,
                    "code": structure.code,
                    "name": structure.name,
                    "programme_id": structure.programme_id,
                    "campus_id": structure.campus_id,
                    "academic_year": structure.academic_year,
                    "total": _round(sum(float(line.amount or 0) for line in lines)),
                    "line_count": len(lines),
                }
            )
        return out

    @staticmethod
    async def list_catalogue(
        session: AsyncSession,
    ) -> dict[str, list[dict[str, Any]]]:
        firms = list(
            (
                await session.execute(
                    scope_select(select(FeeFirm).where(FeeFirm.is_active.is_(True)), FeeFirm)
                )
            )
            .scalars()
            .all()
        )
        heads = list(
            (
                await session.execute(
                    scope_select(select(FeeHead).where(FeeHead.is_active.is_(True)), FeeHead)
                )
            )
            .scalars()
            .all()
        )
        by_firm: dict[str, list[dict[str, Any]]] = {}
        for h in heads:
            by_firm.setdefault(h.firm_id, []).append(
                {
                    "id": h.id,
                    "code": h.code,
                    "name": h.name,
                    "recurrence": h.recurrence,
                    "is_mandatory": h.is_mandatory,
                }
            )
        return {
            "firms": [
                {
                    "id": f.id,
                    "code": f.code,
                    "name": f.name,
                    "description": f.description,
                    "heads": by_firm.get(f.id, []),
                }
                for f in firms
            ]
        }

    # ------------------------------------------------------------------
    # structures
    # ------------------------------------------------------------------
    @staticmethod
    async def _generate_instalments(
        session: AsyncSession,
        agreement: FeeAgreement,
        template_lines: list[FeeStructureLine],
    ) -> list[FeeInstalment]:
        """One instalment per period of each head's recurrence.

        ``once`` produces one instalment with no due date; ``term`` two;
        ``month`` three; ``year`` one dated at the fiscal year end. Amounts
        are split evenly and rounded so the sum equals the agreed amount.
        """
        counts = {"once": 1, "term": 2, "month": 3, "year": 1}
        created: list[FeeInstalment] = []
        year_start = int(str(agreement.academic_year)[:4])
        for line in template_lines:
            head = guard_fetch_or_none(await session.get(FeeHead, line.head_id))
            recurrence = getattr(head, "recurrence", "once") if head else "once"
            n = counts.get(recurrence, 1)
            base = _round(line.amount / n)
            for seq in range(1, n + 1):
                due = None
                if recurrence == "term":
                    due = date(year_start, 7 if seq == 1 else 1, 1)
                elif recurrence == "month":
                    due = date(year_start, 7 + (seq - 1) * 3, 1)
                    if due.month > 12:
                        due = date(year_start + 1, due.month - 12, 1)
                elif recurrence == "year":
                    due = date(year_start + 1, 6, 30)
                amount = base
                if seq == n:  # last instalment absorbs rounding residue
                    amount = _round(line.amount - base * (n - 1))
                row = FeeInstalment(
                    institution_id=agreement.institution_id,
                    agreement_id=agreement.id, head_id=line.head_id,
                    sequence=seq, due_date=due, amount=amount,
                )
                stamp_instance(row)
                session.add(row)
                created.append(row)
        await session.flush()
        return created

    @staticmethod
    async def revise_structure(
        *,
        structure_id: str,
        lines: list[dict[str, Any]],
        name: str | None = None,
        effective_from: date | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Close the old structure and open a new version (C4).

        Students who already agreed keep their old snapshot. The new version
        is used only by future agreements.
        """
        if session is not None:
            return await FeeService._revise_in(
                session, structure_id=structure_id, lines=lines,
                name=name, effective_from=effective_from,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._revise_in(
                own, structure_id=structure_id, lines=lines,
                name=name, effective_from=effective_from,
            )
            await own.commit()
            return out

    @staticmethod
    async def _revise_in(
        session: AsyncSession,
        *,
        structure_id: str,
        lines: list[dict[str, Any]],
        name: str | None,
        effective_from: date | None,
    ) -> dict[str, Any]:
        old = (
            await session.execute(
                scope_select(select(FeeStructure).where(FeeStructure.id == structure_id), FeeStructure)
            )
        ).scalar_one_or_none()
        if old is None:
            raise FeeNotFoundError(f"No fee structure {structure_id!r}")
        if not lines:
            raise FeeError("A fee structure needs at least one line")

        new = FeeStructure(
            code=old.code,
            name=name or old.name,
            programme_id=old.programme_id,
            campus_id=old.campus_id,
            academic_year=old.academic_year,
            version=old.version + 1,
            effective_from=effective_from,
            is_active=True,
        )
        stamp_instance(new)
        session.add(new)
        await session.flush()

        for spec in lines:
            head_code = str(spec.get("head_code") or spec.get("head_id"))
            head = (
                await session.execute(
                    scope_select(select(FeeHead).where(FeeHead.code == head_code), FeeHead)
                )
            ).scalar_one_or_none()
            if head is None:
                raise FeeNotFoundError(f"No fee head {head_code!r}")
            session.add(FeeStructureLine(structure_id=new.id, head_id=head.id, amount=float(spec.get("amount") or 0)))
        await session.flush()

        old.is_active = False
        old.effective_to = effective_from or date.today()
        old.superseded_by_id = new.id
        await session.flush()
        logger.info("fee structure revised: %s v%s -> v%s", old.code, old.version, new.version)
        return {
            "id": new.id, "code": new.code, "version": new.version,
            "supersedes": old.id, "total": sum(float(s.get("amount") or 0) for s in lines),
        }

    @staticmethod
    async def create_structure(
        *,
        code: str,
        name: str,
        lines: list[dict[str, Any]],
        programme_id: str | None = None,
        campus_id: str | None = None,
        academic_year: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Create a fee template from ``lines`` of {head_code, amount}."""
        if session is not None:
            return await FeeService._create_structure_in(
                session,
                code=code,
                name=name,
                lines=lines,
                programme_id=programme_id,
                campus_id=campus_id,
                academic_year=academic_year,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._create_structure_in(
                own,
                code=code,
                name=name,
                lines=lines,
                programme_id=programme_id,
                campus_id=campus_id,
                academic_year=academic_year,
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_structure_in(
        session: AsyncSession,
        *,
        code: str,
        name: str,
        lines: list[dict[str, Any]],
        programme_id: str | None,
        campus_id: str | None,
        academic_year: str | None,
    ) -> dict[str, Any]:
        if not lines:
            raise FeeError("A fee structure needs at least one line")
        existing = (
            await session.execute(
                scope_select(select(FeeStructure).where(FeeStructure.code == code), FeeStructure)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise FeeStateError(f"A fee structure with code {code!r} already exists")

        structure = FeeStructure(
            code=code,
            name=name,
            programme_id=programme_id,
            campus_id=campus_id,
            academic_year=academic_year,
            is_active=True,
        )
        stamp_instance(structure)
        session.add(structure)
        await session.flush()

        total = 0.0
        for spec in lines:
            head_code = str(spec.get("head_code") or spec.get("head_id"))
            head = (
                await session.execute(
                    scope_select(select(FeeHead).where(FeeHead.code == head_code), FeeHead)
                )
            ).scalar_one_or_none()
            if head is None:
                raise FeeNotFoundError(f"No fee head {head_code!r}")
            amount = float(spec.get("amount") or 0)
            line = FeeStructureLine(structure_id=structure.id, head_id=head.id, amount=amount)
            stamp_instance(line)
            session.add(line)
            total += amount

        await session.flush()
        return {
            "id": structure.id,
            "code": structure.code,
            "name": structure.name,
            "total": _round(total),
            "lines": len(lines),
        }

    # ------------------------------------------------------------------
    # Stage 2 - agreeing what the student owes
    # ------------------------------------------------------------------
    @staticmethod
    async def apply_structure(
        *,
        student_id: str,
        structure_code: str,
        academic_year: str | None = None,
        admission_id: str | None = None,
        agreed_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Apply a fee template to a student, producing an agreement.

        The amounts are copied onto the agreement. If the template changes
        later, the student keeps what they were shown.
        """
        if session is not None:
            return await FeeService._apply_structure_in(
                session,
                student_id=student_id,
                structure_code=structure_code,
                academic_year=academic_year,
                admission_id=admission_id,
                agreed_by=agreed_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._apply_structure_in(
                own,
                student_id=student_id,
                structure_code=structure_code,
                academic_year=academic_year,
                admission_id=admission_id,
                agreed_by=agreed_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _apply_structure_in(
        session: AsyncSession,
        *,
        student_id: str,
        structure_code: str,
        academic_year: str | None,
        admission_id: str | None,
        agreed_by: str | None,
    ) -> dict[str, Any]:
        structure = (
            await session.execute(
                scope_select(
                    select(FeeStructure).where(
                        FeeStructure.code == structure_code,
                        FeeStructure.is_active.is_(True),
                    ),
                    FeeStructure,
                )
            )
        ).scalar_one_or_none()
        if structure is None:
            raise FeeNotFoundError(f"No fee structure {structure_code!r}")

        # A5: the fee year must be a real term of this institution.
        from app.core.academic import AcademicYearError, validate_academic_year

        tenant_id = structure.institution_id
        if not tenant_id:
            raise FeeError("Fee structure has no institution")
        try:
            academic_year = await validate_academic_year(
                session, tenant_id, academic_year or structure.academic_year
            )
        except AcademicYearError as exc:
            raise FeeError(str(exc)) from exc

        # C1: one ACTIVE agreement per student PER ACADEMIC YEAR. A student
        # may have Year 1 = 50,000 and Year 2 = 55,000 at the same time.
        existing = (
            await session.execute(
                scope_select(
                    select(FeeAgreement).where(
                        FeeAgreement.student_id == student_id,
                        FeeAgreement.academic_year == academic_year,
                        FeeAgreement.status == "active",
                    ),
                    FeeAgreement,
                )
            )
        ).scalars().first()
        if existing is not None:
            raise FeeStateError(
                f"Student {student_id!r} already has an active fee agreement "
                f"for {academic_year} ({existing.id}); supersede it before applying another."
            )

        template_lines = list(
            (
                await session.execute(
                    scope_select(select(FeeStructureLine), FeeStructureLine).where(
                        FeeStructureLine.structure_id == structure.id
                    )
                )
            )
            .scalars()
            .all()
        )
        if not template_lines:
            raise FeeStateError(f"Fee structure {structure_code!r} has no lines")

        agreement = FeeAgreement(
            student_id=student_id,
            structure_id=structure.id,
            admission_id=admission_id,
            academic_year=academic_year or structure.academic_year,
            status="active",
            agreed_total=0,
            agreed_by=agreed_by,
            agreed_at=datetime.now(UTC),
        )
        stamp_instance(agreement)
        session.add(agreement)
        await session.flush()

        total = 0.0
        for tl in template_lines:
            line = FeeAgreementLine(
                agreement_id=agreement.id, head_id=tl.head_id, agreed_amount=tl.amount
            )
            stamp_instance(line)
            session.add(line)
            total += tl.amount
        agreement.agreed_total = _round(total)
        await session.flush()

        # C5: turn each head's recurrence into a dated instalment schedule.
        await FeeService._generate_instalments(session, agreement, template_lines)

        await Outbox.publish(
            session,
            event_type="fee.agreed",
            aggregate_type="fee_agreement",
            aggregate_id=agreement.id,
            payload={
                "agreement_id": agreement.id,
                "student_id": student_id,
                "structure_code": structure.code,
                "agreed_total": agreement.agreed_total,
                "admission_id": admission_id,
            },
            dedupe_key=f"fee.agreed:{agreement.id}",
        )

        return {
            "id": agreement.id,
            "student_id": student_id,
            "structure_code": structure.code,
            "agreed_total": agreement.agreed_total,
            "lines": len(template_lines),
        }

    # ------------------------------------------------------------------
    # collection
    # ------------------------------------------------------------------
    @staticmethod
    async def collect(
        *,
        student_id: str,
        amount: float,
        mode: str = "cash",
        head_id: str | None = None,
        agreement_id: str | None = None,
        reference: str | None = None,
        received_from: str | None = None,
        received_by: str | None = None,
        period_label: str | None = None,
        remarks: str | None = None,
        academic_year: str | None = None,
        campus_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Take a payment and issue a receipt.

        ``campus_id`` decides which receipt series the number comes from.
        The caller knows the campus context; when it is not supplied the
        tenant's central series is used.
        """
        if session is not None:
            return await FeeService._collect_in(
                session,
                student_id=student_id,
                amount=amount,
                mode=mode,
                head_id=head_id,
                agreement_id=agreement_id,
                reference=reference,
                received_from=received_from,
                received_by=received_by,
                period_label=period_label,
                remarks=remarks,
                academic_year=academic_year,
                campus_id=campus_id,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._collect_in(
                own,
                student_id=student_id,
                amount=amount,
                mode=mode,
                head_id=head_id,
                agreement_id=agreement_id,
                reference=reference,
                received_from=received_from,
                received_by=received_by,
                period_label=period_label,
                remarks=remarks,
                academic_year=academic_year,
                campus_id=campus_id,
            )
            await own.commit()
            return out

    @staticmethod
    async def _collect_in(
        session: AsyncSession,
        *,
        student_id: str,
        amount: float,
        mode: str,
        head_id: str | None,
        agreement_id: str | None,
        reference: str | None,
        received_from: str | None,
        received_by: str | None,
        period_label: str | None,
        remarks: str | None,
        academic_year: str | None,
        campus_id: str | None,
    ) -> dict[str, Any]:
        if amount <= 0:
            raise FeeError("A receipt amount must be positive")

        if agreement_id is None:
            stmt = select(FeeAgreement).where(
                FeeAgreement.student_id == student_id,
                FeeAgreement.status == "active",
            )
            if academic_year:
                stmt = stmt.where(FeeAgreement.academic_year == academic_year)
            active = (
                await session.execute(scope_select(stmt, FeeAgreement))
            ).scalars().first()
            if active is not None:
                agreement_id = active.id

        # C1/C2: a receipt belongs to exactly one academic year. Derive it
        # from the agreement when the caller did not supply it.
        if academic_year is None and agreement_id is not None:
            agreement = guard_fetch_or_none(await session.get(FeeAgreement, agreement_id))
            if agreement is not None:
                academic_year = agreement.academic_year
        if academic_year is None:
            from app.core.academic import current_academic_year

            academic_year = await current_academic_year(
                session, FeeService._tenant_id(session)
            )
        from app.core.academic import validate_academic_year

        academic_year = await validate_academic_year(
            session, FeeService._tenant_id(session), academic_year
        )

        from app.core.scope import numbering_scope
        from app.core.settings import get_setting

        # The receipt series is scoped the way the tenant scopes its money:
        # per campus, or centrally.
        numbering_mode = str(await get_setting("numbering_scope", session=session))
        scope = (
            numbering_scope(campus_id)
            if numbering_mode == "campus" and campus_id
            else "institution"
        )
        prefix = str(await get_setting("receipt_number_prefix", session=session) or "RCPT")

        number = await DocumentSeriesService.next_number(
            series_key=RECEIPT_SERIES,
            scope_chain=scope,
            prefix=prefix,
            session=session,
        )

        receipt = FeeReceipt(
            student_id=student_id,
            agreement_id=agreement_id,
            head_id=head_id,
            number=number,
            amount=_round(amount),
            mode=mode,
            reference=reference,
            received_from=received_from,
            received_by=received_by,
            received_at=datetime.now(UTC),
            period_label=period_label,
            academic_year=academic_year,
            campus_id=campus_id,
            remarks=remarks,
        )
        stamp_instance(receipt)
        session.add(receipt)
        await session.flush()

        await Outbox.publish(
            session,
            event_type="fee.paid",
            aggregate_type="fee_receipt",
            aggregate_id=receipt.id,
            payload={
                "receipt_id": receipt.id,
                "number": number,
                "student_id": student_id,
                "amount": receipt.amount,
                "mode": mode,
                "head_id": head_id,
            },
            dedupe_key=f"fee.paid:{receipt.id}",
        )

        logger.info("fee receipt %s issued for %s (%s)", number, student_id, receipt.amount)
        return {
            "id": receipt.id,
            "number": number,
            "student_id": student_id,
            "amount": receipt.amount,
            "mode": mode,
            "agreement_id": agreement_id,
            "received_at": receipt.received_at.isoformat(),
        }

    # ------------------------------------------------------------------
    # adjustments
    # ------------------------------------------------------------------
    @staticmethod
    async def adjust(
        *,
        student_id: str,
        amount: float,
        kind: str = "credit",
        head_id: str | None = None,
        agreement_id: str | None = None,
        academic_year: str | None = None,
        reason: str | None = None,
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Record a waiver or other non-payment correction."""
        if kind not in ("credit", "debit"):
            raise FeeError("Adjustment kind must be 'credit' or 'debit'")
        if session is not None:
            return await FeeService._adjust_in(
                session,
                student_id=student_id,
                amount=amount,
                kind=kind,
                head_id=head_id,
                agreement_id=agreement_id,
                academic_year=academic_year,
                reason=reason,
                created_by=created_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._adjust_in(
                own,
                student_id=student_id,
                amount=amount,
                kind=kind,
                head_id=head_id,
                agreement_id=agreement_id,
                academic_year=academic_year,
                reason=reason,
                created_by=created_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _adjust_in(
        session: AsyncSession,
        *,
        student_id: str,
        amount: float,
        kind: str,
        head_id: str | None,
        agreement_id: str | None,
        academic_year: str | None,
        reason: str | None,
        created_by: str | None,
    ) -> dict[str, Any]:
        if academic_year is None and agreement_id is not None:
            agreement = guard_fetch_or_none(await session.get(FeeAgreement, agreement_id))
            if agreement is not None:
                academic_year = agreement.academic_year
        if academic_year is None:
            from app.core.academic import current_academic_year

            academic_year = await current_academic_year(
                session, FeeService._tenant_id(session)
            )
        from app.core.academic import validate_academic_year

        academic_year = await validate_academic_year(
            session, FeeService._tenant_id(session), academic_year
        )
        adjustment = FeeAdjustment(
            student_id=student_id,
            agreement_id=agreement_id,
            head_id=head_id,
            academic_year=academic_year,
            kind=kind,
            amount=_round(amount),
            reason=reason,
            created_by=created_by,
        )
        stamp_instance(adjustment)
        session.add(adjustment)
        await session.flush()
        return {
            "id": adjustment.id,
            "student_id": student_id,
            "kind": kind,
            "amount": adjustment.amount,
            "reason": reason,
        }

    # ------------------------------------------------------------------
    # refunds - always through the workflow
    # ------------------------------------------------------------------
    @staticmethod
    async def request_refund(
        *,
        student_id: str,
        amount: float,
        reason: str | None = None,
        receipt_id: str | None = None,
        head_id: str | None = None,
        agreement_id: str | None = None,
        requested_by: str | None = None,
        actor_capabilities: list[str] | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Raise a refund request and open the ``fee.refund`` workflow."""
        if session is not None:
            return await FeeService._request_refund_in(
                session,
                student_id=student_id,
                amount=amount,
                reason=reason,
                receipt_id=receipt_id,
                head_id=head_id,
                agreement_id=agreement_id,
                requested_by=requested_by,
                actor_capabilities=actor_capabilities,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._request_refund_in(
                own,
                student_id=student_id,
                amount=amount,
                reason=reason,
                receipt_id=receipt_id,
                head_id=head_id,
                agreement_id=agreement_id,
                requested_by=requested_by,
                actor_capabilities=actor_capabilities,
            )
            await own.commit()
            return out

    @staticmethod
    async def _request_refund_in(
        session: AsyncSession,
        *,
        student_id: str,
        amount: float,
        reason: str | None,
        receipt_id: str | None,
        head_id: str | None,
        agreement_id: str | None,
        requested_by: str | None,
        actor_capabilities: list[str] | None,
    ) -> dict[str, Any]:
        if amount <= 0:
            raise FeeError("A refund amount must be positive")

        refund = FeeRefund(
            student_id=student_id,
            agreement_id=agreement_id,
            receipt_id=receipt_id,
            head_id=head_id,
            amount=_round(amount),
            reason=reason,
            status="requested",
            workflow_code=REFUND_WORKFLOW,
            requested_by=requested_by,
            requested_at=datetime.now(UTC),
        )
        stamp_instance(refund)
        session.add(refund)
        await session.flush()

        instance = await WorkflowEngine.start(
            workflow_code=REFUND_WORKFLOW,
            entity_type="fee_refund",
            entity_id=refund.id,
            payload={
                "student_id": student_id,
                "amount": refund.amount,
                "reason": reason,
            },
            created_by=requested_by,
            session=session,
        )
        refund.workflow_instance_id = instance["id"]
        await session.flush()

        return {
            "id": refund.id,
            "student_id": student_id,
            "amount": refund.amount,
            "status": refund.status,
            "workflow_instance_id": instance["id"],
        }

    # ------------------------------------------------------------------
    # the ledger
    # ------------------------------------------------------------------
    @staticmethod
    def _tenant_id(session: AsyncSession) -> str:
        """The tenant of the current request; never a guessed default."""
        from app.core.tenancy.context import get_required_tenant

        ctx = get_required_tenant()
        return ctx.tenant_id

    @staticmethod
    async def ledger(
        session: AsyncSession, student_id: str, *, academic_year: str | None = None
    ) -> dict[str, Any]:
        """What the student owes THIS YEAR, always recomputed.

        agreed - paid - adjusted = due. A year must be supplied when the
        student has agreements in more than one year; otherwise the sums
        would silently combine sessions. When omitted, the current academic
        year is resolved from the tenant's own fiscal setting.
        """
        if academic_year is None:
            from app.core.academic import current_academic_year

            academic_year = await current_academic_year(session, FeeService._tenant_id(session))

        agreements = list(
            (
                await session.execute(
                    scope_select(
                        select(FeeAgreement).where(
                            FeeAgreement.student_id == student_id,
                            FeeAgreement.academic_year == academic_year,
                            FeeAgreement.status == "active",
                        ),
                        FeeAgreement,
                    )
                )
            )
            .scalars()
            .all()
        )
        agreement_ids = [a.id for a in agreements]

        agreed_lines = (
            (
                await session.execute(
                    scope_select(
                        select(FeeAgreementLine).where(
                            FeeAgreementLine.agreement_id.in_(agreement_ids)
                            if agreement_ids
                            else FeeAgreementLine.agreement_id.is_(None)
                        ),
                        FeeAgreementLine,
                    )
                )
            )
            .scalars()
            .all()
            if agreement_ids
            else []
        )

        receipts = list(
            (
                await session.execute(
                    scope_select(
                        select(FeeReceipt)
                        .where(
                            FeeReceipt.student_id == student_id,
                            FeeReceipt.academic_year == academic_year,
                            FeeReceipt.cancelled_at.is_(None),
                        )
                        .order_by(FeeReceipt.received_at, FeeReceipt.id),
                        FeeReceipt,
                    )
                )
            )
            .scalars()
            .all()
        )

        adjustments = list(
            (
                await session.execute(
                    scope_select(
                        select(FeeAdjustment).where(
                            FeeAdjustment.student_id == student_id,
                            FeeAdjustment.academic_year == academic_year,
                        ),
                        FeeAdjustment,
                    )
                )
            )
            .scalars()
            .all()
        )

        head_ids = {l.head_id for l in agreed_lines}
        head_ids |= {r.head_id for r in receipts if r.head_id}
        head_ids |= {a.head_id for a in adjustments if a.head_id}
        heads = {}
        if head_ids:
            rows = (
                await session.execute(
                    scope_select(select(FeeHead).where(FeeHead.id.in_(head_ids)), FeeHead)
                )
            ).scalars().all()
            heads = {h.id: h for h in rows}

        # agreed per head
        agreed_by_head: dict[str, float] = {}
        for line in agreed_lines:
            agreed_by_head[line.head_id] = _round(
                agreed_by_head.get(line.head_id, 0) + line.agreed_amount
            )

        # paid per head (allocated only); unallocated is reported separately
        paid_by_head: dict[str, float] = {}
        unallocated_paid = 0.0
        for r in receipts:
            if r.head_id:
                paid_by_head[r.head_id] = _round(paid_by_head.get(r.head_id, 0) + r.amount)
            else:
                unallocated_paid = _round(unallocated_paid + r.amount)

        # adjustments per head
        credit_by_head: dict[str, float] = {}
        debit_by_head: dict[str, float] = {}
        unallocated_credit = 0.0
        unallocated_debit = 0.0
        for adj in adjustments:
            if adj.kind == "credit":
                if adj.head_id:
                    credit_by_head[adj.head_id] = _round(
                        credit_by_head.get(adj.head_id, 0) + adj.amount
                    )
                else:
                    unallocated_credit = _round(unallocated_credit + adj.amount)
            else:
                if adj.head_id:
                    debit_by_head[adj.head_id] = _round(
                        debit_by_head.get(adj.head_id, 0) + adj.amount
                    )
                else:
                    unallocated_debit = _round(unallocated_debit + adj.amount)

        all_heads = sorted(set(agreed_by_head) | set(paid_by_head) | set(credit_by_head))
        lines_out = []
        for head_id in all_heads:
            head = heads.get(head_id)
            agreed = agreed_by_head.get(head_id, 0.0)
            paid = paid_by_head.get(head_id, 0.0)
            credit = credit_by_head.get(head_id, 0.0)
            debit = debit_by_head.get(head_id, 0.0)
            due = _round(agreed - paid - credit + debit)
            lines_out.append(
                {
                    "head_id": head_id,
                    "head_code": head.code if head else None,
                    "head_name": head.name if head else head_id,
                    "firm_id": head.firm_id if head else None,
                    "agreed": agreed,
                    "paid": paid,
                    "adjusted": _round(credit - debit),
                    "due": due,
                }
            )

        total_agreed = _round(sum(agreed_by_head.values()))
        total_paid = _round(sum(r.amount for r in receipts))
        total_credit = _round(sum(a.amount for a in adjustments if a.kind == "credit"))
        total_debit = _round(sum(a.amount for a in adjustments if a.kind == "debit"))
        total_due = _round(total_agreed - total_paid - total_credit + total_debit)

        return {
            "student_id": student_id,
            "agreements": [
                {
                    "id": a.id,
                    "structure_id": a.structure_id,
                    "academic_year": a.academic_year,
                    "agreed_total": a.agreed_total,
                    "agreed_at": a.agreed_at.isoformat() if a.agreed_at else None,
                }
                for a in agreements
            ],
            "lines": lines_out,
            "totals": {
                "agreed": total_agreed,
                "paid": total_paid,
                "adjusted": _round(total_credit - total_debit),
                "due": total_due,
                "unallocated_paid": unallocated_paid,
                "unallocated_credit": unallocated_credit,
            },
            "receipts": [
                {
                    "id": r.id,
                    "number": r.number,
                    "amount": r.amount,
                    "mode": r.mode,
                    "head_id": r.head_id,
                    "period_label": r.period_label,
                    "received_at": r.received_at.isoformat() if r.received_at else None,
                }
                for r in receipts
            ],
        }

    @staticmethod
    async def due_students(
        session: AsyncSession,
        *,
        limit: int = 200,
        only_with_due: bool = True,
    ) -> list[dict[str, Any]]:
        """Students with dues. The daily dues list a school actually runs."""
        agreements = list(
            (
                await session.execute(
                    scope_select(
                        select(FeeAgreement).where(FeeAgreement.status == "active"),
                        FeeAgreement,
                    )
                )
            )
            .scalars()
            .all()
        )
        out = []
        for a in agreements:
            led = await FeeService.ledger(session, a.student_id)
            if only_with_due and led["totals"]["due"] <= 0:
                continue
            out.append(
                {
                    "student_id": a.student_id,
                    "academic_year": a.academic_year,
                    "agreed": led["totals"]["agreed"],
                    "paid": led["totals"]["paid"],
                    "due": led["totals"]["due"],
                }
            )
            if len(out) >= limit:
                break
        return out

    @staticmethod
    async def roll_over_year(
        session: AsyncSession,
        *,
        from_year: str,
        to_year: str,
        structure_code: str,
        student_ids: list[str] | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Apply the next year's fee to a cohort (C7).

        Idempotent by construction: a student who already has an active
        agreement for ``to_year`` is skipped. The same apply path is used as
        for a single admission, so there is one implementation to audit.
        """
        from app.core.academic import validate_academic_year

        tenant_id = FeeService._tenant_id(session)
        from_year = await validate_academic_year(session, tenant_id, from_year)
        to_year = await validate_academic_year(session, tenant_id, to_year)

        stmt = scope_select(
            select(FeeAgreement.student_id).where(
                FeeAgreement.academic_year == from_year,
                FeeAgreement.status == "active",
            ),
            FeeAgreement,
        )
        if student_ids is not None:
            stmt = stmt.where(FeeAgreement.student_id.in_(student_ids))
        students = list((await session.execute(stmt)).scalars().all())

        applied = 0
        skipped = 0
        failed: list[dict[str, str]] = []
        for student_id in students:
            active = (
                await session.execute(
                    scope_select(
                        select(FeeAgreement.id).where(
                            FeeAgreement.student_id == student_id,
                            FeeAgreement.academic_year == to_year,
                            FeeAgreement.status == "active",
                        ),
                        FeeAgreement,
                    )
                )
            ).scalars().first()
            if active is not None:
                skipped += 1
                continue
            try:
                await FeeService._apply_structure_in(
                    session,
                    student_id=student_id,
                    structure_code=structure_code,
                    academic_year=to_year,
                    admission_id=None,
                    agreed_by=actor_id,
                )
                applied += 1
            except FeeError as exc:
                failed.append({"student_id": student_id, "error": str(exc)})
        await session.flush()
        logger.info(
            "fee rollover %s -> %s: applied=%s skipped=%s failed=%s",
            from_year, to_year, applied, skipped, len(failed),
        )
        return {
            "from_year": from_year, "to_year": to_year,
            "scanned": len(students), "applied": applied,
            "skipped": skipped, "failed": failed,
        }

    # ------------------------------------------------------------------
    # refunds - payout
    # ------------------------------------------------------------------
    @staticmethod
    async def mark_refund_paid(
        refund_id: str,
        *,
        actor_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Mark an approved refund as paid out.

        The workflow decides whether this is allowed; this only records it.
        """
        if session is not None:
            return await FeeService._mark_refund_paid_in(session, refund_id, actor_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._mark_refund_paid_in(own, refund_id, actor_id)
            await own.commit()
            return out

    @staticmethod
    async def _mark_refund_paid_in(
        session: AsyncSession, refund_id: str, actor_id: str | None
    ) -> dict[str, Any]:
        refund = (
            await session.execute(
                scope_select(select(FeeRefund).where(FeeRefund.id == refund_id), FeeRefund)
            )
        ).scalar_one_or_none()
        if refund is None:
            raise FeeNotFoundError(f"No refund {refund_id!r}")

        # The workflow decides whether this refund may be paid. The status
        # column is a mirror and can lag, so ask the flow itself: is there a
        # 'pay' move available from where it currently sits?
        if not refund.workflow_instance_id:
            raise FeeStateError("Refund has no workflow instance")
        instance = await WorkflowEngine.get_instance(session, refund.workflow_instance_id)
        if instance is None:
            raise FeeStateError("Refund workflow instance not found")
        pay_moves = [
            tr
            for tr in await WorkflowEngine.transitions_for(
                session, refund.workflow_code, instance.state
            )
            if tr.action == "pay"
        ]
        if not pay_moves:
            raise FeeStateError(
                f"Refund cannot be paid from workflow state {instance.state!r}"
            )
        refund.status = "paid"
        refund.paid_at = datetime.now(UTC)
        refund.paid_by = actor_id
        await session.flush()
        return {"id": refund.id, "status": refund.status, "amount": refund.amount}


__all__ = [
    "FeeError",
    "FeeNotFoundError",
    "FeeService",
    "FeeStateError",
]
