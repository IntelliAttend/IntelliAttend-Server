"""Cloudflare R2 (S3-compatible) adapter."""

from __future__ import annotations

import asyncio

from app.core.config import settings
from app.services.storage.object_store import ObjectStoreUnavailableError, validate_key


class R2Store:
    """The only place that talks to boto3 for artifact bytes."""

    def _client(self):
        from app.services.storage.r2_client import get_r2_client

        client = get_r2_client()
        if client is None:
            raise ObjectStoreUnavailableError("R2 client is not configured")
        return client

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        key = validate_key(key)
        try:
            await asyncio.to_thread(
                self._client().put_object,
                Bucket=settings.R2_BUCKET_NAME,
                Key=key,
                Body=data,
                ContentType=content_type,
            )
        except ObjectStoreUnavailableError:
            raise
        except Exception as exc:
            raise ObjectStoreUnavailableError("R2 put failed") from exc

    async def get(self, key: str) -> tuple[bytes, str]:
        key = validate_key(key)
        try:
            response = await asyncio.to_thread(
                self._client().get_object, Bucket=settings.R2_BUCKET_NAME, Key=key
            )
        except ObjectStoreUnavailableError:
            raise
        except Exception as exc:
            raise ObjectStoreUnavailableError("R2 get failed") from exc
        return response["Body"].read(), response.get("ContentType", "application/octet-stream")

    async def delete(self, key: str) -> bool:
        key = validate_key(key)
        try:
            await asyncio.to_thread(
                self._client().delete_object, Bucket=settings.R2_BUCKET_NAME, Key=key
            )
            return True
        except ObjectStoreUnavailableError:
            return False
        except Exception:
            return False

    async def head(self, key: str) -> bool:
        key = validate_key(key)
        try:
            await asyncio.to_thread(
                self._client().head_object, Bucket=settings.R2_BUCKET_NAME, Key=key
            )
            return True
        except ObjectStoreUnavailableError:
            return False
        except Exception:
            return False

    async def presign(self, key: str, *, seconds: int = 300) -> str:
        key = validate_key(key)
        from app.services.storage.r2_client import generate_presigned_url

        url = await generate_presigned_url(key, expires_in=seconds)
        if not url:
            raise ObjectStoreUnavailableError("R2 presign failed")
        return url
