import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
from botocore.config import Config as BotoConfig

from app.core.config import settings

logger = logging.getLogger(__name__)


def _get_r2_client():
    if not settings.R2_ACCOUNT_ID:
        logger.warning("R2_ACCOUNT_ID not set — R2 client unavailable")
        return None
    endpoint_url = f"https://{settings.R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=settings.R2_ACCESS_KEY_ID,
        aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
        config=BotoConfig(
            region_name="auto",
            s3={"addressing_style": "virtual"},
            connect_timeout=10,
            read_timeout=30,
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


_r2_client = None


def get_r2_client():
    global _r2_client
    if _r2_client is None:
        _r2_client = _get_r2_client()
    return _r2_client


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _build_storage_path(
    institution_id: str,
    scope: str,
    faculty_id: str | None,
    file_uuid: str,
    ext: str,
    subject_code: str | None = None,
) -> str:
    if scope == "promo":
        return f"{institution_id}/promo/{file_uuid}{ext}"
    sub = subject_code or "_unclassified"
    if scope == "college_shared":
        return f"{institution_id}/resources/{sub}/college_shared/{file_uuid}{ext}"
    return f"{institution_id}/resources/{sub}/faculty_private/{faculty_id}/{file_uuid}{ext}"


def _parse_ext(file_name: str) -> str:
    idx = file_name.rfind(".")
    if idx == -1:
        return ""
    return file_name[idx:].lower()


async def upload_to_r2(
    data: bytes,
    institution_id: str,
    scope: str,
    faculty_id: str | None = None,
    file_name: str = "",
    subject_code: str | None = None,
) -> str | None:
    client = get_r2_client()
    if not client:
        logger.error("R2 client not available — cannot upload")
        return None

    import uuid

    file_uuid = str(uuid.uuid4())
    ext = _parse_ext(file_name)
    storage_path = _build_storage_path(
        institution_id,
        scope,
        faculty_id,
        file_uuid,
        ext,
        subject_code=subject_code,
    )

    try:
        client.put_object(
            Bucket=settings.R2_BUCKET_NAME,
            Key=storage_path,
            Body=data,
            ContentType=_guess_mime(ext),
        )
        logger.info("Uploaded to R2: %s (%d bytes)", storage_path, len(data))
        return storage_path
    except Exception as e:
        logger.error("R2 upload failed for %s: %s", storage_path, e)
        return None


async def generate_presigned_url(storage_path: str, expires_in: int = 3600) -> str | None:
    client = get_r2_client()
    if not client:
        logger.error("R2 client not available — cannot generate pre-signed URL")
        return None

    try:
        url: str = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.R2_BUCKET_NAME, "Key": storage_path},
            ExpiresIn=expires_in,
        )
        return url
    except Exception as e:
        logger.error("Failed to generate pre-signed URL for %s: %s", storage_path, e)
        return None


async def delete_from_r2(storage_path: str) -> bool:
    client = get_r2_client()
    if not client:
        return False

    try:
        client.delete_object(Bucket=settings.R2_BUCKET_NAME, Key=storage_path)
        logger.info("Deleted from R2: %s", storage_path)
        return True
    except Exception as e:
        logger.error("R2 delete failed for %s: %s", storage_path, e)
        return False


async def download_from_r2(storage_path: str) -> tuple[Any, str] | None:
    """Fetch an object from R2.

    Returns (file-like body, content_type) or None if missing/unreachable.
    """
    client = get_r2_client()
    if not client:
        return None

    try:
        resp = client.get_object(Bucket=settings.R2_BUCKET_NAME, Key=storage_path)
        content_type: str = resp.get("ContentType", "application/octet-stream")
        return resp["Body"], content_type
    except Exception as e:
        logger.warning("R2 get failed for %s: %s", storage_path, e)
        return None


_MIME_MAP = {
    ".pdf": "application/pdf",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _guess_mime(ext: str) -> str:
    return _MIME_MAP.get(ext, "application/octet-stream")
