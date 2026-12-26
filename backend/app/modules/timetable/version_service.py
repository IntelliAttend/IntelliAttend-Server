"""Timetable version service — draft/edit/validate/publish/retire."""

import logging
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.context import get_required_tenant
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.timetable_version import TimetableEntry, TimetableVersion

logger = logging.getLogger(__name__)


def _tenant_id() -> str:
    """The campus behind the request; never a hardcoded tenant."""
    return get_required_tenant().tenant_id


class TimetableVersionService:
    @staticmethod
    async def list_versions(section_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            res = await session.execute(
                scope_select(select(TimetableVersion), TimetableVersion)
                .where(TimetableVersion.section_id == section_id)
                .order_by(TimetableVersion.version_no.desc())
            )
            rows = res.scalars().all()
            return [
                {
                    "id": r.id,
                    "section_id": r.section_id,
                    "term_id": r.term_id,
                    "grid_id": r.grid_id,
                    "status": r.status,
                    "version_no": r.version_no,
                    "effective_from": r.effective_from.isoformat() if r.effective_from else None,
                    "created_by": r.created_by,
                    "published_by": r.published_by,
                    "published_at": r.published_at.isoformat() if r.published_at else None,
                    "notes": r.notes,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]

    @staticmethod
    async def create_draft(
        section_id: str,
        term_id: str | None = None,
        grid_id: str | None = None,
        source_version_id: str | None = None,
        created_by: str | None = None,
        notes: str | None = None,
    ) -> str:
        factory = get_session_factory()
        async with factory() as session:
            # next version number
            res = await session.execute(
                scope_select(select(TimetableVersion.version_no), TimetableVersion)
                .where(TimetableVersion.section_id == section_id)
                .order_by(TimetableVersion.version_no.desc())
                .limit(1)
            )
            last = res.scalar_one_or_none() or 0
            import uuid

            vid = f"ttv_{uuid.uuid4().hex[:12]}"
            ver = TimetableVersion(
                id=vid,
                institution_id=_tenant_id(),
                section_id=section_id,
                term_id=term_id,
                grid_id=grid_id,
                status="draft",
                version_no=last + 1,
                source_version_id=source_version_id,
                created_by=created_by,
                notes=notes,
            )
            session.add(ver)
            # clone entries if source provided
            if source_version_id:
                src = guard_fetch_or_none(
                    await session.get(TimetableVersion, source_version_id)
                )
                if src:
                    e_res = await session.execute(
                        select(TimetableEntry).where(TimetableEntry.version_id == source_version_id)
                    )
                    for e in e_res.scalars().all():
                        session.add(
                            TimetableEntry(
                                version_id=vid,
                                day_of_week=e.day_of_week,
                                period_id=e.period_id,
                                period_number=e.period_number,
                                course_code=e.course_code,
                                faculty_id=e.faculty_id,
                                room_id=e.room_id,
                                slot_type=e.slot_type,
                                is_lab=e.is_lab,
                                notes=e.notes,
                            )
                        )
            await session.commit()
            return vid

    @staticmethod
    async def sync_from_slots(version_id: str) -> dict:
        """Replace a draft's entries with the section's edited weekly grid.

        The admin edits the grid on the timetable screen; publication must
        reflect exactly that grid, so entries are derived from the section's
        timetable slots (one row per placed subject) rather than maintained as
        a second, drifting store.
        """
        from app.models.enrollment import TimetableSlot
        from app.models.slot_definition import SlotDefinition

        factory = get_session_factory()
        async with factory() as session:
            ver = guard_fetch_or_none(await session.get(TimetableVersion, version_id))
            if not ver or ver.status != "draft":
                raise ValueError("Version not editable (not draft)")

            slots = (
                await session.execute(
                    scope_select(
                        select(TimetableSlot).where(
                            TimetableSlot.section_id == ver.section_id
                        ),
                        TimetableSlot,
                    )
                )
            ).scalars().all()
            defs = (
                await session.execute(scope_select(select(SlotDefinition), SlotDefinition))
            ).scalars().all()
            def_by_id = {d.id: d for d in defs}
            def_by_time = {(d.start_time, d.end_time): d for d in defs}

            old = (
                await session.execute(
                    select(TimetableEntry).where(TimetableEntry.version_id == version_id)
                )
            ).scalars().all()
            for entry in old:
                await session.delete(entry)
            await session.flush()

            count = 0
            for slot in slots:
                definition = def_by_id.get(slot.slot_definition_id) or def_by_time.get(
                    (slot.start_time, slot.end_time)
                )
                session.add(
                    TimetableEntry(
                        version_id=version_id,
                        day_of_week=int(slot.day_of_week),
                        period_id=None,
                        period_number=definition.period_number if definition else None,
                        entry_kind="class",
                        course_code=slot.course_code,
                        faculty_id=slot.faculty_id,
                        room_id=slot.room_id,
                        slot_type=slot.slot_type if slot.slot_type in ("regular", "lab", "break") else "regular",
                        is_lab=slot.slot_type == "lab",
                    )
                )
                count += 1
            await session.commit()
            return {"synced": count, "section_id": ver.section_id}

    @staticmethod
    async def get_version(version_id: str) -> dict | None:
        factory = get_session_factory()
        async with factory() as session:
            ver = guard_fetch_or_none(await session.get(TimetableVersion, version_id))
            if not ver:
                return None
            e_res = await session.execute(
                select(TimetableEntry).where(TimetableEntry.version_id == version_id)
            )
            entries = e_res.scalars().all()
            return {
                "id": ver.id,
                "section_id": ver.section_id,
                "term_id": ver.term_id,
                "grid_id": ver.grid_id,
                "status": ver.status,
                "version_no": ver.version_no,
                "effective_from": ver.effective_from.isoformat() if ver.effective_from else None,
                "created_by": ver.created_by,
                "published_by": ver.published_by,
                "published_at": ver.published_at.isoformat() if ver.published_at else None,
                "notes": ver.notes,
                "entries": [
                    {
                        "id": e.id,
                        "day_of_week": e.day_of_week,
                        "period_id": e.period_id,
                        "period_number": e.period_number,
                        "entry_kind": e.entry_kind,
                        "course_code": e.course_code,
                        "exam_series_id": e.exam_series_id,
                        "faculty_id": e.faculty_id,
                        "room_id": e.room_id,
                        "slot_type": e.slot_type,
                        "is_lab": e.is_lab,
                        "notes": e.notes,
                    }
                    for e in entries
                ],
            }

    @staticmethod
    async def upsert_entry(
        version_id: str,
        day_of_week: int,
        period_number: int | None = None,
        period_id: int | None = None,
        entry_kind: str = "class",
        course_code: str | None = None,
        exam_series_id: int | None = None,
        faculty_id: str | None = None,
        room_id: str | None = None,
        slot_type: str = "regular",
        is_lab: bool = False,
        notes: str | None = None,
    ) -> None:
        factory = get_session_factory()
        async with factory() as session:
            ver = guard_fetch_or_none(await session.get(TimetableVersion, version_id))
            if not ver or ver.status != "draft":
                raise ValueError("Version not editable (not draft)")
            # find existing entry for this day+period
            res = await session.execute(
                select(TimetableEntry).where(
                    TimetableEntry.version_id == version_id,
                    TimetableEntry.day_of_week == day_of_week,
                    TimetableEntry.period_number == period_number,
                )
            )
            entry = res.scalar_one_or_none()
            if course_code is None:
                # delete entry
                if entry:
                    await session.delete(entry)
                    await session.commit()
                return
            if entry:
                entry.entry_kind = entry_kind
                entry.course_code = course_code
                entry.exam_series_id = exam_series_id
                entry.faculty_id = faculty_id
                entry.room_id = room_id
                entry.slot_type = slot_type
                entry.is_lab = is_lab
                entry.notes = notes
                entry.period_id = period_id
            else:
                session.add(
                    TimetableEntry(
                        version_id=version_id,
                        day_of_week=day_of_week,
                        period_id=period_id,
                        period_number=period_number,
                        entry_kind=entry_kind,
                        course_code=course_code,
                        exam_series_id=exam_series_id,
                        faculty_id=faculty_id,
                        room_id=room_id,
                        slot_type=slot_type,
                        is_lab=is_lab,
                        notes=notes,
                    )
                )
            await session.commit()

    @staticmethod
    async def validate(version_id: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            ver = guard_fetch_or_none(await session.get(TimetableVersion, version_id))
            if not ver:
                raise ValueError("Version not found")
            e_res = await session.execute(
                select(TimetableEntry).where(TimetableEntry.version_id == version_id)
            )
            entries = e_res.scalars().all()
            conflicts = []
            # faculty conflicts
            seen_faculty = {}
            for e in entries:
                key = (e.day_of_week, e.period_number, e.faculty_id)
                if e.faculty_id and key in seen_faculty:
                    conflicts.append({"type": "faculty", "day": e.day_of_week, "period": e.period_number, "faculty_id": e.faculty_id})
                seen_faculty[key] = True
            # room conflicts
            seen_room = {}
            for e in entries:
                key = (e.day_of_week, e.period_number, e.room_id)
                if e.room_id and key in seen_room:
                    conflicts.append({"type": "room", "day": e.day_of_week, "period": e.period_number, "room_id": e.room_id})
                seen_room[key] = True
            return {"valid": len(conflicts) == 0, "conflicts": conflicts}

    @staticmethod
    async def publish(version_id: str, effective_from: str | None = None, published_by: str | None = None) -> None:
        factory = get_session_factory()
        async with factory() as session:
            ver = guard_fetch_or_none(await session.get(TimetableVersion, version_id))
            if not ver or ver.status != "draft":
                raise ValueError("Only draft versions can be published")
            v = await TimetableVersionService.validate(version_id)
            if not v["valid"]:
                raise ValueError(f"Cannot publish: {v['conflicts']}")
            # retire previous published for same section/term
            res = await session.execute(
                scope_select(select(TimetableVersion), TimetableVersion).where(
                    TimetableVersion.section_id == ver.section_id,
                    TimetableVersion.term_id == ver.term_id,
                    TimetableVersion.status == "published",
                )
            )
            for prev in res.scalars().all():
                prev.status = "retired"
            ver.status = "published"
            ver.published_by = published_by
            ver.published_at = datetime.now(UTC)
            if effective_from:
                from datetime import date

                ver.effective_from = date.fromisoformat(effective_from)

            # Collect affected rooms before commit
            e_res = await session.execute(
                select(TimetableEntry.room_id).where(TimetableEntry.version_id == version_id)
            )
            room_ids = {r[0] for r in e_res.all() if r[0]}
            await session.commit()

            # Invalidate SmartBoard hydration cache (best-effort, outside transaction)
            from app.services.board.board_hydration_service import BoardHydrationService

            for rid in room_ids:
                try:
                    await BoardHydrationService.invalidate(rid)
                except Exception as exc:
                    logger.warning("Hydration invalidation failed for room %s: %s", rid, exc)

    @staticmethod
    async def retire(version_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            ver = guard_fetch_or_none(await session.get(TimetableVersion, version_id))
            if not ver:
                raise ValueError("Version not found")
            ver.status = "retired"
            await session.commit()
