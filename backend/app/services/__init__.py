"""
Service module compatibility shim.

Services were refactored into subdirectories (auth/, academic/, security/, etc.)
but many files still use old import paths like `from app.services.xxx import YYY`.
This module patches sys.modules to redirect old paths to new locations.
"""

import importlib
import sys

_REDIRECTS = {
    # auth/
    "app.services.auth_service": "app.services.auth.auth_service",
    # "app.services.session_service" → NOT redirected — uses real app/services/session_service.py
    "app.services.active_sessions_service": "app.services.auth.active_sessions_service",
    "app.services.otp_service": "app.services.auth.otp_service",
    "app.services.token_validator": "app.services.auth.token_validator",
    # academic/
    "app.services.faculty_service": "app.services.academic.faculty_service",
    "app.services.student_service": "app.services.academic.student_service",
    "app.services.schedule_service": "app.services.academic.schedule_service",
    "app.services.academic_assignment_service": "app.services.academic.academic_assignment_service",
    "app.services.resolution_service": "app.services.academic.resolution_service",
    # attendance/
    "app.services.attendance_service": "app.services.attendance.attendance_service",
    # board/
    "app.services.board_auth_service": "app.services.board.board_auth_service",
    "app.services.smartboard_service": "app.services.board.smartboard_service",
    # admin/
    "app.services.admin_service": "app.services.admin.admin_service",
    "app.services.admin_management_service": "app.services.admin.admin_management_service",
    # infra/
    "app.services.device_service": "app.services.infra.device_service",
}


def _apply_redirects():
    for old_name, new_name in _REDIRECTS.items():
        if old_name not in sys.modules:
            try:
                new_mod = importlib.import_module(new_name)
                sys.modules[old_name] = new_mod
            except ImportError:
                pass  # Will fail naturally at import time


_apply_redirects()
