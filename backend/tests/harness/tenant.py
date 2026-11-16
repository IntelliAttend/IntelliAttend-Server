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
from datetime import date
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
    ) -> None:
        self.slug = slug
        self.name = name or f"{slug.title()} School"
        self.timezone = timezone
        self.domain = domain or f"{slug}.edu"
        self.academic_year = academic_year
        self.semester = semester
        self.roles = roles
        self.student_count = students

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
        from app.models.enrollment import Enrollment
        from app.models.institution import Institution
        from app.models.student_profile import StudentProfile
        from app.models.user import User

        institution = Institution(
            id=self.institution_id,
            name=self.name,
            slug=self.slug,
            domain=self.domain,
            timezone=self.timezone,
            status="active",
        )
        session.add(institution)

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

        term = AcademicTerm(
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
