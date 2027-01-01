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

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.outbox import Outbox
from app.core.settings import get_setting
from app.core.tenancy.audit import record_tenant_audit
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
from app.models.user import User
from app.services.system.document_series_service import DocumentSeriesService

logger = logging.getLogger(__name__)

RECEIPT_SERIES = "fee_receipt"
CREDIT_KINDS = frozenset({"credit", "waiver", "concession"})
DEBIT_KINDS = frozenset({"debit", "advance"})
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
        existing = (
            await session.execute(
                scope_select(select(FeeHead).where(FeeHead.code == code), FeeHead)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise FeeStateError(f"A fee head with code {code!r} already exists")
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
    async def update_firm(
        *, code: str, name: str | None, description: str | None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        async def _run(s: AsyncSession) -> dict[str, Any]:
            firm = (
                await s.execute(scope_select(select(FeeFirm).where(FeeFirm.code == code), FeeFirm))
            ).scalar_one_or_none()
            if firm is None:
                raise FeeNotFoundError(f"No fee firm {code!r}")
            if name is not None and name.strip():
                firm.name = name.strip()
            if description is not None:
                firm.description = description
            await s.flush()
            return {"id": firm.id, "code": firm.code, "name": firm.name, "is_active": firm.is_active}

        if session is not None:
            return await _run(session)
        factory = get_session_factory()
        async with factory() as own:
            out = await _run(own)
            await own.commit()
            return out

    @staticmethod
    async def deactivate_head(*, code: str, session: AsyncSession | None = None) -> dict[str, Any]:
        from app.models.fee import FeeStructureLine

        async def _run(s: AsyncSession) -> dict[str, Any]:
            head = (
                await s.execute(scope_select(select(FeeHead).where(FeeHead.code == code), FeeHead))
            ).scalar_one_or_none()
            if head is None:
                raise FeeNotFoundError(f"No fee head {code!r}")
            # Soft-deactivate only. An active structure line still references
            # the head, so it must not silently vanish from agreed amounts.
            in_use = (
                await s.execute(
                    scope_select(
                        select(FeeStructureLine.id).where(FeeStructureLine.head_id == head.id),
                        FeeStructureLine,
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if in_use is not None:
                raise FeeStateError("Fee head is referenced by a fee structure; revise the structure first")
            head.is_active = False
            await s.flush()
            return {"id": head.id, "code": head.code, "is_active": head.is_active}

        if session is not None:
            return await _run(session)
        factory = get_session_factory()
        async with factory() as own:
            out = await _run(own)
            await own.commit()
            return out

    @staticmethod
    async def deactivate_firm(*, code: str, session: AsyncSession | None = None) -> dict[str, Any]:
        async def _run(s: AsyncSession) -> dict[str, Any]:
            firm = (
                await s.execute(scope_select(select(FeeFirm).where(FeeFirm.code == code), FeeFirm))
            ).scalar_one_or_none()
            if firm is None:
                raise FeeNotFoundError(f"No fee firm {code!r}")
            active_heads = (
                await s.execute(
                    scope_select(
                        select(FeeHead.id).where(FeeHead.firm_id == firm.id, FeeHead.is_active.is_(True)),
                        FeeHead,
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if active_heads is not None:
                raise FeeStateError("Fee firm still has active heads; deactivate them first")
            firm.is_active = False
            await s.flush()
            return {"id": firm.id, "code": firm.code, "is_active": firm.is_active}

        if session is not None:
            return await _run(session)
        factory = get_session_factory()
        async with factory() as own:
            out = await _run(own)
            await own.commit()
            return out

    @staticmethod
    async def list_structures(
        session: AsyncSession,
    ) -> list[dict[str, Any]]:
        """Every fee structure, with its total and version metadata."""
        from app.models.fee import FeeHead, FeeStructureLine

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
        heads = list(
            (
                await session.execute(
                    scope_select(select(FeeHead), FeeHead)
                )
            )
            .scalars()
            .all()
        )
        head_names = {h.id: h.name for h in heads}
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
                    "class_level": getattr(structure, "class_level", None),
                    "variant": getattr(structure, "variant", None),
                    "service": structure.service,
                    "academic_year": structure.academic_year,
                    "version": getattr(structure, "version", None),
                    "effective_from": (
                        structure.effective_from.isoformat() if getattr(structure, "effective_from", None) else None
                    ),
                    "effective_to": (
                        structure.effective_to.isoformat() if getattr(structure, "effective_to", None) else None
                    ),
                    "superseded_by_id": getattr(structure, "superseded_by_id", None),
                    "currency_code": (
                        lines[0].currency_code if lines and getattr(lines[0], "currency_code", None) else "INR"
                    ),
                    "total": _round(sum(float(line.amount or 0) for line in lines)),
                    "subtotal": _round(
                        sum(float(line.amount or 0) for line in lines if float(line.amount or 0) > 0)
                    ),
                    "discount_total": _round(
                        sum(float(line.amount or 0) for line in lines if float(line.amount or 0) < 0)
                    ),
                    "line_count": len(lines),
                    "lines": [
                        {
                            "head_id": line.head_id,
                            "head_name": head_names.get(line.head_id),
                            "amount": _round(float(line.amount or 0)),
                        }
                        for line in lines
                    ],
                }
            )
        return out

    @staticmethod
    async def list_catalogue(
        session: AsyncSession, *, include_inactive: bool = False,
    ) -> dict[str, list[dict[str, Any]]]:
        firm_stmt = scope_select(select(FeeFirm), FeeFirm)
        head_stmt = scope_select(select(FeeHead), FeeHead)
        if not include_inactive:
            firm_stmt = firm_stmt.where(FeeFirm.is_active.is_(True))
            head_stmt = head_stmt.where(FeeHead.is_active.is_(True))
        firms = list((await session.execute(firm_stmt)).scalars().all())
        heads = list((await session.execute(head_stmt)).scalars().all())
        by_firm: dict[str, list[dict[str, Any]]] = {}
        for h in heads:
            by_firm.setdefault(h.firm_id, []).append(
                {
                    "id": h.id,
                    "code": h.code,
                    "name": h.name,
                    "recurrence": h.recurrence,
                    "is_mandatory": h.is_mandatory,
                    "is_active": h.is_active,
                }
            )
        return {
            "firms": [
                {
                    "id": f.id,
                    "code": f.code,
                    "name": f.name,
                    "description": f.description,
                    "is_active": f.is_active,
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
                    # Two terms across the academic year: Jul 1 then Jan 1 next year.
                    due = date(year_start, 7, 1) if seq == 1 else date(year_start + 1, 1, 1)
                elif recurrence == "month":
                    due = date(year_start, 7 + (seq - 1) * 3, 1)
                    if due.month > 12:
                        due = date(year_start + 1, due.month - 12, 1)
                elif recurrence == "year":
                    due = date(year_start + 1, 6, 30)
                amount = base
                if seq == n:  # last instalment absorbs rounding residue
                    amount = _round(float(line.amount or 0) - base * (n - 1))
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
            class_level=getattr(old, "class_level", None),
            variant=getattr(old, "variant", None),
            service=old.service,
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
            line = FeeStructureLine(
                structure_id=new.id,
                head_id=head.id,
                amount=float(spec.get("amount") or 0),
            )
            stamp_instance(line)
            session.add(line)
        await session.flush()

        old.is_active = False
        from app.core.time import tenant_today

        old.effective_to = effective_from or tenant_today()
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
        class_level: str | None = None,
        variant: str | None = None,
        service: str | None = None,
        academic_year: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Create a fee template from ``lines`` of {head_code, amount}."""
        kwargs = {
            "code": code, "name": name, "lines": lines, "programme_id": programme_id,
            "campus_id": campus_id, "class_level": class_level, "variant": variant,
            "service": service, "academic_year": academic_year,
        }
        if session is not None:
            return await FeeService._create_structure_in(session, **kwargs)
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._create_structure_in(own, **kwargs)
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
        class_level: str | None,
        variant: str | None,
        service: str | None,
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
        if service:
            enabled = await get_setting("admission_services", session=session) or []
            if service not in enabled:
                raise FeeError(
                    f"Service {service!r} is not enabled by this institution. "
                    f"Enabled services: {', '.join(enabled) or 'none'}"
                )

        structure = FeeStructure(
            code=code,
            name=name,
            programme_id=programme_id,
            campus_id=campus_id,
            class_level=class_level,
            variant=variant,
            service=service,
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

        if total < 0:
            raise FeeError(
                "Fee structure total cannot be negative; discount lines "
                "must not exceed the charges"
            )

        await session.flush()
        return {
            "id": structure.id,
            "code": structure.code,
            "name": structure.name,
            "total": _round(total),
            "lines": len(lines),
        }

    @staticmethod
    def structure_fits_context(
        structure: FeeStructure,
        *,
        programme_id: str | None = None,
        class_level: str | None = None,
        campus_id: str | None = None,
        academic_year: str | None = None,
        service: str | None = None,
        variant: str | None = None,
    ) -> bool:
        """Null on either side is an institution-wide wildcard (matches AdmissionWizard)."""
        pairs = (
            ("programme_id", structure.programme_id, programme_id),
            ("class_level", getattr(structure, "class_level", None), class_level),
            ("campus_id", structure.campus_id, campus_id),
            ("academic_year", structure.academic_year, academic_year),
            ("service", structure.service, service),
            ("variant", getattr(structure, "variant", None), variant),
        )
        return all(not s or not c or s == c for _, s, c in pairs)

    @staticmethod
    async def resolve_structure_for_context(
        session: AsyncSession,
        *,
        programme_id: str | None = None,
        class_level: str | None = None,
        campus_id: str | None = None,
        academic_year: str | None = None,
        service: str | None = None,
        variant: str | None = None,
    ) -> FeeStructure | None:
        """Pick the most specific active structure matching the admission context."""
        candidates = list(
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
        matches = [
            s for s in candidates
            if FeeService.structure_fits_context(
                s, programme_id=programme_id, class_level=class_level,
                campus_id=campus_id, academic_year=academic_year,
                service=service, variant=variant,
            )
        ]
        if not matches:
            return None
        def specificity(s: FeeStructure) -> int:
            return sum(bool(getattr(s, key, None)) for key in (
                "programme_id", "class_level", "campus_id", "academic_year", "service", "variant"
            ))
        matches.sort(key=specificity, reverse=True)
        return matches[0]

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
        optional_head_ids: list[str] | None = None,
        transport_zone_id: str | None = None,
        agreed_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Apply a fee template to a student, producing an agreement.

        The amounts are copied onto the agreement. If the template changes
        later, the student keeps what they were shown.
        """
        kwargs = {
            "student_id": student_id,
            "structure_code": structure_code,
            "academic_year": academic_year,
            "admission_id": admission_id,
            "optional_head_ids": optional_head_ids,
            "transport_zone_id": transport_zone_id,
            "agreed_by": agreed_by,
        }
        if session is not None:
            return await FeeService._apply_structure_in(session, **kwargs)
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._apply_structure_in(own, **kwargs)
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
        optional_head_ids: list[str] | None = None,
        transport_zone_id: str | None = None,
    ) -> dict[str, Any]:
        structure = (
            await session.execute(
                scope_select(
                    select(FeeStructure).where(
                        or_(
                            FeeStructure.code == structure_code,
                            FeeStructure.id == structure_code,
                        ),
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

        # Mandatory heads always apply; optional heads only when explicitly selected.
        from types import SimpleNamespace

        from app.models.transport import TransportZone

        head_ids = {tl.head_id for tl in template_lines}
        heads = list(
            (
                await session.execute(
                    scope_select(select(FeeHead).where(FeeHead.id.in_(head_ids)), FeeHead)
                )
            )
            .scalars()
            .all()
        ) if head_ids else []
        head_by_id = {h.id: h for h in heads}
        optional_lookup: dict[str, FeeStructureLine] = {}
        for tl in template_lines:
            head = head_by_id.get(tl.head_id)
            if head is not None and not head.is_mandatory:
                optional_lookup[tl.head_id] = tl
                optional_lookup[head.code] = tl

        selected_keys = {str(k).strip() for k in (optional_head_ids or []) if str(k).strip()}
        unknown = selected_keys - set(optional_lookup)
        if unknown:
            raise FeeError(f"Unknown or mandatory optional fee head(s): {sorted(unknown)}")
        selected_lines = {optional_lookup[k] for k in selected_keys}
        chosen = [
            tl for tl in template_lines
            if tl in selected_lines
            or head_by_id.get(tl.head_id) is None
            or head_by_id[tl.head_id].is_mandatory
        ]
        if not chosen:
            raise FeeStateError(f"Fee structure {structure_code!r} has no applicable lines")

        zone_amount: float | None = None
        if transport_zone_id:
            zone = (
                await session.execute(
                    scope_select(
                        select(TransportZone).where(TransportZone.id == transport_zone_id),
                        TransportZone,
                    )
                )
            ).scalar_one_or_none()
            if zone is None or not zone.is_active:
                raise FeeNotFoundError(f"No active transport zone {transport_zone_id!r}")
            zone_amount = float(zone.amount)
            transport_lines = {
                tl.id for tl in chosen
                if (h := head_by_id.get(tl.head_id)) is not None
                and (h.code == "transport" or h.service_domain == "transport")
            }
            if not transport_lines:
                raise FeeError("Transport zone selected but structure has no transport head")

        effective_lines: list[SimpleNamespace] = []
        total = 0.0
        for tl in chosen:
            amount = (
                zone_amount if zone_amount is not None and tl.id in transport_lines
                else float(tl.amount or 0)
            )
            line = FeeAgreementLine(
                agreement_id=agreement.id, head_id=tl.head_id, agreed_amount=amount
            )
            stamp_instance(line)
            session.add(line)
            effective_lines.append(SimpleNamespace(head_id=tl.head_id, amount=amount))
            total += amount
        agreement.agreed_total = _round(total)
        await session.flush()

        # C5: turn each head's recurrence into a dated instalment schedule.
        await FeeService._generate_instalments(session, agreement, effective_lines)

        await Outbox.publish(
            session,
            event_type="fee.agreed",
            aggregate_type="fee_agreement",
            aggregate_id=agreement.id,
            payload={
                "agreement_id": agreement.id,
                "student_id": student_id,
                "structure_code": structure.code,
                "agreed_total": float(agreement.agreed_total or 0),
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

    @staticmethod
    async def _allocate_receipt_no(
        session: AsyncSession, *, scope: str, prefix: str
    ) -> str:
        """Issue a receipt number that is free in this institution.

        The series may be per-campus, but the receipt number is unique per
        tenant. Skip a value already issued under a different scope instead
        of failing the unique constraint.
        """
        for _ in range(50):
            candidate = await DocumentSeriesService.next_number(
                series_key=RECEIPT_SERIES,
                scope_chain=scope,
                prefix=prefix,
                session=session,
            )
            existing = (
                await session.execute(
                    scope_select(
                        select(FeeReceipt.id).where(FeeReceipt.number == candidate),
                        FeeReceipt,
                    )
                )
            ).scalars().first()
            if existing is None:
                return candidate
        raise FeeError("Could not allocate a unique receipt number. Please retry.")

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
        student_institution_id: str | None = None,
        beneficiary_institution_id: str | None = None,
        service_domain: str | None = None,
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
                student_institution_id=student_institution_id,
                beneficiary_institution_id=beneficiary_institution_id,
                service_domain=service_domain,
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
                student_institution_id=student_institution_id,
                beneficiary_institution_id=beneficiary_institution_id,
                service_domain=service_domain,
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
        student_institution_id: str | None = None,
        beneficiary_institution_id: str | None = None,
        service_domain: str | None = None,
    ) -> dict[str, Any]:
        if amount <= 0:
            raise FeeError("A receipt amount must be positive")
        allowed_modes = {"cash", "cheque", "online", "transfer", "dd", "upi", "card"}
        if mode not in allowed_modes:
            raise FeeError(f"Unsupported payment mode {mode!r}")

        # API-004: existence checks before a receipt is issued. A bogus head
        # or a student who does not exist cannot receive money.
        student = guard_fetch_or_none(await session.get(User, student_id))
        resolving_domain = service_domain or "hostel"
        if student is None and student_institution_id is not None:
            # Mode B: central provider collecting directly from an authorized consumer student.
            from app.core.tenancy.shared_services import resolve_shared_student

            collecting_inst = FeeService._tenant_id(session)
            projection = await resolve_shared_student(
                collecting_inst, resolving_domain, student_id, student_institution_id
            )
            student_institution_id = str(projection["institution_id"])
        elif student is not None and not student.is_active:
            raise FeeError("STUDENT_INACTIVE")
        head = None
        if head_id is not None:
            head = guard_fetch_or_none(await session.get(FeeHead, head_id))
            if head is None:
                raise FeeError("FEE_HEAD_NOT_FOUND")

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
        # from the agreement when the caller did not supply it. A caller-
        # supplied agreement must belong to the student paying, not merely to
        # the same tenant (the refund path already enforces this).
        has_agreement = False
        if agreement_id is not None:
            agreement = guard_fetch_or_none(await session.get(FeeAgreement, agreement_id))
            if agreement is not None:
                has_agreement = True
                if agreement.student_id != student_id:
                    raise FeeStateError("Agreement does not belong to this student")
                if academic_year is None:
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

        # API-004: with an agreement, a receipt may not exceed the recomputed
        # outstanding due. Collections without an agreement remain allowed
        # (advance/other fees) and are recorded outside the agreed total.
        if has_agreement:
            ledger = await FeeService.ledger(
                session, student_id, academic_year=academic_year
            )
            outstanding = _round(float(ledger["totals"].get("due") or 0))
            if amount > outstanding + 0.01:
                raise FeeError(f"Amount exceeds outstanding dues ({outstanding})")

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

        number = await FeeService._allocate_receipt_no(
            session, scope=scope, prefix=prefix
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

        # Additive insert-only inter-unit allocation; fee_receipts is NEVER mutated.
        from app.models.fee_settlement import FeeReceiptAllocation
        from app.models.institution import Institution

        head_beneficiary = getattr(head, "beneficiary_institution_id", None)
        head_domain = getattr(head, "service_domain", None)
        if head_beneficiary or beneficiary_institution_id or head_domain or service_domain or student_institution_id:
            collecting_inst = str(receipt.institution_id or FeeService._tenant_id(session))
            beneficiary_inst = str(head_beneficiary or beneficiary_institution_id or collecting_inst)
            domain = str(head_domain or service_domain or "tuition")
            org_row = (
                await session.execute(
                    select(Institution.organization_id).where(Institution.id == collecting_inst)
                )
            ).scalar_one_or_none()
            if org_row:
                from uuid import uuid4

                session.add(
                    FeeReceiptAllocation(
                        id=f"fra_{uuid4().hex[:40]}",
                        organization_id=str(org_row),
                        receipt_id=receipt.id,
                        collecting_institution_id=collecting_inst,
                        beneficiary_institution_id=beneficiary_inst,
                        student_id=student_id,
                        student_institution_id=student_institution_id or collecting_inst,
                        service_domain=domain,
                        amount=receipt.amount,
                    )
                )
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
                "amount": float(receipt.amount or 0),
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
            "amount": float(receipt.amount or 0),
            "mode": mode,
            "agreement_id": agreement_id,
            "received_at": receipt.received_at.isoformat(),
        }

    @staticmethod
    async def cancel_receipt(
        receipt_id: str,
        *,
        actor_id: str | None = None,
        reason: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await FeeService._cancel_receipt_in(session, receipt_id, actor_id, reason)
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._cancel_receipt_in(own, receipt_id, actor_id, reason)
            await own.commit()
            return out

    @staticmethod
    async def _cancel_receipt_in(
        session: AsyncSession, receipt_id: str, actor_id: str | None, reason: str | None
    ) -> dict[str, Any]:
        receipt = (
            await session.execute(
                scope_select(select(FeeReceipt).where(FeeReceipt.id == receipt_id), FeeReceipt)
            )
        ).scalar_one_or_none()
        if receipt is None:
            raise FeeNotFoundError(f"No receipt {receipt_id!r}")
        if receipt.cancelled_at is not None:
            return {"id": receipt.id, "number": receipt.number, "status": "cancelled", "cancelled_at": receipt.cancelled_at.isoformat()}
        refund_exists = (
            await session.execute(
                scope_select(select(FeeRefund.id).where(FeeRefund.receipt_id == receipt_id, FeeRefund.status.in_(["requested","approved","paid"])), FeeRefund)
            )
        ).scalars().first()
        if refund_exists is not None:
            raise FeeStateError("Receipt has a refund and cannot be cancelled")
        receipt.cancelled_at = datetime.now(UTC)
        receipt.cancelled_by = actor_id
        if reason:
            receipt.remarks = ((receipt.remarks or "") + f"\n[cancelled] {reason}").strip()
        await session.flush()
        await record_tenant_audit(
            session,
            institution_id=receipt.institution_id,
            actor_id=actor_id or "system",
            action="fee.receipt.cancelled",
            target_id=receipt.id,
            detail={"receipt_number": receipt.number, "student_id": receipt.student_id, "amount": float(receipt.amount or 0), "reason": reason},
        )
        return {"id": receipt.id, "number": receipt.number, "status": "cancelled", "cancelled_at": receipt.cancelled_at.isoformat()}

    @staticmethod
    async def reactivate_receipt(receipt_id: str, *, actor_id: str | None = None, session: AsyncSession | None = None) -> dict[str, Any]:
        if session is not None:
            return await FeeService._reactivate_receipt_in(session, receipt_id, actor_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._reactivate_receipt_in(own, receipt_id, actor_id)
            await own.commit()
            return out

    @staticmethod
    async def _reactivate_receipt_in(session: AsyncSession, receipt_id: str, actor_id: str | None) -> dict[str, Any]:
        receipt = (await session.execute(scope_select(select(FeeReceipt).where(FeeReceipt.id == receipt_id), FeeReceipt))).scalar_one_or_none()
        if receipt is None:
            raise FeeNotFoundError(f"No receipt {receipt_id!r}")
        receipt.cancelled_at = None
        receipt.cancelled_by = None
        receipt.remarks = ((receipt.remarks or "") + f"\n[reactivated] by {actor_id or 'system'}").strip()
        await session.flush()
        await record_tenant_audit(
            session,
            institution_id=receipt.institution_id,
            actor_id=actor_id or "system",
            action="fee.receipt.reactivated",
            target_id=receipt.id,
            detail={"receipt_number": receipt.number, "student_id": receipt.student_id, "amount": float(receipt.amount or 0)},
        )
        return {"id": receipt.id, "number": receipt.number, "status": "active"}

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
        if kind not in ("credit", "debit", "waiver", "concession", "advance"):
            raise FeeError("Adjustment kind must be credit/debit/waiver/concession/advance")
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
        # API-006: enforce bounds in the service, not only at the HTTP layer.
        # Internal callers bypass schema validators.
        if amount <= 0:
            raise FeeError("Adjustment amount must be positive")
        if kind not in (CREDIT_KINDS | DEBIT_KINDS):
            raise FeeError(f"Unsupported adjustment kind {kind!r}")
        if head_id is not None:
            if guard_fetch_or_none(await session.get(FeeHead, head_id)) is None:
                raise FeeError("FEE_HEAD_NOT_FOUND")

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
        if kind in CREDIT_KINDS:
            ledger = await FeeService.ledger(
                session, student_id, academic_year=academic_year
            )
            # Only an agreed amount can be over-credited. Standalone credits
            # (no active agreement) are legitimate miscellaneous waivers.
            if ledger["agreements"]:
                outstanding = _round(float(ledger["totals"].get("due") or 0))
                if _round(amount) > outstanding:
                    raise FeeError(f"Credit exceeds outstanding dues ({outstanding})")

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

    @staticmethod
    async def approve_adjustment(
        adjustment_id: str,
        *,
        actor_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await FeeService._approve_adjustment_in(session, adjustment_id, actor_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._approve_adjustment_in(own, adjustment_id, actor_id)
            await own.commit()
            return out

    @staticmethod
    async def _approve_adjustment_in(
        session: AsyncSession, adjustment_id: str, actor_id: str | None
    ) -> dict[str, Any]:
        adj = (
            await session.execute(
                scope_select(select(FeeAdjustment).where(FeeAdjustment.id == adjustment_id), FeeAdjustment)
            )
        ).scalar_one_or_none()
        if adj is None:
            raise FeeNotFoundError(f"No adjustment {adjustment_id!r}")
        changed = adj.approved_at is None
        if changed:
            adj.approved_by = actor_id
            adj.approved_at = datetime.now(UTC)
            await session.flush()
            await record_tenant_audit(
                session,
                institution_id=adj.institution_id,
                actor_id=actor_id or "system",
                action="fee.adjustment.approved",
                target_id=adj.id,
                detail={"student_id": adj.student_id, "amount": float(adj.amount or 0), "kind": adj.kind},
            )
        return {
            "id": adj.id,
            "student_id": adj.student_id,
            "approved_by": adj.approved_by,
            "approved_at": adj.approved_at.isoformat() if adj.approved_at else None,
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

        if receipt_id is not None:
            receipt = (
                await session.execute(
                    scope_select(select(FeeReceipt).where(FeeReceipt.id == receipt_id), FeeReceipt)
                )
            ).scalar_one_or_none()
            if receipt is None:
                raise FeeNotFoundError(f"No receipt {receipt_id!r}")
            if receipt.student_id != student_id:
                raise FeeStateError("Receipt does not belong to this student")
            if receipt.cancelled_at is not None:
                raise FeeStateError("A cancelled receipt cannot be refunded")
            existing_refunds = (
                await session.execute(
                    scope_select(
                        select(FeeRefund).where(
                            FeeRefund.receipt_id == receipt_id,
                            FeeRefund.status.in_(["requested", "approved", "paid"]),
                        ),
                        FeeRefund,
                    )
                )
            ).scalars().all()
            already = _round(sum(float(r.amount or 0) for r in existing_refunds))
            if _round(already + amount) > _round(receipt.amount):
                raise FeeStateError("Refund amount exceeds refundable receipt balance")

        if agreement_id is not None:
            agreement = (
                await session.execute(
                    scope_select(select(FeeAgreement).where(FeeAgreement.id == agreement_id), FeeAgreement)
                )
            ).scalar_one_or_none()
            if agreement is None:
                raise FeeNotFoundError(f"No agreement {agreement_id!r}")
            if agreement.student_id != student_id:
                raise FeeStateError("Agreement does not belong to this student")

        # Idempotency guard: duplicate submit for same receipt+amount stays
        # idempotent through completion.  A paid refund must not be replayed
        # into a second workflow instance and a second payout.
        if receipt_id is not None:
            duplicate = next(
                (r for r in existing_refunds if r.status in ("requested", "approved", "paid") and _round(r.amount) == _round(amount)),
                None,
            )
            if duplicate is not None:
                return {
                    "id": duplicate.id,
                    "student_id": student_id,
                    "amount": duplicate.amount,
                    "status": duplicate.status,
                    "workflow_instance_id": duplicate.workflow_instance_id,
                    "idempotent": True,
                }
        else:
            dup_stmt = scope_select(select(FeeRefund).where(
                FeeRefund.student_id == student_id,
                FeeRefund.receipt_id.is_(None),
                FeeRefund.amount == _round(amount),
                FeeRefund.status.in_(["requested", "approved", "paid"]),
            ), FeeRefund)
            if agreement_id is not None:
                dup_stmt = dup_stmt.where(FeeRefund.agreement_id == agreement_id)
            if head_id is not None:
                dup_stmt = dup_stmt.where(FeeRefund.head_id == head_id)
            if reason is not None:
                dup_stmt = dup_stmt.where(FeeRefund.reason == reason)
            duplicate = (await session.execute(dup_stmt)).scalars().first()
            if duplicate is not None:
                return {
                    "id": duplicate.id,
                    "student_id": student_id,
                    "amount": duplicate.amount,
                    "status": duplicate.status,
                    "workflow_instance_id": duplicate.workflow_instance_id,
                    "idempotent": True,
                }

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
                "amount": float(refund.amount or 0),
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
            "amount": float(refund.amount or 0),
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
                        # API-007: newest-first so a UI that truncates the
                        # list never hides the most recent payment.
                        .order_by(FeeReceipt.received_at.desc(), FeeReceipt.id.desc()),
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

        refund_rows = list(
            (
                await session.execute(
                    scope_select(
                        select(FeeRefund).where(
                            FeeRefund.student_id == student_id,
                            FeeRefund.status == "paid",
                        ),
                        FeeRefund,
                    )
                )
            )
            .scalars()
            .all()
        )
        receipt_ids = {r.id for r in receipts}
        paid_refunds = [
            rf
            for rf in refund_rows
            if (rf.agreement_id and rf.agreement_id in agreement_ids) or (rf.receipt_id in receipt_ids)
        ]

        head_ids = {l.head_id for l in agreed_lines}
        head_ids |= {r.head_id for r in receipts if r.head_id}
        head_ids |= {a.head_id for a in adjustments if a.head_id}
        head_ids |= {rf.head_id for rf in paid_refunds if rf.head_id}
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
                agreed_by_head.get(line.head_id, 0) + float(line.agreed_amount or 0)
            )

        # paid per head (allocated only); unallocated is reported separately
        paid_by_head: dict[str, float] = {}
        unallocated_paid = 0.0
        for r in receipts:
            if r.head_id:
                paid_by_head[r.head_id] = _round(
                    paid_by_head.get(r.head_id, 0) + float(r.amount or 0)
                )
            else:
                unallocated_paid = _round(unallocated_paid + float(r.amount or 0))

        # adjustments per head
        credit_by_head: dict[str, float] = {}
        debit_by_head: dict[str, float] = {}
        unallocated_credit = 0.0
        unallocated_debit = 0.0
        for adj in adjustments:
            if adj.kind in CREDIT_KINDS:
                if adj.head_id:
                    credit_by_head[adj.head_id] = _round(
                        credit_by_head.get(adj.head_id, 0) + float(adj.amount or 0)
                    )
                else:
                    unallocated_credit = _round(unallocated_credit + float(adj.amount or 0))
            else:
                if adj.head_id:
                    debit_by_head[adj.head_id] = _round(
                        debit_by_head.get(adj.head_id, 0) + float(adj.amount or 0)
                    )
                else:
                    unallocated_debit = _round(unallocated_debit + float(adj.amount or 0))

        refund_by_head: dict[str, float] = {}
        unallocated_refund = 0.0
        for rf in paid_refunds:
            if rf.head_id:
                refund_by_head[rf.head_id] = _round(
                    refund_by_head.get(rf.head_id, 0) + float(rf.amount or 0)
                )
            else:
                unallocated_refund = _round(unallocated_refund + float(rf.amount or 0))

        all_heads = sorted(
            set(agreed_by_head)
            | set(paid_by_head)
            | set(credit_by_head)
            | set(debit_by_head)
            | set(refund_by_head)
        )
        lines_out = []
        for head_id in all_heads:
            head = heads.get(head_id)
            agreed = agreed_by_head.get(head_id, 0.0)
            paid = paid_by_head.get(head_id, 0.0)
            credit = credit_by_head.get(head_id, 0.0)
            debit = debit_by_head.get(head_id, 0.0)
            refunded = refund_by_head.get(head_id, 0.0)
            due = _round(agreed - paid - credit + debit + refunded)
            lines_out.append(
                {
                    "head_id": head_id,
                    "head_code": head.code if head else None,
                    "head_name": head.name if head else head_id,
                    "firm_id": head.firm_id if head else None,
                    "agreed": agreed,
                    "paid": paid,
                    "adjusted": _round(credit - debit),
                    "refunded": refunded,
                    "due": due,
                }
            )

        # API-007: receipts/adjustments with no head are counted in the totals
        # but had no line, so lines and totals disagreed. Surface them as one
        # explicit bucket so the UI can reconcile.
        if any((unallocated_paid, unallocated_credit, unallocated_debit, unallocated_refund)):
            lines_out.append(
                {
                    "head_id": None,
                    "head_code": "UNALLOCATED",
                    "head_name": "Unallocated",
                    "firm_id": None,
                    "agreed": 0.0,
                    "paid": unallocated_paid,
                    "adjusted": _round(unallocated_credit - unallocated_debit),
                    "refunded": unallocated_refund,
                    "due": _round(
                        -unallocated_paid - unallocated_credit
                        + unallocated_debit + unallocated_refund
                    ),
                }
            )

        total_agreed = _round(sum(agreed_by_head.values()))
        total_paid = _round(sum(float(r.amount or 0) for r in receipts))
        total_credit = _round(sum(float(a.amount or 0) for a in adjustments if a.kind in CREDIT_KINDS))
        total_debit = _round(sum(float(a.amount or 0) for a in adjustments if a.kind in DEBIT_KINDS))
        total_refunded = _round(sum(float(rf.amount or 0) for rf in paid_refunds))
        total_due = _round(total_agreed - total_paid - total_credit + total_debit + total_refunded)

        return {
            "student_id": student_id,
            "agreements": [
                {
                    "id": a.id,
                    "structure_id": a.structure_id,
                    "academic_year": a.academic_year,
                    "agreed_total": a.agreed_total,
                    "agreed_at": a.agreed_at.isoformat() if a.agreed_at else None,
                    "currency_code": a.currency_code,
                }
                for a in agreements
            ],
            "lines": lines_out,
            "totals": {
                "agreed": total_agreed,
                "paid": total_paid,
                "adjusted": _round(total_credit - total_debit),
                "refunded": total_refunded,
                "due": total_due,
                "unallocated_paid": unallocated_paid,
                "unallocated_credit": unallocated_credit,
                "unallocated_debit": unallocated_debit,
                "unallocated_refunded": unallocated_refund,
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
    async def list_instalments(
        session: AsyncSession, student_id: str, *, academic_year: str | None = None
    ) -> list[dict[str, Any]]:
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
        if not agreement_ids:
            return []

        rows = list(
            (
                await session.execute(
                    scope_select(
                        select(FeeInstalment).where(FeeInstalment.agreement_id.in_(agreement_ids)),
                        FeeInstalment,
                    ).order_by(FeeInstalment.due_date, FeeInstalment.sequence)
                )
            )
            .scalars()
            .all()
        )
        head_ids = {r.head_id for r in rows if r.head_id}
        heads = {}
        if head_ids:
            head_rows = (
                await session.execute(
                    scope_select(select(FeeHead).where(FeeHead.id.in_(head_ids)), FeeHead)
                )
            ).scalars().all()
            heads = {h.id: h for h in head_rows}
        return [
            {
                "id": r.id,
                "agreement_id": r.agreement_id,
                "head_id": r.head_id,
                "head_code": heads[r.head_id].code if r.head_id in heads else None,
                "head_name": heads[r.head_id].name if r.head_id in heads else None,
                "sequence": r.sequence,
                "due_date": r.due_date.isoformat() if r.due_date else None,
                "amount": r.amount,
                "currency_code": r.currency_code,
            }
            for r in rows
        ]

    @staticmethod
    async def list_receipts(
        session: AsyncSession, *, student_id: str | None = None, number: str | None = None, limit: int = 200, include_cancelled: bool = False
    ) -> list[dict[str, Any]]:
        stmt = scope_select(select(FeeReceipt), FeeReceipt)
        if not include_cancelled:
            stmt = stmt.where(FeeReceipt.cancelled_at.is_(None))
        if student_id:
            stmt = stmt.where(FeeReceipt.student_id == student_id)
        if number:
            stmt = stmt.where(FeeReceipt.number.ilike(f"%{number}%"))
        stmt = stmt.order_by(FeeReceipt.received_at.desc()).limit(limit)
        rows = list((await session.execute(stmt)).scalars().all())
        return [{
            "id": r.id, "number": r.number, "student_id": r.student_id, "amount": r.amount,
            "mode": r.mode, "reference": r.reference, "received_at": r.received_at.isoformat() if r.received_at else None,
            "period_label": r.period_label, "academic_year": r.academic_year, "remarks": r.remarks, "cancelled_at": r.cancelled_at.isoformat() if r.cancelled_at else None,
            "currency_code": r.currency_code,
        } for r in rows]

    @staticmethod
    async def list_refunds(session: AsyncSession, *, student_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        stmt = scope_select(select(FeeRefund), FeeRefund)
        if student_id:
            stmt = stmt.where(FeeRefund.student_id == student_id)
        stmt = stmt.order_by(FeeRefund.requested_at.desc()).limit(limit)
        rows = list((await session.execute(stmt)).scalars().all())
        return [{
            "id": r.id, "student_id": r.student_id, "amount": r.amount, "status": r.status, "reason": r.reason,
            "receipt_id": r.receipt_id, "workflow_instance_id": r.workflow_instance_id,
            "requested_at": r.requested_at.isoformat() if r.requested_at else None,
            "paid_at": r.paid_at.isoformat() if r.paid_at else None,
            "currency_code": r.currency_code,
        } for r in rows]

    @staticmethod
    def _adjustment_status(r) -> str:
        if r.approved_at:
            return "approved"
        reason = (r.reason or "")
        if reason.startswith("[rejected]"):
            return "rejected"
        return "pending"

    @staticmethod
    async def list_adjustments(session: AsyncSession, *, student_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        stmt = scope_select(select(FeeAdjustment), FeeAdjustment)
        if student_id:
            stmt = stmt.where(FeeAdjustment.student_id == student_id)
        stmt = stmt.order_by(FeeAdjustment.created_at.desc()).limit(limit)
        rows = list((await session.execute(stmt)).scalars().all())
        return [{
            "id": r.id, "student_id": r.student_id, "amount": r.amount, "kind": r.kind, "reason": r.reason,
            "status": FeeService._adjustment_status(r),
            "approved_by": r.approved_by, "approved_at": r.approved_at.isoformat() if r.approved_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None, "academic_year": r.academic_year,
            "currency_code": r.currency_code,
        } for r in rows]

    @staticmethod
    async def reject_adjustment(adjustment_id: str, *, actor_id: str | None = None, reason: str | None = None, session: AsyncSession | None = None) -> dict[str, Any]:
        if session is not None:
            return await FeeService._reject_adjustment_in(session, adjustment_id, actor_id, reason)
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._reject_adjustment_in(own, adjustment_id, actor_id, reason)
            await own.commit()
            return out

    @staticmethod
    async def _reject_adjustment_in(session: AsyncSession, adjustment_id: str, actor_id: str | None, reason: str | None) -> dict[str, Any]:
        adj = (await session.execute(scope_select(select(FeeAdjustment).where(FeeAdjustment.id == adjustment_id), FeeAdjustment))).scalar_one_or_none()
        if adj is None:
            raise FeeNotFoundError(f"No adjustment {adjustment_id!r}")
        if adj.approved_at is not None:
            raise FeeStateError("Adjustment already approved")
        msg = reason or "Rejected"
        already_rejected = (adj.reason or "").startswith("[rejected]")
        adj.reason = f"[rejected] {msg}" if not already_rejected else adj.reason
        await session.flush()
        if not already_rejected:
            await record_tenant_audit(
                session,
                institution_id=adj.institution_id,
                actor_id=actor_id or "system",
                action="fee.adjustment.rejected",
                target_id=adj.id,
                detail={"student_id": adj.student_id, "amount": float(adj.amount or 0), "kind": adj.kind, "reason": msg},
            )
        return {"id": adj.id, "status": "rejected", "reason": adj.reason}

    @staticmethod
    async def get_receipt(session: AsyncSession, receipt_id: str) -> dict[str, Any]:
        r = (await session.execute(scope_select(select(FeeReceipt).where(FeeReceipt.id == receipt_id), FeeReceipt))).scalar_one_or_none()
        if r is None:
            raise FeeNotFoundError(f"No receipt {receipt_id!r}")
        return {
            "id": r.id, "number": r.number, "student_id": r.student_id, "amount": r.amount, "mode": r.mode,
            "reference": r.reference, "received_at": r.received_at.isoformat() if r.received_at else None,
            "period_label": r.period_label, "academic_year": r.academic_year, "remarks": r.remarks,
            "cancelled_at": r.cancelled_at.isoformat() if r.cancelled_at else None,
            "head_id": r.head_id, "agreement_id": r.agreement_id, "received_from": r.received_from,
            "currency_code": r.currency_code,
            "print_url": f"/api/v1/fees/receipts/{r.id}/print",
        }

    @staticmethod
    async def collection_summary(
        session: AsyncSession, *, date_from: str | None = None, date_to: str | None = None, group_by: str = "day"
    ) -> dict[str, Any]:
        from datetime import datetime as _dt
        stmt = scope_select(select(FeeReceipt), FeeReceipt).where(FeeReceipt.cancelled_at.is_(None))
        if date_from:
            stmt = stmt.where(FeeReceipt.received_at >= _dt.fromisoformat(date_from))
        if date_to:
            stmt = stmt.where(FeeReceipt.received_at <= _dt.fromisoformat(date_to))
        rows = list((await session.execute(stmt)).scalars().all())
        total = _round(sum(float(r.amount or 0) for r in rows))
        by_mode: dict[str, float] = {}
        buckets: dict[str, float] = {}
        for r in rows:
            by_mode[r.mode] = _round(by_mode.get(r.mode, 0.0) + float(r.amount or 0))
            if group_by == "month":
                key = r.received_at.strftime("%Y-%m") if r.received_at else "unknown"
            elif group_by == "year":
                key = r.academic_year or (r.received_at.strftime("%Y") if r.received_at else "unknown")
            else:
                key = r.received_at.date().isoformat() if r.received_at else "unknown"
            buckets[key] = _round(buckets.get(key, 0.0) + float(r.amount or 0))
        return {"total": total, "count": len(rows), "by_mode": by_mode, "by_group": buckets, "by_day": buckets}

    @staticmethod
    async def collection_rows(session: AsyncSession, *, date_from: str | None = None, date_to: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        from datetime import datetime as _dt
        stmt = scope_select(select(FeeReceipt), FeeReceipt).where(FeeReceipt.cancelled_at.is_(None))
        if date_from:
            stmt = stmt.where(FeeReceipt.received_at >= _dt.fromisoformat(date_from))
        if date_to:
            stmt = stmt.where(FeeReceipt.received_at <= _dt.fromisoformat(date_to))
        stmt = stmt.order_by(FeeReceipt.received_at.desc()).limit(limit)
        rows = list((await session.execute(stmt)).scalars().all())
        return [{"id": r.id, "number": r.number, "student_id": r.student_id, "amount": r.amount, "mode": r.mode, "received_at": r.received_at.isoformat() if r.received_at else None, "academic_year": r.academic_year, "reference": r.reference, "received_by": r.received_by, "received_from": r.received_from} for r in rows]

    @staticmethod
    async def student_transactions(session: AsyncSession, student_id: str) -> dict[str, Any]:
        ledger = await FeeService.ledger(session, student_id)
        adjustments = await FeeService.list_adjustments(session, student_id=student_id, limit=500)
        refunds = await FeeService.list_refunds(session, student_id=student_id, limit=500)
        return {"student_id": student_id, "ledger": ledger, "adjustments": adjustments, "refunds": refunds}

    @staticmethod
    async def debt_analysis(session: AsyncSession, *, limit: int = 500) -> dict[str, Any]:
        res = await FeeService.due_students(session, limit=limit, only_with_due=True)
        rows = res["items"] if isinstance(res, dict) else res
        buckets = {"0-5000": 0, "5001-20000": 0, "20001-50000": 0, "50001+": 0}
        for r in rows:
            due = float(r.get("due") or 0)
            if due <= 5000: buckets["0-5000"] += 1
            elif due <= 20000: buckets["5001-20000"] += 1
            elif due <= 50000: buckets["20001-50000"] += 1
            else: buckets["50001+"] += 1
        return {"total_students_with_due": res.get("total", len(rows)) if isinstance(res, dict) else len(rows), "total_due": _round(sum(float(r.get("due") or 0) for r in rows)), "buckets": buckets, "rows": rows[:100]}

    @staticmethod
    async def dues_projection(session: AsyncSession) -> dict[str, Any]:
        res = await FeeService.due_students(session, limit=5000, only_with_due=False)
        rows = res["items"] if isinstance(res, dict) else res
        projected = _round(sum(float(r.get("due") or 0) for r in rows))
        collected = _round(sum(float(r.get("paid") or 0) for r in rows))
        agreed = _round(sum(float(r.get("agreed") or 0) for r in rows))
        return {"agreed": agreed, "collected": collected, "projected_outstanding": projected, "collection_rate": round((collected / agreed * 100), 2) if agreed else 0.0}

    @staticmethod
    async def branch_collection(session: AsyncSession, *, date_from: str | None = None, date_to: str | None = None) -> dict[str, Any]:
        from datetime import datetime as _dt
        stmt = scope_select(select(FeeReceipt), FeeReceipt).where(FeeReceipt.cancelled_at.is_(None))
        if date_from:
            stmt = stmt.where(FeeReceipt.received_at >= _dt.fromisoformat(date_from))
        if date_to:
            stmt = stmt.where(FeeReceipt.received_at <= _dt.fromisoformat(date_to))
        rows = list((await session.execute(stmt)).scalars().all())
        by_branch: dict[str, float] = {}
        for r in rows:
            key = r.campus_id or "unassigned"
            by_branch[key] = _round(by_branch.get(key, 0.0) + float(r.amount or 0))
        return {"total": _round(sum(float(r.amount or 0) for r in rows)), "by_branch": by_branch}

    @staticmethod
    async def student_fee_structure_report(session: AsyncSession, student_id: str) -> dict[str, Any]:
        ledger = await FeeService.ledger(session, student_id)
        return {"student_id": student_id, "agreements": ledger.get("agreements", []), "lines": ledger.get("lines", []), "totals": ledger.get("totals", {})}

    @staticmethod
    async def dues_summary(session: AsyncSession) -> dict[str, Any]:
        res = await FeeService.due_students(session, limit=5000, only_with_due=False)
        rows = res["items"] if isinstance(res, dict) else res
        total_agreed = _round(sum(float(r.get("agreed") or 0) for r in rows))
        total_paid = _round(sum(float(r.get("paid") or 0) for r in rows))
        total_due = _round(sum(float(r.get("due") or 0) for r in rows))
        return {"students": res.get("total", len(rows)) if isinstance(res, dict) else len(rows), "agreed": total_agreed, "paid": total_paid, "due": total_due}

    @staticmethod
    async def due_students(
        session: AsyncSession,
        *,
        limit: int = 200,
        offset: int = 0,
        only_with_due: bool = True,
        academic_year: str | None = None,
    ) -> dict[str, Any]:
        """Students with dues. The daily dues list a school actually runs.

        Bulk-optimized: computes totals via grouped queries instead of per-student ledger calls.
        Preserves the ledger formula: due = agreed - paid - credit + debit + refunded.
        """
        stmt = scope_select(
            select(FeeAgreement).where(FeeAgreement.status == "active"),
            FeeAgreement,
        )
        if academic_year:
            stmt = stmt.where(FeeAgreement.academic_year == academic_year)
        agreements = list((await session.execute(stmt)).scalars().all())
        if not agreements:
            return {
                "items": [], "total": 0,
                "totals": {"agreed": 0.0, "paid": 0.0, "due": 0.0},
                "limit": limit, "offset": offset,
            }

        keys: list[tuple[str, str]] = []
        key_set: set[tuple[str, str]] = set()
        agreement_ids_by_key: dict[tuple[str, str], set[str]] = {}
        all_agreement_ids: set[str] = set()
        student_ids: set[str] = set()
        for a in agreements:
            k = (a.student_id, a.academic_year or "")
            if k not in key_set:
                key_set.add(k)
                keys.append(k)
            agreement_ids_by_key.setdefault(k, set()).add(a.id)
            all_agreement_ids.add(a.id)
            student_ids.add(a.student_id)

        # agreed: sum of agreement lines per student-year
        agreed_by_key: dict[tuple[str, str], float] = dict.fromkeys(keys, 0.0)
        if all_agreement_ids:
            agr_rows = (
                await session.execute(
                    scope_select(
                        select(FeeAgreement.student_id, FeeAgreement.academic_year, func.coalesce(func.sum(FeeAgreementLine.agreed_amount), 0))
                        .join(FeeAgreement, FeeAgreementLine.agreement_id == FeeAgreement.id)
                        .where(FeeAgreement.id.in_(all_agreement_ids))
                        .group_by(FeeAgreement.student_id, FeeAgreement.academic_year),
                        FeeAgreementLine,
                    )
                )
            ).all()
            for sid, yr, amt in agr_rows:
                k = (sid, yr or "")
                if k in agreed_by_key:
                    agreed_by_key[k] = _round(float(amt or 0))

        # paid: SQL aggregate by student-year; lightweight id rows for refund attribution
        paid_by_key: dict[tuple[str, str], float] = dict.fromkeys(keys, 0.0)
        receipt_ids_by_key: dict[tuple[str, str], set[str]] = {k: set() for k in keys}
        rec_agg = (
            await session.execute(
                scope_select(
                    select(
                        FeeReceipt.student_id,
                        FeeReceipt.academic_year,
                        func.coalesce(func.sum(FeeReceipt.amount), 0),
                    )
                    .where(FeeReceipt.student_id.in_(student_ids), FeeReceipt.cancelled_at.is_(None))
                    .group_by(FeeReceipt.student_id, FeeReceipt.academic_year),
                    FeeReceipt,
                )
            )
        ).all()
        for sid, yr, amt in rec_agg:
            k = (sid, yr or "")
            if k in paid_by_key:
                paid_by_key[k] = _round(float(amt or 0))
        rec_id_rows = (
            await session.execute(
                scope_select(
                    select(FeeReceipt.id, FeeReceipt.student_id, FeeReceipt.academic_year).where(
                        FeeReceipt.student_id.in_(student_ids), FeeReceipt.cancelled_at.is_(None)
                    ),
                    FeeReceipt,
                )
            )
        ).all()
        for rid, sid, yr in rec_id_rows:
            k = (sid, yr or "")
            if k in receipt_ids_by_key:
                receipt_ids_by_key[k].add(rid)

        # adjustments: SQL aggregate credit/debit by student-year
        credit_by_key: dict[tuple[str, str], float] = dict.fromkeys(keys, 0.0)
        debit_by_key: dict[tuple[str, str], float] = dict.fromkeys(keys, 0.0)
        adj_agg = (
            await session.execute(
                scope_select(
                    select(
                        FeeAdjustment.student_id,
                        FeeAdjustment.academic_year,
                        func.coalesce(func.sum(case((FeeAdjustment.kind.in_(tuple(CREDIT_KINDS)), FeeAdjustment.amount), else_=0)), 0),
                        func.coalesce(func.sum(case((FeeAdjustment.kind.in_(tuple(DEBIT_KINDS)), FeeAdjustment.amount), else_=0)), 0),
                    )
                    .where(FeeAdjustment.student_id.in_(student_ids))
                    .group_by(FeeAdjustment.student_id, FeeAdjustment.academic_year),
                    FeeAdjustment,
                )
            )
        ).all()
        for sid, yr, credit, debit in adj_agg:
            k = (sid, yr or "")
            if k in credit_by_key:
                credit_by_key[k] = _round(float(credit or 0))
                debit_by_key[k] = _round(float(debit or 0))

        # paid refunds linked to this student-year (agreement or receipt)
        refunded_by_key: dict[tuple[str, str], float] = dict.fromkeys(keys, 0.0)
        ref_rows = (
            await session.execute(
                scope_select(
                    select(FeeRefund.id, FeeRefund.student_id, FeeRefund.amount, FeeRefund.agreement_id, FeeRefund.receipt_id).where(
                        FeeRefund.student_id.in_(student_ids), FeeRefund.status == "paid"
                    ),
                    FeeRefund,
                )
            )
        ).all()
        for _rid, sid, amt, agreement_id, receipt_id in ref_rows:
            for k in keys:
                if k[0] != sid:
                    continue
                if (agreement_id and agreement_id in agreement_ids_by_key.get(k, set())) or (
                    receipt_id and receipt_id in receipt_ids_by_key.get(k, set())
                ):
                    refunded_by_key[k] = _round(refunded_by_key[k] + float(amt or 0))
                    break

        matched: list[dict[str, Any]] = []
        for k in keys:
            agreed = agreed_by_key.get(k, 0.0)
            paid = paid_by_key.get(k, 0.0)
            credit = credit_by_key.get(k, 0.0)
            debit = debit_by_key.get(k, 0.0)
            refunded = refunded_by_key.get(k, 0.0)
            due = _round(agreed - paid - credit + debit + refunded)
            if only_with_due and due <= 0:
                continue
            matched.append(
                {
                    "student_id": k[0],
                    "academic_year": k[1],
                    "agreed": agreed,
                    "paid": paid,
                    "due": due,
                }
            )
        total = len(matched)
        items = matched[offset : offset + limit] if limit else matched[offset:]
        # UI-015: server-side totals over ALL matching students (not the
        # capped page) so the header cannot silently undercount.
        totals = {
            "agreed": _round(sum(float(m["agreed"]) for m in matched)),
            "paid": _round(sum(float(m["paid"]) for m in matched)),
            "due": _round(sum(float(m["due"]) for m in matched)),
        }
        return {
            "items": items, "total": total, "totals": totals,
            "limit": limit, "offset": offset,
        }

    @staticmethod
    async def collection_board(
        session: AsyncSession,
        *,
        academic_year: str | None = None,
        limit: int = 200,
        offset: int = 0,
        receipt_limit: int = 500,
    ) -> dict[str, Any]:
        """Single batched payload for the Fees screen: dues, receipts, student context.

        Avoids the frontend downloading the whole student directory just to
        resolve admission numbers and class/section for the rows on screen.
        """
        from app.models.admission import Admission
        from app.models.department import Section
        from app.models.student_profile import StudentProfile

        dues = await FeeService.due_students(
            session, limit=limit, offset=offset, only_with_due=False, academic_year=academic_year
        )
        receipts = await FeeService.list_receipts(session, limit=receipt_limit)
        year_options = sorted(
            {r["academic_year"] for r in receipts if r.get("academic_year")}
            | {s["academic_year"] for s in dues["items"] if s.get("academic_year")},
            reverse=True,
        )
        needed_ids = {s["student_id"] for s in dues["items"]} | {r["student_id"] for r in receipts}
        context: dict[str, dict[str, Any]] = {}
        if needed_ids:
            admission_no = (
                select(Admission.admission_no)
                .where(Admission.student_id == User.id, Admission.institution_id == User.institution_id, Admission.deleted_at.is_(None))
                .order_by(Admission.enrolled_at.desc(), Admission.created_at.desc())
                .limit(1)
                .correlate(User)
                .scalar_subquery()
            )
            stmt = (
                scope_select(
                    select(
                        User.id, User.name, admission_no,
                        StudentProfile.class_level, Section.name, StudentProfile.village,
                        StudentProfile.father_name,
                    ), User,
                )
                .join(StudentProfile, User.id == StudentProfile.user_id, isouter=True)
                .join(Section, StudentProfile.section_id == Section.id, isouter=True)
                .where(User.id.in_(needed_ids))
            )
            for row in (await session.execute(stmt)).all():
                context[row[0]] = {
                    "student_id": row[0], "name": row[1], "admission_no": row[2],
                    "class_level": row[3], "section": row[4], "village": row[5],
                    "father_name": row[6],
                }
        return {
            "students": dues["items"], "total": dues["total"], "totals": dues["totals"],
            "limit": dues["limit"], "offset": dues["offset"],
            "receipts": receipts, "student_context": context, "year_options": year_options,
        }

    @staticmethod
    def structure_fits_context(
        structure: FeeStructure,
        *,
        programme_id: str | None,
        campus_id: str | None,
        academic_year: str | None,
        service: str | None,
    ) -> bool:
        """Whether a fee template may be applied to this admission context."""
        if structure.programme_id and structure.programme_id != programme_id:
            return False
        if structure.campus_id and structure.campus_id != campus_id:
            return False
        if structure.academic_year and structure.academic_year != academic_year:
            return False
        if structure.service and structure.service != service:
            return False
        return True

    @staticmethod
    async def resolve_structure_for_context(
        session: AsyncSession,
        *,
        programme_id: str | None,
        campus_id: str | None,
        academic_year: str | None,
        service: str | None,
    ) -> FeeStructure | None:
        """Find the best active fee structure for programme / campus / year / service."""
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
        scored: list[tuple[float, int, FeeStructure]] = []
        for structure in structures:
            if not FeeService.structure_fits_context(
                structure,
                programme_id=programme_id,
                campus_id=campus_id,
                academic_year=academic_year,
                service=service,
            ):
                continue
            score = 0.0
            if structure.service and structure.service == service:
                score += 8
            elif structure.service is None:
                score += 1
            else:
                continue
            if programme_id and structure.programme_id == programme_id:
                score += 4
            elif structure.programme_id is None:
                score += 1
            if campus_id and structure.campus_id == campus_id:
                score += 4
            elif structure.campus_id is None:
                score += 1
            if academic_year and structure.academic_year == academic_year:
                score += 2
            elif structure.academic_year is None:
                score += 0.5
            scored.append((score, structure.version or 1, structure))
        if not scored:
            return None
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return scored[0][2]

    @staticmethod
    async def replace_agreement_for_student(
        session: AsyncSession,
        *,
        student_id: str,
        admission_id: str | None,
        structure: FeeStructure,
        academic_year: str | None,
        agreed_by: str | None = None,
    ) -> FeeAgreement | None:
        """Switch a student's active fee agreement for the year to ``structure``."""
        year = academic_year or structure.academic_year
        if not year:
            raise FeeError("Academic year is required to apply fees")
        active = list(
            (
                await session.execute(
                    scope_select(
                        select(FeeAgreement).where(
                            FeeAgreement.student_id == student_id,
                            FeeAgreement.academic_year == year,
                            FeeAgreement.status == "active",
                        ),
                        FeeAgreement,
                    )
                )
            )
            .scalars()
            .all()
        )
        if (
            len(active) == 1
            and active[0].structure_id == structure.id
            and (admission_id is None or active[0].admission_id in (None, admission_id))
        ):
            if admission_id and active[0].admission_id is None:
                active[0].admission_id = admission_id
                await session.flush()
            return active[0]
        for agreement in active:
            agreement.status = "superseded"
            agreement.updated_at = datetime.now(UTC)
        await session.flush()
        await FeeService._apply_structure_in(
            session,
            student_id=student_id,
            structure_code=structure.id,
            academic_year=year,
            admission_id=admission_id,
            agreed_by=agreed_by,
        )
        return (
            await session.execute(
                scope_select(
                    select(FeeAgreement).where(
                        FeeAgreement.student_id == student_id,
                        FeeAgreement.academic_year == year,
                        FeeAgreement.status == "active",
                    ),
                    FeeAgreement,
                )
            )
        ).scalars().first()

    @staticmethod
    async def apply_structure_to_group(
        session: AsyncSession, *, structure_code: str, academic_year: str | None = None,
        program_id: str | None = None, section_id: str | None = None, year: int | None = None, limit: int = 500,
    ) -> dict[str, Any]:
        from app.models.student_profile import StudentProfile
        stmt = scope_select(select(StudentProfile.user_id), StudentProfile)
        if program_id:
            stmt = stmt.where(StudentProfile.program_id == program_id)
        if section_id:
            stmt = stmt.where(StudentProfile.section_id == section_id)
        if year is not None:
            stmt = stmt.where(StudentProfile.year == year)
        stmt = stmt.limit(limit)
        student_ids = [r for r in (await session.execute(stmt)).scalars().all() if r]
        applied, skipped = [], []
        for sid in student_ids:
            try:
                res = await FeeService.apply_structure(session, student_id=sid, structure_code=structure_code, academic_year=academic_year)
                applied.append({"student_id": sid, "agreement_id": res.get("agreement_id") or res.get("id")})
            except Exception as e:
                skipped.append({"student_id": sid, "error": str(e)})
        return {"applied": len(applied), "skipped": len(skipped), "items": applied[:50], "errors": skipped[:50]}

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
        await Outbox.publish(
            session,
            event_type="fee.rollover.completed",
            aggregate_type="fee_rollover",
            aggregate_id=f"{from_year}->{to_year}:{structure_code}",
            payload={
                "from_year": from_year,
                "to_year": to_year,
                "structure_code": structure_code,
                "scanned": len(students),
                "applied": applied,
                "skipped": skipped,
                "failed_count": len(failed),
                "actor_id": actor_id,
            },
        )
        logger.info(
            "fee rollover %s -> %s: applied=%s skipped=%s failed=%s actor=%s",
            from_year, to_year, applied, skipped, len(failed), actor_id,
        )
        return {
            "from_year": from_year,
            "to_year": to_year,
            "scanned": len(students),
            "applied": applied,
            "skipped": skipped,
            "failed": failed,
        }

    # ------------------------------------------------------------------
    # refunds - payout
    # ------------------------------------------------------------------
    @staticmethod
    async def approve_refund(
        refund_id: str,
        *,
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Approve a requested refund through the ``fee.refund`` workflow."""
        if session is not None:
            return await FeeService._approve_refund_in(
                session, refund_id, actor_id, actor_capabilities
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._approve_refund_in(
                own, refund_id, actor_id, actor_capabilities
            )
            await own.commit()
            return out

    @staticmethod
    async def _approve_refund_in(
        session: AsyncSession,
        refund_id: str,
        actor_id: str | None,
        actor_capabilities: list[str] | None = None,
    ) -> dict[str, Any]:
        refund = (
            await session.execute(
                scope_select(select(FeeRefund).where(FeeRefund.id == refund_id), FeeRefund)
            )
        ).scalar_one_or_none()
        if refund is None:
            raise FeeNotFoundError(f"No refund {refund_id!r}")

        if not refund.workflow_instance_id:
            raise FeeStateError("Refund has no workflow instance")
        instance = await WorkflowEngine.get_instance(session, refund.workflow_instance_id)
        if instance is None:
            raise FeeStateError("Refund workflow instance not found")

        approve_moves = [
            tr
            for tr in await WorkflowEngine.transitions_for(
                session, refund.workflow_code, instance.state
            )
            if tr.action == "approve"
        ]
        if not approve_moves:
            # Idempotent replay once approved (or already paid out).
            if refund.status in ("approved", "paid"):
                return {"id": refund.id, "status": refund.status, "amount": refund.amount}
            raise FeeStateError(
                f"Refund cannot be approved from workflow state {instance.state!r}"
            )

        # Pass the caller's real permissions through — never fabricate the
        # seeded capability so unauthorized service callers are rejected.
        await WorkflowEngine.act(
            instance_id=refund.workflow_instance_id,
            action="approve",
            actor_id=actor_id,
            actor_capabilities=list(actor_capabilities or []),
            session=session,
        )

        refund.status = "approved"
        await session.flush()
        await record_tenant_audit(
            session,
            institution_id=refund.institution_id,
            actor_id=actor_id or "system",
            action="fee.refund.approved",
            target_id=refund.id,
            detail={"student_id": refund.student_id, "amount": float(refund.amount or 0), "receipt_id": refund.receipt_id, "workflow_instance_id": refund.workflow_instance_id},
        )
        return {"id": refund.id, "status": refund.status, "amount": refund.amount}

    @staticmethod
    async def mark_refund_paid(
        refund_id: str,
        *,
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Mark an approved refund as paid out.

        The workflow is the authority; this method transitions the workflow and mirrors status.
        """
        if session is not None:
            return await FeeService._mark_refund_paid_in(
                session, refund_id, actor_id, actor_capabilities
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await FeeService._mark_refund_paid_in(
                own, refund_id, actor_id, actor_capabilities
            )
            await own.commit()
            return out

    @staticmethod
    async def _mark_refund_paid_in(
        session: AsyncSession,
        refund_id: str,
        actor_id: str | None,
        actor_capabilities: list[str] | None = None,
    ) -> dict[str, Any]:
        refund = (
            await session.execute(
                scope_select(select(FeeRefund).where(FeeRefund.id == refund_id), FeeRefund)
            )
        ).scalar_one_or_none()
        if refund is None:
            raise FeeNotFoundError(f"No refund {refund_id!r}")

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
            if refund.status == "paid":
                return {"id": refund.id, "status": refund.status, "amount": refund.amount}
            raise FeeStateError(
                f"Refund cannot be paid from workflow state {instance.state!r}"
            )

        # Pass the caller's real permissions through.  Fabricating the seeded
        # capability here would make the workflow engine's actor-capability
        # check unable to reject an unauthorized service-level caller.
        await WorkflowEngine.act(
            instance_id=refund.workflow_instance_id,
            action="pay",
            actor_id=actor_id,
            actor_capabilities=list(actor_capabilities or []),
            session=session,
        )

        refund.status = "paid"
        refund.paid_at = datetime.now(UTC)
        refund.paid_by = actor_id
        await session.flush()
        await record_tenant_audit(
            session,
            institution_id=refund.institution_id,
            actor_id=actor_id or "system",
            action="fee.refund.paid",
            target_id=refund.id,
            detail={"student_id": refund.student_id, "amount": float(refund.amount or 0), "receipt_id": refund.receipt_id, "workflow_instance_id": refund.workflow_instance_id},
        )
        return {"id": refund.id, "status": refund.status, "amount": refund.amount}


__all__ = [
    "FeeError",
    "FeeNotFoundError",
    "FeeService",
    "FeeStateError",
]

