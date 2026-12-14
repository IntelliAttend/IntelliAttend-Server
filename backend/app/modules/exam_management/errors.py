"""Stable error types for the examination paper management module.

Each error carries an HTTP status and an error code so the router can map it
to a response without re-deriving the meaning of the failure.
"""

from __future__ import annotations


class ExamManagementError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ExamNotFoundError(ExamManagementError):
    def __init__(self, code: str = "NOT_FOUND", message: str = "Not found"):
        super().__init__(code, message, 404)


class ExamForbiddenError(ExamManagementError):
    def __init__(self, code: str = "FORBIDDEN", message: str = "Access denied"):
        super().__init__(code, message, 403)


class ExamConflictError(ExamManagementError):
    def __init__(self, code: str = "CONFLICT", message: str = "Conflict"):
        super().__init__(code, message, 409)


class ExamValidationError(ExamManagementError):
    def __init__(self, code: str = "INVALID", message: str = "Invalid request"):
        super().__init__(code, message, 400)


class ExamUnprocessableError(ExamManagementError):
    """A well-formed request whose content cannot be stored as sent."""

    def __init__(self, code: str = "UNPROCESSABLE", message: str = "Unprocessable content"):
        super().__init__(code, message, 422)
