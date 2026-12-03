"""Compatibility shim — AdmissionService now lives in app.services.admission_service.

Imported by existing tests and external callers at the old path. The single
implementation is in ``app.services.admission_service``; do not define service
logic in this file.
"""

from app.services.admission_service import (  # noqa: F401
    AdmissionError,
    AdmissionNotFoundError,
    AdmissionService,
    AdmissionStateError,
)

__all__ = [
    "AdmissionError",
    "AdmissionNotFoundError",
    "AdmissionService",
    "AdmissionStateError",
]
