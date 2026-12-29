"""Artifact kind policy — data, not per-tenant code branches.

A kind names the owning module, the byte/type ceiling and the retention rule.
The service resolves the policy from this table; no handler may reimplement it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

MB = 1024 * 1024


class ArtifactPolicyError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class KindPolicy:
    module: str
    max_bytes: int
    allowed_mime: frozenset[str]
    allowed_ext: frozenset[str]
    max_per_entity: int | None = None
    ttl_days: int | None = None
    presign_seconds: int = 300


_DOC = frozenset({"application/pdf"})
_IMAGE = frozenset({"image/jpeg", "image/png", "image/webp"})
_MEDIA = frozenset(
    {
        "video/mp4", "video/webm", "video/quicktime", "video/x-msvideo",
        "image/jpeg", "image/png", "image/gif", "image/webp",
    }
)

POLICIES: dict[str, KindPolicy] = {
    "leave_request": KindPolicy(
        module="leaves", max_bytes=10 * MB, allowed_mime=_DOC | _IMAGE,
        allowed_ext=frozenset({".pdf", ".jpg", ".jpeg", ".png"}), max_per_entity=5,
        ttl_days=365,
    ),
    "resource": KindPolicy(
        module="resources", max_bytes=50 * MB,
        allowed_mime=_DOC | frozenset({"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}),
        allowed_ext=frozenset({".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".txt", ".csv"}),
    ),
    "media_push": KindPolicy(
        module="media_push", max_bytes=50 * MB, allowed_mime=_MEDIA,
        allowed_ext=frozenset({".mp4", ".webm", ".mov", ".avi", ".jpg", ".jpeg", ".png", ".gif", ".webp"}),
        max_per_entity=1, ttl_days=7, presign_seconds=7 * 24 * 3600,
    ),
    "promo": KindPolicy(
        module="media_push", max_bytes=10 * MB, allowed_mime=_IMAGE,
        allowed_ext=frozenset({".jpg", ".jpeg", ".png", ".webp"}), max_per_entity=1,
    ),
    "report_export": KindPolicy(
        module="admin_console", max_bytes=25 * MB,
        allowed_mime=frozenset({
            "application/pdf", "text/csv",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "text/html", "application/json",
        }),
        allowed_ext=frozenset({".pdf", ".csv", ".xlsx", ".html", ".json"}),
        ttl_days=30,
    ),
    "admission": KindPolicy(
        module="admissions", max_bytes=10 * MB, allowed_mime=_DOC | _IMAGE,
        allowed_ext=frozenset({".pdf", ".jpg", ".jpeg", ".png"}), max_per_entity=5,
    ),
    "exit_document": KindPolicy(
        module="admin_console", max_bytes=10 * MB, allowed_mime=_DOC | _IMAGE,
        allowed_ext=frozenset({".pdf", ".jpg", ".jpeg", ".png"}), max_per_entity=10,
    ),
    "fee_refund": KindPolicy(
        module="fees", max_bytes=10 * MB, allowed_mime=_DOC | _IMAGE,
        allowed_ext=frozenset({".pdf", ".jpg", ".jpeg", ".png"}), max_per_entity=5,
    ),
    "authority_document": KindPolicy(
        module="admin_console", max_bytes=25 * MB, allowed_mime=_DOC,
        allowed_ext=frozenset({".pdf", ".doc", ".docx"}),
    ),
    "board_notice": KindPolicy(
        module="smartboard", max_bytes=25 * MB, allowed_mime=_DOC | _IMAGE,
        allowed_ext=frozenset({".pdf", ".jpg", ".jpeg", ".png"}),
    ),
    # Exam template logos/images and question diagrams. Faculty may upload
    # question images, so the ceiling allows images and PDFs under the
    # examinations module.
    "exam_asset": KindPolicy(
        module="examinations", max_bytes=10 * MB, allowed_mime=_DOC | _IMAGE,
        allowed_ext=frozenset({".pdf", ".jpg", ".jpeg", ".png", ".webp"}),
        max_per_entity=20,
    ),
    # Server-generated official question-paper PDFs. One per submitted version
    # (plus explicit regeneration revisions), so no max_per_entity ceiling.
    "exam_paper_pdf": KindPolicy(
        module="examinations", max_bytes=25 * MB, allowed_mime=_DOC,
        allowed_ext=frozenset({".pdf"}),
    ),
    "onboarding_logo": KindPolicy(
        module="admin_console", max_bytes=5 * MB, allowed_mime=_IMAGE,
        allowed_ext=frozenset({".jpg", ".jpeg", ".png", ".webp"}),
    ),
    # Tenant-owned replacement for the super-admin's onboarding logo.
    "institution_logo": KindPolicy(
        module="admin_console", max_bytes=5 * MB, allowed_mime=_IMAGE,
        allowed_ext=frozenset({".jpg", ".jpeg", ".png", ".webp"}),
    ),
    "institution_banner": KindPolicy(
        module="admin_console", max_bytes=5 * MB, allowed_mime=_IMAGE,
        allowed_ext=frozenset({".jpg", ".jpeg", ".png", ".webp"}),
    ),
    "institution_watermark_auto": KindPolicy(
        module="admin_console", max_bytes=5 * MB, allowed_mime=_IMAGE,
        allowed_ext=frozenset({".png"}),
    ),
    "institution_watermark_custom": KindPolicy(
        module="admin_console", max_bytes=5 * MB, allowed_mime=_IMAGE,
        allowed_ext=frozenset({".png"}),
    ),
    "onboarding_letterhead": KindPolicy(
        module="admin_console", max_bytes=5 * MB, allowed_mime=_IMAGE,
        allowed_ext=frozenset({".jpg", ".jpeg", ".png", ".webp"}),
    ),
    "onboarding_signature": KindPolicy(
        module="admin_console", max_bytes=2 * MB, allowed_mime=_IMAGE,
        allowed_ext=frozenset({".jpg", ".jpeg", ".png", ".webp"}),
    ),
    "onboarding_seal": KindPolicy(
        module="admin_console", max_bytes=2 * MB, allowed_mime=_IMAGE,
        allowed_ext=frozenset({".jpg", ".jpeg", ".png", ".webp"}),
    ),
    "voucher": KindPolicy(
        module="accounts", max_bytes=10 * MB, allowed_mime=_DOC | _IMAGE,
        allowed_ext=frozenset({".pdf", ".jpg", ".jpeg", ".png", ".webp"}),
        max_per_entity=10, ttl_days=365,
    ),
    "onboarding_contract": KindPolicy(
        module="admin_console", max_bytes=25 * MB,
        allowed_mime=frozenset({"application/pdf"}),
        allowed_ext=frozenset({".pdf"}),
    ),
}

ALLOWED_ENTITY_TYPES = frozenset(
    {
        "leave_request", "resource", "admission", "exit_document", "fee_refund",
        "authority_document", "media_push", "promo", "report_export",
        "board_notice", "diagnostic_bundle", "onboarding",
        "exam_template", "exam_paper", "exam_paper_version", "voucher",
        "institution_profile",
    }
)

# A platform/global artifact has no owning domain row yet.
UNBOUND_ENTITY_ID = "unbound"


def policy_for(kind: str) -> KindPolicy:
    policy = POLICIES.get(kind)
    if policy is None:
        raise ArtifactPolicyError("UNKNOWN_ARTIFACT_KIND", f"Unknown artifact kind {kind!r}")
    return policy


def normalise_ext(file_name: str) -> str:
    idx = file_name.rfind(".")
    return file_name[idx:].lower() if idx >= 0 else ""


_MAGIC: Final[dict[str, tuple[bytes, ...]]] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".webp": (b"RIFF",),
    ".pdf": (b"%PDF-",),
}


def validate_upload(
    kind: str, file_name: str, mime_type: str, size: int, data: bytes | None = None
) -> tuple[KindPolicy, str]:
    """Return (policy, ext) or raise ArtifactPolicyError with a stable code."""
    policy = policy_for(kind)
    ext = normalise_ext(file_name)
    if not ext or ext not in policy.allowed_ext:
        raise ArtifactPolicyError("UNSUPPORTED_TYPE", f"Unsupported file type {ext or '(none)'}")
    if mime_type and mime_type not in policy.allowed_mime:
        raise ArtifactPolicyError("UNSUPPORTED_TYPE", f"Content type {mime_type} not allowed")
    if size <= 0:
        raise ArtifactPolicyError("EMPTY_FILE", "Empty file")
    if size > policy.max_bytes:
        raise ArtifactPolicyError("FILE_TOO_LARGE", f"File exceeds {policy.max_bytes // MB} MB limit")
    if data is not None and (kind.startswith("onboarding_") or kind.startswith("institution_")):
        candidates = _MAGIC.get(ext, ())
        if not candidates or not any(data.startswith(prefix) for prefix in candidates):
            raise ArtifactPolicyError("MAGIC_MISMATCH", "File content does not match its type")
    return policy, ext


def validate_entity_type(entity_type: str) -> str:
    if entity_type not in ALLOWED_ENTITY_TYPES:
        raise ArtifactPolicyError("UNKNOWN_ENTITY_TYPE", f"Unknown entity type {entity_type!r}")
    return entity_type


def build_storage_path(
    institution_id: str,
    entity_type: str,
    entity_id: str | None,
    artifact_id: str,
    ext: str,
) -> str:
    """The single authoritative key builder. Never accepts a caller key."""
    validate_entity_type(entity_type)
    if any(c in institution_id for c in ("/", "\\", "..", " ")) or not institution_id:
        raise ArtifactPolicyError("INVALID_TENANT", "Invalid institution id")
    # Promo posters are consumed by the unauthenticated public branding proxy,
    # whose key shape is part of the board contract. Keep that shape here —
    # still centrally defined, never assembled by a router.
    if entity_type == "promo":
        return f"{institution_id}/promo/{artifact_id}{ext}"
    target = entity_id or UNBOUND_ENTITY_ID
    if any(c in target for c in ("/", "\\", "..", " ")):
        raise ArtifactPolicyError("INVALID_ENTITY", "Invalid entity id")
    return f"{institution_id}/artifacts/{entity_type}/{target}/{artifact_id}{ext}"
