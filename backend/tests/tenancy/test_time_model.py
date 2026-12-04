"""Phase 1 — time: tenant-local clock, academic terms, calendar days.

The regressions these guard against are the ones found in the audit: `now`
hardcoded to Asia/Kolkata at call sites, a "holiday" table too narrow to
carry a working-day override, and `academic_year`/`semester` free-floating
with no term row to link to.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.core import time as time_mod
from app.core.config import settings
from app.core.tenancy.context import TenantContext, set_tenant_context
from app.models.academic_term import AcademicTerm
from app.models.attendance_session import AttendanceSession
from app.models.calendar_day import CalendarDay
from app.models.department import Section
from app.models.enrollment import Enrollment
from app.models.faculty_allocation import FacultyAllocation


class TestTenantClock:
    def test_falls_back_to_platform_timezone_without_context(self):
        set_tenant_context(None)
        assert time_mod.current_timezone() == settings.TIMEZONE

    def test_uses_tenant_timezone_from_context(self):
        ctx = TenantContext(tenant_id="mrcet", slug="mrcet", timezone="Asia/Tokyo")
        set_tenant_context(ctx)
        try:
            assert time_mod.current_timezone() == "Asia/Tokyo"
            assert time_mod.now().tzinfo is not None
            # Tokyo is a fixed UTC+9 (no DST); Kolkata is UTC+5:30 — the
            # tenant's zone must drive the offset, not the server's.
            assert time_mod.now().utcoffset().total_seconds() == 9 * 3600
        finally:
            set_tenant_context(None)

    def test_invalid_timezone_does_not_raise(self):
        ctx = TenantContext(tenant_id="x", slug="x", timezone="Not/AZone")
        set_tenant_context(ctx)
        try:
            assert time_mod.current_zone() == ZoneInfo(settings.TIMEZONE)
        finally:
            set_tenant_context(None)

    def test_minutes_since_midnight_and_day_of_week_agree_with_today(self):
        set_tenant_context(None)
        now = time_mod.now()
        assert time_mod.minutes_since_midnight() == now.hour * 60 + now.minute
        assert time_mod.day_of_week() == now.isoweekday()
        assert time_mod.today() == now.date()

    def test_to_utc_assumes_local_when_naive(self):
        set_tenant_context(None)
        local_noon = time_mod.now().replace(hour=12, minute=0, second=0, microsecond=0)
        as_utc = time_mod.to_utc(local_noon.replace(tzinfo=None))
        assert as_utc.tzinfo is not None
        # Round-trips back to the same local wall time.
        assert as_utc.astimezone(time_mod.current_zone()) == local_noon


class TestAcademicTermModel:
    def test_term_links_are_declared_on_all_four_tables(self):
        for model in (Section, Enrollment, AttendanceSession, FacultyAllocation):
            cols = {c.name for c in model.__table__.columns}
            assert "term_id" in cols, f"{model.__tablename__} missing term_id"
            fk = model.__table__.c.term_id.foreign_keys
            assert fk and next(iter(fk)).target_fullname == "academic_terms.id"

    def test_term_link_is_nullable_for_expand_contract(self):
        # 0049 will tighten this to NOT NULL once no writer leaves it NULL;
        # until then new rows must not fail on insert.
        assert Section.__table__.c.term_id.nullable is True
        assert AttendanceSession.__table__.c.term_id.nullable is True

    def test_current_term_is_derived_from_dates_not_a_flag(self):
        # A3: the is_current flag was set once and never refreshed. The time
        # kernel resolves the current term from starts_on/ends_on + source.
        columns = [c.name for c in AcademicTerm.__table__.columns]
        assert "is_current" not in columns
        names = [i.name for i in AcademicTerm.__table__.indexes]
        assert "uq_academic_terms_current" not in names
        assert "ix_academic_terms_inst_dates" in names

    def test_source_is_a_closed_set(self):
        # The metadata naming convention wraps names as
        # ck_<table>_<constraint_name>, so match on the suffix.
        checks = [
            c
            for c in AcademicTerm.__table__.constraints
            if (getattr(c, "name", "") or "").endswith("academic_terms_source")
        ]
        assert checks, "source must be constrained to observed/convention/confirmed"


class TestCalendarDayModel:
    def test_calendar_is_one_table_with_kinds(self):
        cols = {c.name for c in CalendarDay.__table__.columns}
        assert {"date", "kind", "follows_day", "scope_type", "scope_id"} <= cols
        # The old narrow name must be gone — one name per concept (D9).
        assert CalendarDay.__tablename__ == "calendar_days"

    def test_scope_allows_inherit_with_override(self):
        allowed = {"institution", "campus", "department", "program", "section"}
        check = next(
            c
            for c in CalendarDay.__table__.constraints
            if (getattr(c, "name", "") or "").endswith("calendar_days_scope_type")
        )
        assert all(scope in str(check.sqltext) for scope in allowed)

    def test_follows_day_is_monday_to_sunday(self):
        check = next(
            c
            for c in CalendarDay.__table__.constraints
            if (getattr(c, "name", "") or "").endswith("calendar_days_follows_day")
        )
        assert "BETWEEN 1 AND 7" in str(check.sqltext).upper()

    def test_unique_scope_index_exists(self):
        assert "uq_calendar_days_scope" in {i.name for i in CalendarDay.__table__.indexes}


class TestDateRange:
    def test_date_range_is_inclusive(self):
        days = time_mod.date_range(date(2026, 12, 24), date(2026, 12, 26))
        assert days == [date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 26)]
