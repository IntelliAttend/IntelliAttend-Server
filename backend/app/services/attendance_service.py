"""Backward-compat wrapper. Use app.services.attendance_engine instead."""

from app.services.attendance_engine import AttendanceEngine, attendance_engine

AttendanceService = AttendanceEngine
attendance_service = attendance_engine
