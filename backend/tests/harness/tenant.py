"""The tenant factory.

A tenant is not one row. It is a graph:

    Institution
      └── Department
            └── Program
                  └── Section ──── Enrollment ──── StudentProfile ──── User
                                                                  └── Role

plus an AcademicTerm, a Room, and the users who act in it. Every module
in the product reads across that graph, so a test that only creates half
of it exercises a path production never takes.

Ids are derived from the tenant's slug, so:

- two tenants in one test never collide;
- a failure names the same row every time it happens;
- a test that needs "the other tenant" can ask for it by name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from typing import Any

#: The roles a tenant can have people in. Each maps to a persona the
#: product uses for permission resolution.
DEFAULT_ROLES = ("principal", "admin", "faculty", "student", "board")


@dataclass
class Tenant:
    """One institution, fully wired."""

    slug: str
    institution: Any
    department: Any
    program: Any
    section: Any
    term: Any
    room: Any
    users: dict[str, Any] = field(default_factory=dict)
    students: list[Any] = field(default_factory=list)
    student_profiles: list[Any] = field(default_factory=list)
    enrollments: list[Any] = field(default_factory=list)
    faculty_profile: Any = None
    board_profile: Any = None
    slot: Any = None

    @property
    def institution_id(self) -> str:
        return self.institution.id

    @property
    def department_id(self) -> str:
        return self.department.id

    @property
    def program_id(self) -> str:
        return self.program.id

    @property
    def section_id(self) -> str:
        return self.section.id

    @property
    def term_id(self) -> str:
        return self.term.id

    @property
    def room_id(self) -> str:
        return self.room.id

    @property
    def academic_year(self) -> str:
        return self.section.academic_year

    @property
    def semester(self) -> str:
        return self.section.semester

    def user_id(self, role: str) -> str:
        """The id of the user holding `role`."""
        return self.users[role].id

    def user(self, role: str) -> Any:
        """The user holding `role` in this tenant."""
        return self.users[role]

    def student_at(self, index: int) -> Any:
        return self.students[index]


class TenantBuilder:
    """Builds a tenant into a session.

    Use it directly when you need a specific shape::

        builder = TenantBuilder(slug="school-a")
        tenant = await builder.build(session)
    """

    def __init__(
        self,
        *,
        slug: str = "school",
        name: str | None = None,
        timezone: str = "Asia/Kolkata",
        domain: str | None = None,
        # The schema requires exactly YYYY-YY (7 characters): the
        # PostgreSQL rule is academic_year ~ '^[0-9]{4}-[0-9]{2}$'.
        academic_year: str = "2026-27",
        semester: str = "1",
        roles: tuple[str, ...] = DEFAULT_ROLES,
        students: int = 3,
        #: The tenant's lifecycle state. `active` is what most tests want;
        #: `provisioning` is what a lifecycle test wants, because a tenant
        #: that has never been onboarded is not live.
        status: str = "active",
        #: The plan to activate. `smart_campus` includes SmartBoard, so the
        #: readiness gate's smoke test has to find a board.
        plan: str = "smart_campus",
        #: The archetype preset. Empty means "not chosen yet", which is
        #: what a lifecycle test wants when it is testing the gate.
        archetype: str = "k12_school",
    ) -> None:
        self.slug = slug
        self.name = name or f"{slug.title()} School"
        self.timezone = timezone
        self.domain = domain or f"{slug}.edu"
        self.academic_year = academic_year
        self.semester = semester
        self.roles = roles
        self.student_count = students
        self.status = status
        self.plan = plan
        self.archetype = archetype

    # ── ids ──────────────────────────────────────────────────────────────
    # Derived, not random. A failing test can then be reproduced by
    # naming the slug.
    @property
    def institution_id(self) -> str:
        return f"inst-{self.slug}"

    @property
    def department_id(self) -> str:
        return f"dept-{self.slug}"

    @property
    def program_id(self) -> str:
        return f"prog-{self.slug}"

    @property
    def section_id(self) -> str:
        return f"sec-{self.slug}"

    @property
    def term_id(self) -> str:
        return f"term-{self.slug}-{self.academic_year}"

    @property
    def room_id(self) -> str:
        return f"room-{self.slug}"

    def user_id(self, role: str, index: int = 0) -> str:
        suffix = "" if index == 0 else f"-{index}"
        return f"usr-{self.slug}-{role}{suffix}"

    def student_id(self, index: int) -> str:
        return f"stu-{self.slug}-{index:03d}"

    # ── build ────────────────────────────────────────────────────────────
    async def build(self, session) -> Tenant:
        """Create the whole graph and return it."""
        from app.models.academic_term import AcademicTerm
        from app.models.department import Department, Program, Room, Section
        from app.models.enrollment import Enrollment, TimetableSlot
        from app.models.faculty_profile import FacultyProfile
        from app.models.board_profile import BoardProfile
        from app.models.institution import Institution
        from app.models.institution_domain import InstitutionDomain
        from app.models.institution_module import InstitutionModule
        from app.models.institution_setting import InstitutionSetting
        from app.models.student_profile import StudentProfile
        from app.models.user import User

        institution = Institution(
            id=self.institution_id,
            name=self.name,
            slug=self.slug,
            domain=self.domain,
            timezone=self.timezone,
            status=self.status,
        )
        session.add(institution)

        # The tenant's primary domain. The platform addresses a tenant by
        # hostname, and the readiness gate insists that one exists - a
        # tenant nobody can reach is not a tenant.
        session.add(
            InstitutionDomain(
                id=f"dom-{self.slug}",
                institution_id=self.institution_id,
                domain=f"{self.slug}.intelliattend.app",
                is_primary=True,
                tls_status="issued",
                verified_at=datetime.now(UTC),
                created_at=datetime.now(UTC),
            )
        )

        # The plan the tenant bought. A tenant with no modules is a tenant
        # with no product, so the harness activates a coherent plan: every
        # module's `requires` chain is satisfied, which is what the
        # readiness gate checks.
        from app.core.tenancy.entitlements import activate_plan, parse_plan

        plan_enum = parse_plan(self.plan)
        activation = activate_plan(plan_enum)
        now = datetime.now(UTC)
        for code in activation.granted:
            session.add(
                InstitutionModule(
                    institution_id=self.institution_id,
                    module_code=code.value,
                    enabled=True,
                    plan_code=plan_enum.value,
                    activated_at=now,
                )
            )

        # The archetype preset, as the typed setting it is.
        if self.archetype:
            session.add(
                InstitutionSetting(
                    institution_id=self.institution_id,
                    scope_type="institution",
                    scope_id=None,
                    key="tenant_archetype",
                    value=self.archetype,
                    updated_by="harness",
                    updated_at=now,
                )
            )

        department = Department(
            id=self.department_id,
            institution_id=self.institution_id,
            name="Science",
        )
        session.add(department)

        program = Program(
            id=self.program_id,
            department_id=self.department_id,
            institution_id=self.institution_id,
            name="BSc Computer Science",
        )
        session.add(program)

        term = AcademicTerm(status="active", 
            id=self.term_id,
            institution_id=self.institution_id,
            code=f"{self.academic_year}-{self.semester}",
            name=f"{self.academic_year} Semester {self.semester}",
            academic_year=self.academic_year,
            semester=self.semester,
        )
        session.add(term)

        section = Section(
            id=self.section_id,
            institution_id=self.institution_id,
            program_id=self.program_id,
            name="CS-A",
            academic_year=self.academic_year,
            semester=self.semester,
            term_id=self.term_id,
        )
        session.add(section)

        room = Room(
            id=self.room_id,
            institution_id=self.institution_id,
            department_id=self.department_id,
            room_number="101",
            building="Main",
            campus_id=self.slug,
        )
        session.add(room)

        tenant = Tenant(
            slug=self.slug,
            institution=institution,
            department=department,
            program=program,
            section=section,
            term=term,
            room=room,
        )

        # Staff, first: a faculty member needs to exist before a session
        # can name one.
        for role in self.roles:
            if role == "student":
                continue
            user = User(
                id=self.user_id(role),
                institution_id=self.institution_id,
                department_id=self.department_id,
                email=f"{role}@{self.domain}",
                role=role,
                name=f"{role.title()} of {self.name}",
                auth_status="active",
                is_active=True,
            )
            session.add(user)
            tenant.users[role] = user

        # The profiles the readiness gate's smoke test resolves: a faculty
        # member and a board. Without them the tenant is not ready, which
        # is exactly what the gate is for — so a test that wants a ready
        # tenant gets one, and a test that wants an unready tenant says so.
        if "faculty" in tenant.users:
            faculty_profile = FacultyProfile(
                user_id=tenant.users["faculty"].id,
                institution_id=self.institution_id,
                department_id=self.department_id,
                designation="Teacher",
            )
            session.add(faculty_profile)
            tenant.faculty_profile = faculty_profile
        if "board" in tenant.users:
            board_profile = BoardProfile(
                user_id=tenant.users["board"].id,
                institution_id=self.institution_id,
                room_id=self.room_id,
                device_name="Classroom Board",
                status="active",
            )
            session.add(board_profile)
            tenant.board_profile = board_profile

        # One timetable slot. A school with no timetable cannot take
        # attendance, so the tenant graph includes one: the readiness gate
        # asks for it, and the session factory builds on it.
        if "faculty" in tenant.users:
            slot = TimetableSlot(
                institution_id=self.institution_id,
                course_code="CS101",
                faculty_id=tenant.users["faculty"].id,
                section_id=self.section_id,
                room_id=self.room_id,
                slot_type="regular",
                day_of_week=1,
                start_time=time(9, 0),
                end_time=time(9, 50),
            )
            session.add(slot)
            tenant.slot = slot

        # Students: a user row (for the login) and a profile (for the
        # person), plus an enrollment (for the seat).
        for index in range(self.student_count):
            user = User(
                id=self.student_id(index),
                institution_id=self.institution_id,
                email=f"student{index}@{self.domain}",
                role="student",
                name=f"Student {index}",
                auth_status="active",
                is_active=True,
            )
            session.add(user)

            profile = StudentProfile(
                user_id=user.id,
                institution_id=self.institution_id,
                section_id=self.section_id,
                program_id=self.program_id,
                department_id=self.department_id,
                # `roll_number` is unique across the table, not per
                # institution, so it carries the tenant's own prefix -
                # which is what a school would do anyway.
                roll_number=f"{self.slug[:3].upper()}{index:04d}",
                # `year` is the year of study (1..12), not the academic
                # year: ck_student_profiles_year.
                year=1,
                enrollment_year=self.academic_year,
            )
            session.add(profile)

            enrollment = Enrollment(
                # `id` is an autoincrementing integer, so it is left to the
                # database. Setting it here would make two tenants in one
                # session collide on the primary key.
                institution_id=self.institution_id,
                student_id=user.id,
                course_code="CS101",
                section_id=self.section_id,
                academic_year=self.academic_year,
                semester=self.semester,
                term_id=self.term_id,
                status="enrolled",
            )
            session.add(enrollment)

            tenant.users.setdefault("student", user)
            tenant.students.append(user)
            tenant.student_profiles.append(profile)
            tenant.enrollments.append(enrollment)

        await session.commit()
        return tenant


async def build_tenant(
    session,
    *,
    slug: str = "school",
    students: int = 3,
    roles: tuple[str, ...] = DEFAULT_ROLES,
    **kwargs: Any,
) -> Tenant:
    """One tenant, ready to use."""
    builder = TenantBuilder(slug=slug, students=students, roles=roles, **kwargs)
    return await builder.build(session)


async def build_two_tenants(session, *, students: int = 2) -> tuple[Tenant, Tenant]:
    """Two tenants, for asserting that one cannot see the other.

    This is the shape every cross-tenant test needs, and building it by
    hand is where those tests usually go wrong.
    """
    first = await build_tenant(session, slug="alpha", students=students)
    second = await build_tenant(session, slug="beta", students=students)
    return first, second
