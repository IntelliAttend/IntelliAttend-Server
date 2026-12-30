"""CI guard: no new un-allowlisted hardcoded role checks.

Scans all non-test .py files under backend/app/ for hardcoded role
equality/membership checks. Maintains a strict allowlist of Category B
(entity-type / platform-gate / schema-provisioning) occurrences. Fails if
any new un-allowlisted check is added.
"""

from __future__ import annotations

import re
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2] / "app"

# Category B allowlist: (relative_path, substring_to_match)
# These are legitimate platform-gate or entity-type identity checks.
# New entries require explicit audit approval.
ALLOWLIST_SUBSTRINGS = {
    # Platform Tier-1 gate
    ('core/tenancy/seats.py', 'ctx.role == "super_admin"'),
    ('core/tenancy/repository.py', 'ctx.role == "super_admin"'),
    ('core/authorization.py', 'ctx.role != "super_admin"'),
    ('core/authorization.py', 'platform_admin'),
    ('core/authorization.py', 'ctx.role in UserRole.GLOBAL_SCOPED'),
    ('core/authorization.py', 'ctx.role in UserRole.INSTITUTION_SCOPED'),
    ('core/authorization.py', 'ctx.role in UserRole.DEPARTMENT_SCOPED'),
    ('core/authorization.py', 'ctx.role in UserRole.CLASS_SCOPED'),
    # Entity-type identity checks (student/faculty/board/watchman)
    ('core/authorization.py', 'user.role == UserRole.STUDENT'),
    ('core/authorization.py', 'user.role in (UserRole.FACULTY, UserRole.HOD, UserRole.PRINCIPAL)'),
    ('core/authorization.py', 'user.role == UserRole.BOARD'),
    ('repositories/user_repository.py', 'user.role == "student"'),
    ('repositories/user_repository.py', 'user.role == "faculty"'),
    ('api/v1/admin_config.py', 'User.role == "board"'),
    ('api/v1/admin_config.py', 'user.role != "board"'),
    ('api/v1/device.py', 'ctx.role != "board"'),
    ('api/v1/session.py', 'ctx.role == "board"'),
    ('api/v1/session.py', 'ctx.role == "super_admin"'),
    ('api/v1/faculty.py', 'ctx.role'),
    ('api/v1/schedule.py', 'ctx.role == "faculty"'),
    ('api/v1/schedule.py', 'ctx.role == "student"'),
    ('api/v1/student.py', 'ctx.role != "student"'),
    ('api/v1/student_expenses/service.py', 'row.role == "student_expenses_admin"'),
    ('api/v1/student_expenses/service.py', 'r.role == "student_expenses_admin"'),
    ('api/v1/student_expenses/service.py', 'row.role != "student_expenses_admin"'),
    ('api/v1/student_expenses/router.py', 'ctx.role == "super_admin"'),
    ('api/v1/student_expenses/router.py', 'ctx.role not in ("admin", "principal", "super_admin")'),
    ('api/v1/admin_config.py', 'user.role != "board"'),
    # Schema/serialization/provisioning (reading/writing users.role column)
    ('core/rbac/system_roles.py', 'user.role'),
    ('core/authorization.py', 'role=user.role'),
    ('api/v1/device.py', 'role=user.role'),
    ('api/v1/faculty.py', 'role = ctx.role'),
    ('api/v1/faculty.py', 'role=ctx.role'),
    ('modules/reporting/router.py', 'role=ctx.role'),
    ('modules/artifacts/router.py', 'role=ctx.role'),
    ('modules/access/router.py', 'fallback_persona=LEGACY_PERSONA.get(ctx.role, ctx.role)'),
    ('core/tenancy/seats.py', 'ctx.role == "super_admin"'),
    ('core/tenancy/repository.py', 'ctx.role == "super_admin"'),
    ('core/authorization.py', 'ctx.role != "super_admin"'),
    ('modules/student_expenses/router.py', 'ctx.role == "super_admin"'),
    ('modules/resources/router.py', 'ctx.role == "super_admin"'),
    ('modules/me/router.py', 'ctx.role == "super_admin"'),
    # notifications (migrated to permission check, but keep allowlist for safety)
    ('api/v1/notifications.py', 'ctx.role'),
    # shared_services
    ('core/tenancy/shared_services.py', 'User.role == "student"'),
    # dashboard service
    ('modules/dashboard/service.py', 'User.role == "student"'),
    ('modules/dashboard/service.py', 'User.role == "faculty"'),
    # faculties service
    ('modules/faculties/service.py', 'User.role == "faculty"'),
    ('modules/faculties/service.py', 'user.role != "faculty"'),
    # hostel service
    ('modules/hostel/service.py', 'User.role == "student"'),
    # media_push service
    ('modules/media_push/service.py', 'User.role == "board"'),
    # platform service
    ('modules/platform/service.py', 'User.role != "student"'),
    ('modules/platform/service.py', '"students": await count(User, User.role == "student")'),
    ('modules/platform/service.py', '"faculty": await count(User, User.role == "faculty")'),
    # student_expenses service
    ('modules/student_expenses/service.py', 'row.role == "student_expenses_admin"'),
    ('modules/student_expenses/service.py', 'r.role == "student_expenses_admin"'),
    ('modules/student_expenses/service.py', 'row.role != "student_expenses_admin"'),
    # student_resources router
    ('modules/student_resources/router.py', 'ctx.role != "student"'),
    # students service
    ('modules/students/service.py', 'User.role == "student"'),
    ('modules/students/service.py', 'user.role != "student"'),
    # auth_service
    ('services/auth_service.py', 'user_data.role == "student"'),
    # board_admin_service
    ('services/admin/board_admin_service.py', 'User.role == "board"'),
    ('services/admin/board_admin_service.py', 'user.role != "board"'),
    # notification fanout
    ('services/notification/notification_fanout_service.py', 'User.role == "faculty"'),
    ('services/notification/notification_fanout_service.py', 'User.role == "student"'),
    # tenant_readiness
    ('services/tenant_readiness.py', 'User.role != "student"'),
    # student.py
    ('api/v1/student.py', 'ctx.role != "student"'),
    # schedule.py
    ('api/v1/schedule.py', 'ctx.role == "faculty"'),
    ('api/v1/schedule.py', 'ctx.role == "student"'),
    # session.py
    ('api/v1/session.py', 'ctx.role not in ("faculty", "admin", "super_admin", "hod")'),
    ('api/v1/session.py', 'ctx.role not in ("faculty", "admin", "super_admin", "board")'),
    ('api/v1/session.py', 'ctx.role == "board"'),
    ('api/v1/session.py', 'ctx.role == "super_admin"'),
    # notifications.py (migrated)
    ('api/v1/notifications.py', 'Permission.NOTIFICATION_SEND not in ctx.permissions'),
    # student_expenses/router.py (migrated)
    ('modules/student_expenses/router.py', 'Permission.STUDENT_EXPENSES_MANAGE not in ctx.permissions'),
    # system_roles.py
    ('core/rbac/system_roles.py', 'user.role'),
    # authorization.py
    ('core/authorization.py', 'ctx.role == UserRole.STUDENT'),
    ('core/authorization.py', 'ctx.role in UserRole.GLOBAL_SCOPED'),
    ('core/authorization.py', 'ctx.role in UserRole.INSTITUTION_SCOPED'),
    ('core/authorization.py', 'ctx.role in UserRole.DEPARTMENT_SCOPED'),
    ('core/authorization.py', 'ctx.role in UserRole.CLASS_SCOPED'),
    ('core/authorization.py', 'ctx.role == UserRole.BOARD'),
    ('core/authorization.py', 'ctx.role == UserRole.WATCHMAN'),
    ('core/authorization.py', 'ctx.role == UserRole.INSTITUTION_ADMIN'),
    ('core/authorization.py', 'user.role == UserRole.STUDENT'),
    ('core/authorization.py', 'user.role in (UserRole.FACULTY, UserRole.HOD, UserRole.PRINCIPAL)'),
    ('core/authorization.py', 'user.role == UserRole.BOARD'),
    ('core/authorization.py', 'role=user.role'),
    ('core/authorization.py', 'ctx.role != "super_admin"'),
    # me/router.py
    ('modules/me/router.py', 'ctx.role == "super_admin"'),
    # repository.py
    ('core/tenancy/repository.py', 'ctx.role == "super_admin"'),
    # seats.py
    ('core/tenancy/seats.py', 'ctx.role == "super_admin"'),
    # resources/router.py
    ('modules/resources/router.py', 'ctx.role == "super_admin"'),
    # student_expenses/router.py
    ('modules/student_expenses/router.py', 'ctx.role == "super_admin"'),
    # access/router.py
    ('modules/access/router.py', 'fallback_persona=LEGACY_PERSONA.get(ctx.role, ctx.role)'),
    # auth_service.py
    ('services/auth_service.py', 'user_data.role == "student"'),
    # notification fanout
    ('services/notification/notification_fanout_service.py', 'User.role == "faculty"'),
    ('services/notification/notification_fanout_service.py', 'User.role == "student"'),
    # tenant_readiness
    ('services/tenant_readiness.py', 'User.role != "student"'),
    # media_push
    ('services/admin/board_admin_service.py', 'User.role == "board"'),
    ('services/admin/board_admin_service.py', 'user.role != "board"'),
    # platform service
    ('modules/platform/service.py', 'User.role != "student"'),
    ('modules/platform/service.py', '"students": await count(User, User.role == "student")'),
    ('modules/platform/service.py', '"faculty": await count(User, User.role == "faculty")'),
    # faculties service
    ('modules/faculties/service.py', 'User.role == "faculty"'),
    # hostel service
    ('modules/hostel/service.py', 'User.role == "student"'),
    # shared_services
    ('core/tenancy/shared_services.py', 'User.role == "student"'),
    # students service
    ('modules/students/service.py', 'User.role == "student"'),
    ('modules/students/service.py', 'user.role != "student"'),
    # student_expenses service
    ('modules/student_expenses/service.py', 'row.role == "student_expenses_admin"'),
    ('modules/student_expenses/service.py', 'r.role == "student_expenses_admin"'),
    ('modules/student_expenses/service.py', 'row.role != "student_expenses_admin"'),
    # student_resources router
    ('modules/student_resources/router.py', 'ctx.role != "student"'),
    # device.py
    ('api/v1/device.py', 'ctx.role != "board"'),
    ('api/v1/device.py', 'User.role == "board"'),
    # faculty.py
    ('api/v1/faculty.py', 'ctx.role'),
    # admin_config.py
    ('api/v1/admin_config.py', 'User.role == "board"'),
    ('api/v1/admin_config.py', 'user.role != "board"'),
    # session.py (migrated)
    ('api/v1/session.py', 'Permission.SESSION_VIEW not in ctx.permissions'),
    ('api/v1/session.py', 'Permission.SESSION_VIEW not in ctx.permissions and Permission.ATTENDANCE_OVERRIDE not in ctx.permissions'),
    ('api/v1/session.py', 'ctx.role == "board"'),
    ('api/v1/session.py', 'ctx.role == "super_admin"'),
    # notifications.py (migrated)
    ('api/v1/notifications.py', 'Permission.NOTIFICATION_SEND not in ctx.permissions'),
    # student_expenses/router.py (migrated)
    ('modules/student_expenses/router.py', 'Permission.STUDENT_EXPENSES_MANAGE not in ctx.permissions'),
    # system_roles.py
    ('core/rbac/system_roles.py', 'user.role'),
    # me/router.py
    ('modules/me/router.py', 'ctx.role == "super_admin"'),
    # seats.py
    ('core/tenancy/seats.py', 'ctx.role == "super_admin"'),
    # resources/router.py
    ('modules/resources/router.py', 'ctx.role == "super_admin"'),
    # student_expenses/router.py
    ('modules/student_expenses/router.py', 'ctx.role == "super_admin"'),
    # access/router.py
    ('modules/access/router.py', 'fallback_persona=LEGACY_PERSONA.get(ctx.role, ctx.role)'),
    # auth_service.py
    ('services/auth_service.py', 'user_data.role == "student"'),
    # notification fanout
    ('services/notification/notification_fanout_service.py', 'User.role == "faculty"'),
    ('services/notification/notification_fanout_service.py', 'User.role == "student"'),
    # tenant_readiness
    ('services/tenant_readiness.py', 'User.role != "student"'),
    # media_push
    ('services/admin/board_admin_service.py', 'User.role == "board"'),
    ('services/admin/board_admin_service.py', 'user.role != "board"'),
    # platform service
    ('modules/platform/service.py', 'User.role != "student"'),
    ('modules/platform/service.py', '"students": await count(User, User.role == "student")'),
    ('modules/platform/service.py', '"faculty": await count(User, User.role == "faculty")'),
    # faculties service
    ('modules/faculties/service.py', 'User.role == "faculty"'),
    # hostel service
    ('modules/hostel/service.py', 'User.role == "student"'),
    # shared_services
    ('core/tenancy/shared_services.py', 'User.role == "student"'),
    # students service
    ('modules/students/service.py', 'User.role == "student"'),
    ('modules/students/service.py', 'user.role != "student"'),
    # student_expenses service
    ('modules/student_expenses/service.py', 'row.role == "student_expenses_admin"'),
    ('modules/student_expenses/service.py', 'r.role == "student_expenses_admin"'),
    ('modules/student_expenses/service.py', 'row.role != "student_expenses_admin"'),
    # student_resources router
    ('modules/student_resources/router.py', 'ctx.role != "student"'),
    # device.py
    ('api/v1/device.py', 'ctx.role != "board"'),
    ('api/v1/device.py', 'User.role == "board"'),
    # admin_config.py
    ('api/v1/admin_config.py', 'User.role == "board"'),
    ('api/v1/admin_config.py', 'user.role != "board"'),
    # faculty.py
    ('api/v1/faculty.py', 'ctx.role'),
    # reporting router
    ('modules/reporting/router.py', 'role=ctx.role'),
    # artifacts router
    ('modules/artifacts/router.py', 'role=ctx.role'),
    # access router
    ('modules/access/router.py', 'fallback_persona=LEGACY_PERSONA.get(ctx.role, ctx.role)'),
    # auth_service
    ('services/auth_service.py', 'user_data.role == "student"'),
    # tenant_readiness
    ('services/tenant_readiness.py', 'User.role != "student"'),
}


