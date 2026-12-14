import logging
from calendar import monthrange  # noqa: F401  (reserved for future monthly quotas)
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.leave_request import LeaveRequest
from app.models.user import User

logger = logging.getLogger(__name__)

# Annual quota per leave type. OD (on-duty) does not consume a balance.
LEAVE_QUOTAS: dict[str, int] = {"CL": 8, "SL": 8, "EL": 15}
STUDENT_LEAVE_QUOTAS: dict[str, int] = {"CL": 5, "SL": 5, "EL": 10}


def _to_naive(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=None) if dt and dt.tzinfo else dt


class LeaveService:
    # ── helpers ────────────────────────────────────────────────────────────
    @staticmethod
    def _days_between(from_date: date, to_date: date) -> int:
        return (to_date - from_date).days + 1

    @staticmethod
    async def _serialize_many(session, requests: list[LeaveRequest]) -> list[dict]:
        """Attach faculty/substitute/reviewer display names in one batched query."""
        if not requests:
            return []

        user_ids = {r.faculty_id for r in requests}
        user_ids |= {r.reviewed_by for r in requests if r.reviewed_by}
        user_ids |= {r.substitute_faculty_id for r in requests if r.substitute_faculty_id}
        names: dict[str, str] = {}
        if user_ids:
            rows = (
                await session.execute(scope_select(select(User.id, User.name), User).where(User.id.in_(user_ids)))
            ).all()
            names = dict(rows)

        # One batched read for every attachment on this page of leave rows.
        from app.models.artifact import Artifact

        attachments: dict[str, list[dict]] = {r.id: [] for r in requests}
        artifact_rows = (
            await session.execute(
                scope_select(select(Artifact), Artifact).where(
                    Artifact.entity_type == "leave_request",
                    Artifact.entity_id.in_(list(attachments)),
                    Artifact.is_active.is_(True),
                )
            )
        ).scalars().all()
        for artifact in artifact_rows:
            attachments.setdefault(artifact.entity_id, []).append(
                {
                    "artifact_id": artifact.id,
                    "file_name": artifact.storage_path.rsplit("/", 1)[-1],
                    "mime": artifact.mime,
                    "size_bytes": artifact.size_bytes,
                    "security_status": artifact.security_status,
                }
            )

        out = []
        for r in requests:
            reviewer = names.get(r.reviewed_by) if r.reviewed_by else None
            created = _to_naive(r.created_at)
            out.append(
                {
                    "id": r.id,
                    "faculty_id": r.faculty_id,
                    "faculty_name": names.get(r.faculty_id),
                    "applicant_type": getattr(r, "applicant_type", "faculty"),
                    "leave_type": r.leave_type,
                    "from_date": r.from_date.isoformat(),
                    "to_date": r.to_date.isoformat(),
                    "days": r.days,
                    "reason": r.reason,
                    "substitute_faculty_id": r.substitute_faculty_id,
                    "substitute_name": names.get(r.substitute_faculty_id)
                    if r.substitute_faculty_id
                    else None,
                    "status": r.status,
                    "reviewed_by": r.reviewed_by,
                    "reviewer_name": reviewer,
                    "review_comment": r.review_comment,
                    "created_at": created.isoformat() + "Z" if created else None,
                    "attachments": attachments.get(r.id, []),
                }
            )
        return out

    @staticmethod
    async def _reject_overlap(
        session,
        *,
        applicant_id: str,
        applicant_type: str,
        from_date: date,
        to_date: date,
    ) -> None:
        """API-019: reject a second active leave whose dates intersect."""
        stmt = (
            scope_select(select(LeaveRequest.id), LeaveRequest)
            .where(
                LeaveRequest.faculty_id == applicant_id,
                LeaveRequest.applicant_type == applicant_type,
                LeaveRequest.status.in_(["pending", "approved"]),
                LeaveRequest.from_date <= to_date,
                LeaveRequest.to_date >= from_date,
            )
            .limit(1)
        )
        if (await session.execute(stmt)).first() is not None:
            raise ValueError("Leave overlaps an existing pending or approved request")

    @staticmethod
    async def _quota_warning(
        session,
        applicant_id: str,
        leave_type: str,
        days: int,
        *,
        student: bool,
    ) -> str | None:
        """API-019: warn at apply time; the review path still enforces quota."""
        quotas = STUDENT_LEAVE_QUOTAS if student else LEAVE_QUOTAS
        if leave_type not in quotas:
            return None
        balances = await LeaveService._balances(session, applicant_id, student=student)
        remaining = balances[leave_type]["remaining"]
        if days > remaining:
            return f"{leave_type} quota may be exceeded: {remaining} days remaining"
        return None

    # ── faculty actions ────────────────────────────────────────────────────
    @staticmethod
    async def apply(
        faculty_id: str,
        institution_id: str | None,
        leave_type: str,
        from_date: date,
        to_date: date,
        reason: str,
        substitute_faculty_id: str | None = None,
        attachment_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        if to_date < from_date:
            raise ValueError("to_date must be on or after from_date")

        days = LeaveService._days_between(from_date, to_date)

        factory = get_session_factory()
        async with factory() as session:
            await LeaveService._reject_overlap(
                session,
                applicant_id=faculty_id,
                applicant_type="faculty",
                from_date=from_date,
                to_date=to_date,
            )
            request = LeaveRequest(
                institution_id=institution_id,
                faculty_id=faculty_id,
                leave_type=leave_type,
                from_date=from_date,
                to_date=to_date,
                days=days,
                reason=reason.strip(),
                substitute_faculty_id=substitute_faculty_id,
                status="pending",
            )
            session.add(request)
            await session.flush()
            if attachment_ids:
                from app.services.storage.artifact_service import (
                    ArtifactService,
                    ArtifactServiceError,
                )

                try:
                    await ArtifactService.bind(
                        session,
                        artifact_ids=attachment_ids,
                        entity_type="leave_request",
                        entity_id=request.id,
                        actor_id=faculty_id,
                    )
                except ArtifactServiceError as exc:
                    raise ValueError(exc.message) from exc
            await session.commit()
            await session.refresh(request)
            return {
                "id": request.id,
                "days": days,
                "status": request.status,
                "quota_warning": await LeaveService._quota_warning(
                    session, faculty_id, leave_type, days, student=False
                ),
            }

    @staticmethod
    async def list_mine(faculty_id: str) -> dict[str, Any]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                (
                    await session.execute(
                        scope_select(select(LeaveRequest), LeaveRequest)
                        .where(LeaveRequest.faculty_id == faculty_id)
                        .order_by(LeaveRequest.created_at.desc())
                    )
                )
                .scalars()
                .all()
            )

            requests = await LeaveService._serialize_many(session, list(rows))
            balances = await LeaveService._balances(session, faculty_id)

        return {"requests": requests, "balances": balances}

    @staticmethod
    async def cancel(faculty_id: str, request_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            req = (
                await session.execute(
                    scope_select(select(LeaveRequest), LeaveRequest)
                    .where(LeaveRequest.id == request_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if not req or req.faculty_id != faculty_id:
                raise LookupError("Leave request not found")
            if req.status != "pending":
                raise ValueError("Only pending requests can be cancelled")
            req.status = "cancelled"
            await session.commit()

    # ── student actions ──────────────────────────────────────────────────
    @staticmethod
    async def apply_student(
        user_id: str,
        institution_id: str | None,
        leave_type: str,
        from_date: date,
        to_date: date,
        reason: str,
        attachment_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        if to_date < from_date:
            raise ValueError("to_date must be on or after from_date")

        days = LeaveService._days_between(from_date, to_date)

        factory = get_session_factory()
        async with factory() as session:
            await LeaveService._reject_overlap(
                session,
                applicant_id=user_id,
                applicant_type="student",
                from_date=from_date,
                to_date=to_date,
            )
            request = LeaveRequest(
                institution_id=institution_id,
                faculty_id=user_id,
                applicant_type="student",
                leave_type=leave_type,
                from_date=from_date,
                to_date=to_date,
                days=days,
                reason=reason.strip(),
                status="pending",
            )
            session.add(request)
            await session.flush()
            if attachment_ids:
                from app.services.storage.artifact_service import (
                    ArtifactService,
                    ArtifactServiceError,
                )

                try:
                    await ArtifactService.bind(
                        session,
                        artifact_ids=attachment_ids,
                        entity_type="leave_request",
                        entity_id=request.id,
                        actor_id=user_id,
                    )
                except ArtifactServiceError as exc:
                    raise ValueError(exc.message) from exc
            await session.commit()
            await session.refresh(request)
            return {
                "id": request.id,
                "days": days,
                "status": request.status,
                "quota_warning": await LeaveService._quota_warning(
                    session, user_id, leave_type, days, student=True
                ),
            }

    @staticmethod
    async def list_mine_student(user_id: str) -> dict[str, Any]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                (
                    await session.execute(
                        scope_select(select(LeaveRequest), LeaveRequest)
                        .where(
                            LeaveRequest.faculty_id == user_id,
                            LeaveRequest.applicant_type == "student",
                        )
                        .order_by(LeaveRequest.created_at.desc())
                    )
                )
                .scalars()
                .all()
            )

            requests = await LeaveService._serialize_many(session, list(rows))
            balances = await LeaveService._balances(session, user_id, student=True)

        return {"requests": requests, "balances": balances}

    @staticmethod
    async def cancel_student(user_id: str, request_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            req = (
                await session.execute(scope_select(select(LeaveRequest), LeaveRequest).where(LeaveRequest.id == request_id))
            ).scalar_one_or_none()
            if not req or req.faculty_id != user_id:
                raise LookupError("Leave request not found")
            if req.status != "pending":
                raise ValueError("Only pending requests can be cancelled")
            req.status = "cancelled"
            await session.commit()

    @staticmethod
    async def _balances(
        session, faculty_id: str, student: bool = False
    ) -> dict[str, dict[str, int]]:
        """Approved days per type within the current calendar year vs quota."""
        quotas = STUDENT_LEAVE_QUOTAS if student else LEAVE_QUOTAS
        year_start = date(datetime.now(UTC).year, 1, 1)
        stmt = (
            scope_select(select(LeaveRequest.leave_type, func.coalesce(func.sum(LeaveRequest.days), 0)), LeaveRequest)
            .where(
                LeaveRequest.faculty_id == faculty_id,
                LeaveRequest.status == "approved",
                LeaveRequest.from_date >= year_start,
            )
            .group_by(LeaveRequest.leave_type)
        )
        if student:
            stmt = stmt.where(LeaveRequest.applicant_type == "student")
        used_rows = (await session.execute(stmt)).all()
        used = {lt: int(n or 0) for lt, n in used_rows}
        return {
            lt: {
                "total": quota,
                "used": min(used.get(lt, 0), quota),
                "remaining": max(quota - used.get(lt, 0), 0),
            }
            for lt, quota in quotas.items()
        }

    # ── admin actions ──────────────────────────────────────────────────────
    @staticmethod
    async def admin_list(
        status_filter: str | None = None, applicant_type: str | None = None,
        user_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(LeaveRequest), LeaveRequest).order_by(LeaveRequest.created_at.desc()).limit(500)
            if status_filter:
                stmt = stmt.where(LeaveRequest.status == status_filter)
            if applicant_type:
                stmt = stmt.where(LeaveRequest.applicant_type == applicant_type)
            if user_ids:
                stmt = stmt.where(LeaveRequest.faculty_id.in_(user_ids))
            requests = (await session.execute(stmt)).scalars().all()
            return await LeaveService._serialize_many(session, list(requests))

    @staticmethod
    async def review(
        reviewer_id: str, request_id: str, action: str, comment: str | None = None
    ) -> dict[str, Any]:
        new_status = "approved" if action == "approve" else "rejected"
        factory = get_session_factory()
        async with factory() as session:
            req = (
                await session.execute(
                    scope_select(select(LeaveRequest), LeaveRequest)
                    .where(LeaveRequest.id == request_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if not req:
                raise LookupError("Leave request not found")
            if req.status != "pending":
                raise ValueError(f"Request already {req.status}")

            # Reject over-quota approval attempts for balanced types
            if new_status == "approved" and req.leave_type in LEAVE_QUOTAS:
                is_student = getattr(req, "applicant_type", "faculty") == "student"
                balances = await LeaveService._balances(session, req.faculty_id, student=is_student)
                bal = balances[req.leave_type]
                if req.days > bal["remaining"]:
                    raise ValueError(
                        f"{req.leave_type} quota exceeded: "
                        f"{bal['used']}/{bal['total']} used, requested {req.days}"
                    )

            req.status = new_status
            req.reviewed_by = reviewer_id
            req.reviewed_at = datetime.now(UTC)
            req.review_comment = comment
            await session.commit()
            return {"id": req.id, "status": req.status}
