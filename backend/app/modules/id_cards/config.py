"""Typed identity-card configuration (P6: no free-form settings).

Platform defaults live here; an institution may override only the declared
keys and every value is validated. No per-tenant code branch can be expressed.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class IdCardConfig(BaseModel):
    """Typed identity-card configuration.

    Cards do not expire: no validity_days field and no automatic expiry exists.
    """

    id_code_prefix: str = Field(default="IC", min_length=2, max_length=6)
    enabled_audiences: tuple[str, ...] = (
        "student_floral",
        "student_vehicles",
        "student_hero",
        "student_professional",
        "professional",
        "visitor",
    )
    allow_student_theme_choice: bool = True
    allow_animation_choice: bool = True
    require_photo: bool = False
    branding_name: str | None = None

    @field_validator("id_code_prefix")
    @classmethod
    def _upper_prefix(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("enabled_audiences")
    @classmethod
    def _normalise_audiences(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(dict.fromkeys(v.strip().lower() for v in values if v.strip()))
        if not cleaned:
            raise ValueError("enabled_audiences must not be empty")
        return cleaned

    @classmethod
    def from_overrides(cls, overrides: dict | None) -> "IdCardConfig":
        """Build a config from tenant overrides; unknown keys are rejected."""
        if not overrides:
            return cls()
        values = dict(overrides)
        # Legacy deployments stored a validity period. Expiry is deliberately
        # removed; ignore the dead key rather than failing to load tenant config.
        values.pop("validity_days", None)
        unknown = set(values) - set(cls.model_fields)
        if unknown:
            raise ValueError(f"Unknown id-card config keys: {sorted(unknown)}")
        return cls(**values)

    @staticmethod
    def default_audience_for_role(role: str) -> str:
        """Role → default audience. Students get a creative template; staff professional."""
        return "student_floral" if role == "student" else "professional"


PLATFORM_DEFAULTS = IdCardConfig()