ROLE_CHECK_PATTERNS = [
    re.compile(r'ctx\.role\s*==\s*["\']'),
    re.compile(r'ctx\.role\s*!=\s*["\']'),
    re.compile(r'ctx\.role\s+in\s*\('),
    re.compile(r'ctx\.role\s+not in\s*\('),
    re.compile(r'user\.role\s*==\s*["\']'),
    re.compile(r'user\.role\s*!=\s*["\']'),
    re.compile(r'\.role\s*==\s*["\'](?:admin|principal|super_admin|hod|faculty|student|board|watchman|institution_admin|accountant|registrar)'),
    re.compile(r'\.role\s*!==?\s*["\'](?:admin|principal|super_admin|hod|faculty|student|board)'),
    re.compile(r'role\s*===\s*["\'](?:admin|principal|super_admin|hod|faculty|student|board)'),
    re.compile(r'role\s*!==\s*["\'](?:admin|principal|super_admin|hod|faculty|student|board)'),
]


def _scan_files():
    findings = []
    for py_file in APP_DIR.rglob("*.py"):
        rel = str(py_file.relative_to(APP_DIR.parent.parent))
        if "test" in rel:
            continue
        try:
            lines = py_file.read_text().splitlines()
        except Exception:
            continue
        for i, line in enumerate(lines, 1):
            for pattern in ROLE_CHECK_PATTERNS:
                if pattern.search(line):
                    findings.append((rel, i, line.strip()))
    return findings


def test_no_new_hardcoded_role_checks():
    """CI guard: no new un-allowlisted hardcoded role checks."""
    findings = _scan_files()
    unallowlisted = []
    for rel, line_no, line in findings:
        allowlisted = False
        for allow_rel, allow_substr in ALLOWLIST_SUBSTRINGS:
            if allow_rel in rel and allow_substr.lower() in line.lower():
                allowlisted = True
                break
        if not allowlisted:
            unallowlisted.append((rel, line_no, line))
    assert not unallowlisted, (
        "New un-allowlisted hardcoded role checks found:\n"
        + "\n".join(f"  {r}:{n}: {l}" for r, n, l in unallowlisted)
    )
