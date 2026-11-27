"""Errors for the RFID credential registry and access resolver."""

from __future__ import annotations


class RfidError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)

    def as_detail(self) -> dict[str, str]:
        return {"error_code": self.code, "message": self.message}


class InvalidUidError(RfidError):
    def __init__(self) -> None:
        super().__init__("INVALID_UID", "Card UID must be 4-32 hexadecimal characters")


class UnknownUidError(RfidError):
    def __init__(self) -> None:
        super().__init__("UNKNOWN_UID", "Physical card is not registered", 404)


class UidConflictError(RfidError):
    def __init__(self) -> None:
        super().__init__("UID_CONFLICT", "UID is already registered")


class CrossTenantError(RfidError):
    def __init__(self) -> None:
        super().__init__("CROSS_TENANT", "Resource not found", 404)


class BlacklistedUidError(RfidError):
    def __init__(self) -> None:
        super().__init__("BLACKLISTED_UID", "UID is blacklisted")


class InvalidStateError(RfidError):
    def __init__(self, state: str, expected: str) -> None:
        super().__init__("INVALID_CARD_STATE", f"Card is {state!r}; expected {expected!r}")


class ActiveCardExistsError(RfidError):
    def __init__(self, subject: str) -> None:
        super().__init__("ACTIVE_CARD_EXISTS", f"{subject} already has an active binding")


class LogicalCardMismatchError(RfidError):
    def __init__(self) -> None:
        super().__init__("CARD_MISMATCH", "Logical card does not belong to this person")


class PersonValidationError(RfidError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message, 404 if code == "PERSON_NOT_FOUND" else 400)


class AssignmentNotFoundError(RfidError):
    def __init__(self) -> None:
        super().__init__("ASSIGNMENT_NOT_FOUND", "Assignment not found", 404)


class ReaderAuthError(RfidError):
    def __init__(self, code: str = "READER_AUTH_FAILED", message: str = "Reader authentication failed") -> None:
        super().__init__(code, message, 401)


class ReaderZoneMismatchError(RfidError):
    def __init__(self) -> None:
        super().__init__("READER_ZONE_MISMATCH", "Reader is not assigned to the selected zone")


class SimulationReaderError(RfidError):
    def __init__(self) -> None:
        super().__init__(
            "SIMULATION_READER_UNAVAILABLE",
            "No enabled reader is assigned to this zone",
        )


class ZoneDisabledError(RfidError):
    def __init__(self) -> None:
        super().__init__("ZONE_DISABLED", "Zone is disabled")


class PolicyNotFoundError(RfidError):
    def __init__(self) -> None:
        super().__init__("POLICY_NOT_FOUND", "No effective access policy for this zone")
