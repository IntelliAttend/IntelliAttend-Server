"""
Service module compatibility shim.

Services were refactored into subdirectories (auth/, academic/, security/, etc.)
but many files still use old import paths like `from app.services.xxx import YYY`.
This module patches sys.modules to redirect old paths to new locations.
"""
import sys
import importlib

_REDIRECTS = {
    # auth/
    "app.services.auth_service": "app.services.auth.auth_service",
    "app.services.token_blacklist_service": "app.services.auth.token_blacklist_service",
    "app.services.session_service": "app.services.auth.session_service",
    "app.services.active_sessions_service": "app.services.auth.active_sessions_service",
    "app.services.otp_service": "app.services.auth.otp_service",
    "app.services.registration_service": "app.services.auth.registration_service",
    "app.services.token_validator": "app.services.auth.token_validator",
    # academic/
    "app.services.faculty_service": "app.services.academic.faculty_service",
    "app.services.student_service": "app.services.academic.student_service",
    "app.services.schedule_service": "app.services.academic.schedule_service",
    "app.services.academic_assignment_service": "app.services.academic.academic_assignment_service",
    "app.services.resolution_service": "app.services.academic.resolution_service",
    "app.services.student_registration_service": "app.services.academic.student_registration_service",
    # attendance/
    "app.services.attendance_service": "app.services.attendance.attendance_service",
    "app.services.commit_queue_service": "app.services.attendance.commit_queue_service",
    "app.services.batch_writer": "app.services.attendance.batch_writer",
    "app.services.reactive_attendance_service": "app.services.attendance.reactive_attendance_service",
    # security/
    "app.services.keystore_service": "app.services.security.keystore_service",
    "app.services.key_manager_service": "app.services.security.key_manager_service",
    "app.services.trust_engine": "app.services.security.trust_engine",
    "app.services.security_audit_service": "app.services.security.security_audit_service",
    "app.services.security_alert_service": "app.services.security.security_alert_service",
    "app.services.anomaly_detection_service": "app.services.security.anomaly_detection_service",
    "app.services.suspicious_user_action_service": "app.services.security.suspicious_user_action_service",
    "app.services.poison_pill_service": "app.services.security.poison_pill_service",
    "app.services.location_validation_service": "app.services.security.location_validation_service",
    "app.services.play_integrity_service": "app.services.security.play_integrity_service",
    # board/
    "app.services.board_auth_service": "app.services.board.board_auth_service",
    "app.services.smartboard_service": "app.services.board.smartboard_service",
    # admin/
    "app.services.admin_service": "app.services.admin.admin_service",
    "app.services.admin_management_service": "app.services.admin.admin_management_service",
    # infra/
    "app.services.infrastructure_service": "app.services.infra.infrastructure_service",
    "app.services.device_service": "app.services.infra.device_service",
    "app.services.config_service": "app.services.infra.config_service",
    "app.services.warehouse_service": "app.services.infra.warehouse_service",
    "app.services.campus_service": "app.services.infra.campus_service",
    "app.services.building_service": "app.services.infra.building_service",
    "app.services.floor_service": "app.services.infra.floor_service",
    "app.services.tenant_service": "app.services.infra.tenant_service",
    # monitoring/
    "app.services.audit_service": "app.services.monitoring.audit_service",
    "app.services.analytics_service": "app.services.monitoring.analytics_service",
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
