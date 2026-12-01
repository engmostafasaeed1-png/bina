from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any, BinaryIO, Literal

import aioboto3
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi.concurrency import run_in_threadpool

from app.config import get_settings


class ObjectStore:
    """Bucket access over the S3 API only (SeaweedFS locally, Huawei OBS in production).

    Create one per process and share it: the underlying client (and its connection pool) opens
    on first use and stays open until ``aclose``. A store is bound to the event loop it was
    first used on.
    """

    def __init__(
        self,
        *,
        endpoint: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
        addressing_style: Literal["path", "virtual"] = "path",
    ) -> None:
        self.bucket = bucket
        self._endpoint = endpoint
        self._access_key = access_key
        self._secret_key = secret_key
        self._region = region
        self._addressing_style = addressing_style
        self._stack: AsyncExitStack | None = None
        self._client: Any = None

    @classmethod
    def from_settings(cls, bucket: str | None = None) -> "ObjectStore":
        settings = get_settings()
        return cls(
            endpoint=settings.s3_endpoint,
            bucket=bucket or settings.s3_bucket,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key.get_secret_value(),
            region=settings.s3_region,
            addressing_style=settings.s3_addressing_style,
        )

    def client_config(self) -> Config:
        """botocore settings for this store.

        Checksums only when an operation requires them: newer botocore otherwise sends CRC32
        trailer checksums (aws-chunked uploads) on every PutObject, which S3-compatible stores
        such as OBS may reject.
        """
        return Config(
            signature_version="s3v4",
            s3={"addressing_style": self._addressing_style},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )

    async def _s3(self) -> Any:
        if self._client is None:
            stack = AsyncExitStack()
            client = await stack.enter_async_context(
                aioboto3.Session().client(
                    "s3",
                    endpoint_url=self._endpoint,
                    aws_access_key_id=self._access_key,
                    aws_secret_access_key=self._secret_key,
                    region_name=self._region,
                    config=self.client_config(),
                )
            )
            self._stack, self._client = stack, client
        return self._client

    async def aclose(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        self._stack = self._client = None

    async def ensure_bucket(self) -> None:
        """Create the bucket if it does not exist yet. Safe to call repeatedly."""
        s3 = await self._s3()
        try:
            await s3.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in {"404", "NoSuchBucket", "NotFound"}:
                raise
            try:
                await s3.create_bucket(Bucket=self.bucket)
            except ClientError as create_exc:  # lost a race with another starter
                code = create_exc.response.get("Error", {}).get("Code")
                if code not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                    raise

    async def ping(self) -> None:
        """A HEAD on the bucket (readiness check); raises if the store or bucket is unreachable."""
        s3 = await self._s3()
        await s3.head_bucket(Bucket=self.bucket)

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        s3 = await self._s3()
        await s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    async def get(self, key: str) -> bytes:
        s3 = await self._s3()
        response = await s3.get_object(Bucket=self.bucket, Key=key)
        async with response["Body"] as body:
            data: bytes = await body.read()
        return data

    async def delete(self, key: str) -> None:
        s3 = await self._s3()
        await s3.delete_object(Bucket=self.bucket, Key=key)

    async def keys(self, prefix: str) -> list[str]:
        """Every key under ``prefix`` (used to verify cleanup)."""
        s3 = await self._s3()
        found: list[str] = []
        async for page in s3.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix
        ):
            found.extend(item["Key"] for item in page.get("Contents", []))
        return found

    async def put_stream(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        """Upload from an open binary file in parts, so the object is never held in memory.

        The file is read in a worker thread: a large spooled file never blocks the event loop.
        """
        s3 = await self._s3()
        await s3.upload_fileobj(
            _ThreadedFile(fileobj), self.bucket, key, ExtraArgs={"ContentType": content_type}
        )

    async def download_to(self, key: str, path: Path) -> None:
        """Download an object into the file at ``path`` in parts (never the whole object)."""
        s3 = await self._s3()
        target = await run_in_threadpool(path.open, "wb")
        try:
            await s3.download_fileobj(self.bucket, key, _ThreadedFile(target))
        finally:
            await run_in_threadpool(target.close)


class _ThreadedFile:
    """Async ``read``/``write`` over a blocking file object (aioboto3 awaits coroutines)."""

    def __init__(self, fileobj: BinaryIO) -> None:
        self._file = fileobj

    async def read(self, size: int = -1) -> bytes:
        return await run_in_threadpool(self._file.read, size)

    async def write(self, data: bytes) -> int:
        return await run_in_threadpool(self._file.write, data)
