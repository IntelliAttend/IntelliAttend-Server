"""Branch/campus access and data-scope helpers.

Two separate notions:

* **accessible campuses** — what a person may ever see. Institution-wide roles
  (admin, principal, institution_admin) reach every active campus. Every other
  role reaches only the campuses assigned to it in ``user_campuses``; an empty
  assignment is fail-closed (no branch data).
* **active campus** — the branch selected for the request (``X-Campus-ID``).
  Queries are filtered to it; without a selection a branch-scoped user is
  filtered to their whole accessible set.

Reads of tables that carry ``campus_id`` are filtered automatically by the
session hook (tenant_session.filter_by_campus). Tables without the column are
linked through their real relationship (admissions for students/sections,
user_campuses for staff, student admissions for fee agreements). Services whose
queries alias entities directly (student/faculty lists, dashboard stats) call
the clause helpers here explicitly.
"""

from __future__ import annotations

from sqlalchemy import and_, false, or_, select, true

from app.core.tenancy.context import get_tenant_context

#: Roles that see every branch and can switch freely between all campuses.
ALL_CAMPUS_ROLES: frozenset[str] = frozenset(
    {"admin", "principal", "institution_admin", "super_admin"}
)


async def resolve_accessible_campuses(
    session, *, institution_id: str, user_id: str, role: str
) -> frozenset[str] | None:
    """Campuses this user may access: None = all (institution-wide role)."""
    from app.models.campus import Campus
    from app.models.institution_role import UserRole
    from app.models.user_campus import UserCampus

    role_keys = set(
        (
            await session.execute(
                select(UserRole.role_key).where(
                    UserRole.user_id == user_id,
                    UserRole.institution_id == institution_id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not role_keys and role:
        role_keys = {role}

    # Load role scope rows (needed for both campus-scoped and mixed-role checks)
    role_scope_rows = (
        await session.execute(
            select(UserRole.scope_type, UserRole.scope_id).where(
                UserRole.user_id == user_id,
                UserRole.institution_id == institution_id,
            )
        )
    ).all()

    # Bug 1 fix: if ANY campus-scoped UserRole row exists, fail closed —
    # intersect UserCampus with role campus IDs, never return None (all campuses).
    # This applies even when the user also has an institution-wide role (mixed roles).
    has_campus_scoped_role = any(
        st == "campus" and sid for st, sid in role_scope_rows
    )
    role_campus_ids: set[str] = {
        sid for st, sid in role_scope_rows if st == "campus" and sid
    }

    # Institution-wide roles only grant all campuses if NO campus-scoped role exists
    if role_keys & ALL_CAMPUS_ROLES and not has_campus_scoped_role:
        return None

    try:
        rows = (
            await session.execute(
                select(UserCampus.campus_id)
                .join(
                    Campus,
                    (Campus.id == UserCampus.campus_id)
                    & (Campus.institution_id == UserCampus.institution_id),
                )
                .where(
                    UserCampus.user_id == user_id,
                    UserCampus.institution_id == institution_id,
                    Campus.is_active.is_(True),
                )
            )
        ).scalars().all()
    except Exception as exc:
        # Partial SQLite test schemas have no RBAC tables; PostgreSQL never
        # hits this branch and stays fail-closed.
        if "no such table" not in str(exc).lower():
            raise
        return None

    if has_campus_scoped_role:
        # Intersect: only campuses that are both in UserCampus AND in role scopes
        return frozenset(set(rows) & role_campus_ids)
    return frozenset(rows)


def campus_filter_ids() -> frozenset[str] | None:
    """Campus ids to filter reads by; None means no campus filter at all."""
    ctx = get_tenant_context()
    if ctx is None or ctx.status == "platform":
        return None
    if ctx.campus_id:
        return frozenset({ctx.campus_id})
    if ctx.accessible_campus_ids is not None:
        return ctx.accessible_campus_ids
    return None


def active_campus_for_write() -> str | None:
    """Campus to stamp on writes: the selected branch, or the sole assignment."""
    ctx = get_tenant_context()
    if ctx is None or ctx.status == "platform":
        return None
    if ctx.campus_id:
        return ctx.campus_id
    if ctx.accessible_campus_ids is not None and len(ctx.accessible_campus_ids) == 1:
        return next(iter(ctx.accessible_campus_ids))
    return None


def _in(column, ids: frozenset[str]):
    return column.in_(ids) if ids else false()


# ── Relationship clauses for tables without campus_id ──────────────────────


def student_user_clause():
    """User (student) rows whose latest admission belongs to the campus scope."""
    ids = campus_filter_ids()
    if ids is None:
        return None
    from app.models.admission import Admission
    from app.models.user import User

    if not ids:
        return false()
    return (
        select(Admission.id)
        .where(
            Admission.student_id == User.id,
            Admission.deleted_at.is_(None),
            Admission.campus_id.in_(ids),
        )
        .exists()
    )


def staff_user_clause():
    """User (staff/faculty) rows assigned to the campus scope."""
    ids = campus_filter_ids()
    if ids is None:
        return None
    from app.models.user import User
    from app.models.user_campus import UserCampus

    if not ids:
        return false()
    return (
        select(UserCampus.user_id)
        .where(
            UserCampus.user_id == User.id,
            UserCampus.campus_id.in_(ids),
        )
        .exists()
    )


def people_clause():
    """Students admitted in, or staff assigned to, the campus scope."""
    ids = campus_filter_ids()
    if ids is None:
        return None
    if not ids:
        return false()
    return or_(student_user_clause(), staff_user_clause())


# ── Session-hook registration: direct and derived campus-scoped models ─────


def campus_scoped_models() -> tuple:
    """(model, kind) pairs: kind 'direct' reads cls.campus_id, 'derived' uses
    a relationship clause below."""
    from app.models.accounts import AccountOpening, Voucher
    from app.models.admission import Admission
    from app.models.attendance_session import AttendanceSession, AttendanceSummary
    from app.models.department import Room, Section
    from app.models.fee import FeeAgreement, FeeReceipt, FeeStructure
    from app.models.stores import StockLedger, StoreDocument
    from app.models.student_expenses import StudentExpenseLedger

    return (
        (Admission, "direct"),
        (FeeStructure, "direct"),
        (FeeReceipt, "fee_receipt"),
        (Room, "direct"),
        (AccountOpening, "direct"),
        (Voucher, "direct"),
        (StoreDocument, "direct"),
        (StockLedger, "direct"),
        (StudentExpenseLedger, "direct"),
        (Section, "section"),
        (AttendanceSession, "section_fk"),
        (AttendanceSummary, "student_fk"),
        (FeeAgreement, "student_fk"),
    )


def campus_criteria_expr(model, kind: str, bind):
    """SQL expression for one campus-scoped model (loader criteria).

    ``bind`` is an expanding bindparam holding the campus ids (or None for an
    empty allow-list, which fails closed with ``false()``). No lambda closures
    are used: bindparams and model columns are cacheable SQL expressions.
    """
    from app.models.admission import Admission

    if bind is None:
        return true()
    if kind == "direct":
        return model.campus_id.in_(bind)
    if kind == "fee_receipt":
        # Fee receipts are immutable financial rows, so legacy receipts with a
        # NULL campus_id are attributed through the student's admission campus
        # rather than backfilled.
        student_ids = select(Admission.student_id).where(
            Admission.campus_id.in_(bind),
            Admission.deleted_at.is_(None),
            Admission.student_id.is_not(None),
        )
        return or_(
            model.campus_id.in_(bind),
            and_(model.campus_id.is_(None), model.student_id.in_(student_ids)),
        )
    if kind == "section":
        # A section with no admissions yet (setup phase) is visible to every
        # campus in scope; once admissions exist, restrict to the campuses
        # that actually use it.
        has_admission_in_scope = (
            select(Admission.id)
            .where(
                Admission.section_id == model.id,
                Admission.deleted_at.is_(None),
                Admission.campus_id.in_(bind),
            )
            .exists()
        )
        has_any_admission = (
            select(Admission.id)
            .where(
                Admission.section_id == model.id,
                Admission.deleted_at.is_(None),
            )
            .exists()
        )
        return or_(has_admission_in_scope, ~has_any_admission)
    if kind == "section_fk":
        return model.section_id.in_(
            select(Admission.section_id).where(
                Admission.deleted_at.is_(None),
                Admission.section_id.is_not(None),
                Admission.campus_id.in_(bind),
            )
        )
    if kind == "student_fk":
        return model.student_id.in_(
            select(Admission.student_id).where(
                Admission.deleted_at.is_(None),
                Admission.student_id.is_not(None),
                Admission.campus_id.in_(bind),
            )
        )
    return false()


__all__ = [
    "ALL_CAMPUS_ROLES",
    "active_campus_for_write",
    "campus_criteria_expr",
    "campus_filter_ids",
    "campus_scoped_models",
    "people_clause",
    "resolve_accessible_campuses",
    "staff_user_clause",
    "student_user_clause",
]
