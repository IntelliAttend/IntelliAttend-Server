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
    # academic/
    "app.services.faculty_service": "app.services.academic.faculty_service",
    "app.services.schedule_service": "app.services.academic.schedule_service",
    # board/
    "app.services.smartboard_service": "app.services.board.smartboard_service",
    # admin/
    "app.services.admin_service": "app.services.admin.admin_service",
}
# NOTE: entries whose target modules were deleted (token_validator, student_service,
# academic_assignment_service, board_auth_service, admin_management_service,
# device_service) were removed in PR #109's cleanup — a redirect to a missing
# module can never resolve, and no code imports those old paths.


def _apply_redirects():
    for old_name, new_name in _REDIRECTS.items():
        if old_name not in sys.modules:
            try:
                new_mod = importlib.import_module(new_name)
                sys.modules[old_name] = new_mod
            except ImportError:
                pass  # Will fail naturally at import time


_apply_redirects()
