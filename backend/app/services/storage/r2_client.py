import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

import boto3
from botocore.config import Config as BotoConfig

from app.core.config import settings

logger = logging.getLogger(__name__)


def _get_r2_client():
    # Settings validation makes partial credentials impossible in a normally
    # booted process, but keep this defensive: a stale client must never be
    # built from half a configuration.
    if not all(
        value and value.strip()
        for value in (
            settings.R2_ACCOUNT_ID,
            settings.R2_ACCESS_KEY_ID,
            settings.R2_SECRET_ACCESS_KEY,
        )
    ):
        logger.warning("R2 credentials incomplete — R2 client unavailable")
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


def reset_r2_client() -> None:
    """Drop the cached client. Use after a config change and in test fixtures."""
    global _r2_client
    _r2_client = None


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
    if scope == "media":
        # Board media is tenant-owned, just like promos and resources. Never
        # let an unknown scope fall through to a faculty_private key with a
        # `None` segment in it.
        return f"{institution_id}/media/{file_uuid}{ext}"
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
        await asyncio.to_thread(
            client.put_object,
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
        url: str = await asyncio.to_thread(
            client.generate_presigned_url,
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
        await asyncio.to_thread(
            client.delete_object, Bucket=settings.R2_BUCKET_NAME, Key=storage_path
        )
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
        resp = await asyncio.to_thread(
            client.get_object, Bucket=settings.R2_BUCKET_NAME, Key=storage_path
        )
        content_type: str = resp.get("ContentType", "application/octet-stream")
        return resp["Body"], content_type
    except Exception as e:
        logger.warning("R2 get failed for %s: %s", storage_path, e)
        return None


def _aws_error_code(exc: Exception) -> str:
    """Return a sanitised error code — never the boto3 message.

    Client-side boto3 errors can embed the endpoint (and therefore the R2
    account id) in their message. The admin console only needs a stable code.
    """
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        error = response.get("Error")
        if isinstance(error, dict) and error.get("Code"):
            return str(error["Code"])
    return type(exc).__name__


async def r2_status() -> dict[str, Any]:
    """Operator-facing health of the R2 object store.

    Deliberately reports no account id, endpoint or credentials. A configured
    client whose keys are wrong is reported as `error`, not `ok`.
    """
    client = get_r2_client()
    result: dict[str, Any] = {
        "configured": client is not None,
        "bucket": settings.R2_BUCKET_NAME,
        "status": "ok" if client is not None else "unconfigured",
        "error_code": None,
        "checked_at": datetime.now(UTC).isoformat(),
    }
    if client is None:
        return result
    try:
        await asyncio.to_thread(client.head_bucket, Bucket=settings.R2_BUCKET_NAME)
    except Exception as exc:
        logger.warning("R2 health check failed: %s", exc)
        result["status"] = "error"
        result["error_code"] = _aws_error_code(exc)
    return result


async def list_r2_objects(
    prefix: str = "",
    max_keys: int = 100,
    continuation_token: str | None = None,
) -> dict[str, Any]:
    """List bucket objects for the platform console. Read-only, tenant-agnostic.

    Returns a stable envelope even when R2 is unavailable so the UI can show a
    real empty/error state instead of a 500.
    """
    unavailable: dict[str, Any] = {
        "items": [],
        "truncated": False,
        "next_token": None,
        "available": False,
        "error_code": None,
    }
    client = get_r2_client()
    if client is None:
        return unavailable

    params: dict[str, Any] = {"Bucket": settings.R2_BUCKET_NAME, "MaxKeys": max_keys}
    if prefix:
        params["Prefix"] = prefix
    if continuation_token:
        params["ContinuationToken"] = continuation_token

    try:
        response = await asyncio.to_thread(client.list_objects_v2, **params)
    except Exception as exc:
        logger.error("R2 object listing failed: %s", exc)
        return {**unavailable, "error_code": _aws_error_code(exc)}

    items = [
        {
            "key": obj.get("Key", ""),
            "size": int(obj.get("Size", 0)),
            "last_modified": obj["LastModified"].isoformat() if obj.get("LastModified") else None,
            "etag": obj.get("ETag"),
        }
        for obj in response.get("Contents", [])
    ]
    return {
        "items": items,
        "truncated": bool(response.get("IsTruncated", False)),
        "next_token": response.get("NextContinuationToken"),
        "available": True,
        "error_code": None,
    }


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
