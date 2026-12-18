"""Domain errors for the identity-card engine."""

from __future__ import annotations


class IdCardError(Exception):
    """A rejected card operation with a stable machine-readable code."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)

    def as_detail(self) -> dict[str, str]:
        return {"error_code": self.code, "message": self.message}


class TemplateNotFoundError(IdCardError):
    def __init__(self) -> None:
        super().__init__("TEMPLATE_NOT_FOUND", "Card template not found", 404)


class TemplateDisabledError(IdCardError):
    def __init__(self) -> None:
        super().__init__("TEMPLATE_DISABLED", "Card template is disabled")


class AudienceNotAllowedError(IdCardError):
    def __init__(self, audience: str, role: str) -> None:
        super().__init__(
            "AUDIENCE_NOT_ALLOWED",
            f"Template audience {audience!r} is not available for role {role!r}",
        )


class OrderNotFoundError(IdCardError):
    def __init__(self) -> None:
        super().__init__("ORDER_NOT_FOUND", "Card order not found", 404)


class CardNotFoundError(IdCardError):
    def __init__(self) -> None:
        super().__init__("CARD_NOT_FOUND", "Identity card not found", 404)


class CardStateError(IdCardError):
    def __init__(self, state: str, expected: str) -> None:
        super().__init__("INVALID_CARD_STATE", f"Card is {state!r}; expected {expected!r}")


class SubjectNotFoundError(IdCardError):
    def __init__(self, person_id: str) -> None:
        super().__init__("SUBJECT_NOT_FOUND", f"No person {person_id!r} in this tenant", 404)


class CrossTenantError(IdCardError):
    def __init__(self) -> None:
        super().__init__("CROSS_TENANT", "Resource not found", 404)
