"""Object storage for clips, snapshots, floor plans and exports.

``S3Storage`` talks to SeaweedFS / any S3 API through boto3 (run in worker threads);
``LocalStorage`` keeps objects on the filesystem for development and tests.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import shutil
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from cctv_contracts.log_throttle import ThrottledLogger

from app.config import Settings

log = logging.getLogger(__name__)
_throttled_logger = ThrottledLogger(log)

CHUNK = 256 * 1024


class StorageError(Exception):
    pass


class ObjectNotFound(StorageError):
    pass


@dataclass(frozen=True)
class ObjectInfo:
    size: int
    content_type: str | None


class Storage(Protocol):
    name: str

    async def start(self) -> None: ...
    async def close(self) -> None: ...
    async def ping(self) -> bool: ...
    async def put(self, key: str, data: bytes, content_type: str) -> None: ...
    async def get(self, key: str) -> bytes: ...
    async def stat(self, key: str) -> ObjectInfo | None: ...
    async def exists(self, key: str) -> bool: ...
    async def delete(self, key: str) -> None: ...
    async def delete_many(self, keys: list[str]) -> int: ...
    async def copy(self, src: str, dst: str) -> None: ...
    def iter_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]: ...


def _safe_key(key: str) -> str:
    key = key.replace("\\", "/").lstrip("/")
    parts = [p for p in key.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts) or not parts:
        raise StorageError(f"invalid object key {key!r}")
    return "/".join(parts)


class LocalStorage:
    name = "local"

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root / _safe_key(key)

    async def start(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    async def close(self) -> None:
        return None

    async def ping(self) -> bool:
        try:
            await asyncio.to_thread(self.root.mkdir, parents=True, exist_ok=True)
            return self.root.is_dir() and os.access(self.root, os.W_OK)
        except OSError:
            _throttled_logger.warning("local media storage is not writable", exc_info=True)
            return False

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)

        await asyncio.to_thread(_write)

    async def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError as exc:
            raise ObjectNotFound(key) from exc

    async def stat(self, key: str) -> ObjectInfo | None:
        path = self._path(key)
        try:
            st = await asyncio.to_thread(path.stat)
        except FileNotFoundError:
            return None
        return ObjectInfo(size=st.st_size, content_type=mimetypes.guess_type(path.name)[0])

    async def exists(self, key: str) -> bool:
        return await self.stat(key) is not None

    async def delete(self, key: str) -> None:
        path = self._path(key)
        await asyncio.to_thread(lambda: path.unlink(missing_ok=True))

    async def delete_many(self, keys: list[str]) -> int:
        n = 0
        for key in keys:
            try:
                path = self._path(key)
            except StorageError:
                continue
            if path.exists():
                await asyncio.to_thread(path.unlink, True)
                n += 1
        return n

    async def copy(self, src: str, dst: str) -> None:
        s, d = self._path(src), self._path(dst)
        if not s.exists():
            raise ObjectNotFound(src)

        def _copy() -> None:
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(s, d)

        await asyncio.to_thread(_copy)

    async def iter_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]:
        """Yield bytes ``start..end`` (inclusive)."""
        path = self._path(key)
        try:
            fh = await asyncio.to_thread(path.open, "rb")
        except FileNotFoundError as exc:
            raise ObjectNotFound(key) from exc
        try:
            await asyncio.to_thread(fh.seek, start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = await asyncio.to_thread(fh.read, min(CHUNK, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk
        finally:
            await asyncio.to_thread(fh.close)


class S3Storage:
    name = "s3"

    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str | None,
        access_key: str | None,
        secret_key: str | None,
        region: str,
        create_bucket: bool = True,
    ) -> None:
        self.bucket = bucket
        self.create_bucket = create_bucket
        self._cfg: dict[str, Any] = {
            "endpoint_url": endpoint_url,
            "aws_access_key_id": access_key,
            "aws_secret_access_key": secret_key,
            "region_name": region,
        }
        self._client: Any = None

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "s3",
                config=Config(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}, s3={"addressing_style": "path"}),
                **self._cfg,
            )
        return self._client

    async def start(self) -> None:
        if not self.create_bucket:
            return

        def _ensure() -> None:
            from botocore.exceptions import ClientError

            try:
                self.client.head_bucket(Bucket=self.bucket)
            except ClientError:
                self.client.create_bucket(Bucket=self.bucket)

        try:
            await asyncio.to_thread(_ensure)
        except Exception:
            log.warning("could not verify/create bucket %s (storage may be unavailable)", self.bucket, exc_info=True)

    async def close(self) -> None:
        return None

    async def ping(self) -> bool:
        try:
            await asyncio.to_thread(self.client.head_bucket, Bucket=self.bucket)
            return True
        except Exception:
            _throttled_logger.warning("S3 storage ping failed", exc_info=True)
            return False

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        key = _safe_key(key)
        try:
            await asyncio.to_thread(self.client.put_object, Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)
        except Exception as exc:
            raise StorageError(f"upload of {key} failed: {exc.__class__.__name__}") from exc

    async def get(self, key: str) -> bytes:
        key = _safe_key(key)

        def _get() -> bytes:
            from botocore.exceptions import ClientError

            try:
                obj = self.client.get_object(Bucket=self.bucket, Key=key)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                    raise ObjectNotFound(key) from exc
                raise
            return obj["Body"].read()

        return await asyncio.to_thread(_get)

    async def stat(self, key: str) -> ObjectInfo | None:
        key = _safe_key(key)

        def _head() -> ObjectInfo | None:
            from botocore.exceptions import ClientError

            try:
                head = self.client.head_object(Bucket=self.bucket, Key=key)
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
                    return None
                raise
            return ObjectInfo(size=int(head["ContentLength"]), content_type=head.get("ContentType"))

        return await asyncio.to_thread(_head)

    async def exists(self, key: str) -> bool:
        return await self.stat(key) is not None

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=_safe_key(key))

    async def delete_many(self, keys: list[str]) -> int:
        safe = [_safe_key(k) for k in keys if k]
        n = 0
        for i in range(0, len(safe), 1000):
            batch = safe[i : i + 1000]
            await asyncio.to_thread(
                self.client.delete_objects,
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True},
            )
            n += len(batch)
        return n

    async def copy(self, src: str, dst: str) -> None:
        await asyncio.to_thread(
            self.client.copy_object,
            Bucket=self.bucket,
            Key=_safe_key(dst),
            CopySource={"Bucket": self.bucket, "Key": _safe_key(src)},
        )

    async def iter_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]:
        key = _safe_key(key)

        def _open() -> Any:
            from botocore.exceptions import ClientError

            try:
                return self.client.get_object(Bucket=self.bucket, Key=key, Range=f"bytes={start}-{end}")["Body"]
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                    raise ObjectNotFound(key) from exc
                raise

        body = await asyncio.to_thread(_open)
        try:
            while True:
                chunk = await asyncio.to_thread(body.read, CHUNK)
                if not chunk:
                    break
                yield chunk
        finally:
            await asyncio.to_thread(body.close)


def create_storage(settings: Settings) -> Storage:
    if settings.storage_backend == "s3":
        return S3Storage(
            bucket=settings.s3_bucket,
            endpoint_url=settings.s3_endpoint_url,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key.get_secret_value() if settings.s3_secret_key else None,
            region=settings.s3_region,
            create_bucket=settings.s3_create_bucket,
        )
    return LocalStorage(settings.storage_local_path)


def event_media_key(store_id: object, event_id: object, kind: str, when: Any) -> str:
    ext = "mp4" if kind == "clip" else "jpg"
    return f"events/{store_id}/{when:%Y/%m}/{event_id}/{kind}.{ext}"
