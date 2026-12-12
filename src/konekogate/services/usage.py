"""Counts tokens while a stream passes through, then queues one usage event for the worker."""

import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import UTC, datetime

import anyio
import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from konekogate import metrics
from konekogate.db import DbPool
from konekogate.db.repositories import usage
from konekogate.db.repositories.keys import KeyContext
from konekogate.errors import upstream_error
from konekogate.limits.redis_limiter import Limiter
from konekogate.providers.base import Chunk, Delta, ProviderError, UsageChunk
from konekogate.services import usage_stream

log = structlog.get_logger()


@dataclass(slots=True)
class Meter:
    pool: DbPool
    redis: Redis
    request_id: str
    key: KeyContext
    model_id: str
    limiter: Limiter
    reserved: int  # tokens taken from the TPM bucket at admission
    prompt_tokens: int  # an estimate until the provider reports the exact count
    completion_tokens: int = 0
    ttft_ms: int | None = None
    started: float = field(default_factory=time.perf_counter)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def _ms(self) -> int:
        return int((time.perf_counter() - self.started) * 1000)

    async def watch(self, chunks: AsyncGenerator[Chunk]) -> AsyncGenerator[Chunk]:
        status, code = 499, "client_disconnected"  # unless the loop below finishes
        try:
            async for chunk in chunks:
                if isinstance(chunk, Delta):
                    if self.ttft_ms is None:
                        self.ttft_ms = self._ms()
                    self.completion_tokens += 1  # about one token per chunk, until UsageChunk
                elif isinstance(chunk, UsageChunk):
                    self.prompt_tokens = chunk.prompt_tokens
                    self.completion_tokens = chunk.completion_tokens
                yield chunk
            status, code = 200, None
        except ProviderError as e:
            err = upstream_error(e)
            status, code = err.status, err.code
            raise
        finally:
            # A client hang-up cancels this task, and a cancelled task can't await anything,
            # so without the shield the usage row would never be saved.
            with anyio.CancelScope(shield=True):
                await chunks.aclose()
                await self.save(status, code)

    async def save(self, status: int, code: str | None) -> None:
        metrics.observe_request(
            self.model_id,
            status,
            time.perf_counter() - self.started,
            self.ttft_ms,
            self.prompt_tokens,
            self.completion_tokens,
        )
        event = usage.UsageEvent(
            request_id=uuid.UUID(self.request_id),
            api_key_id=self.key.key_id,
            org_id=self.key.org_id,
            model_id=self.model_id,
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            status=status,
            error_code=code,
            ttft_ms=self.ttft_ms,
            latency_ms=self._ms(),
            created_at=self.created_at,
        )
        # Reserve, then settle: give back what wasn't used, or charge what went over.
        await self.limiter.settle(
            self.key, self.prompt_tokens + self.completion_tokens - self.reserved
        )
        try:
            await usage_stream.publish(self.redis, event)
            return
        except RedisError as e:  # no queue: write straight to Postgres instead
            log.warning("usage_publish_failed", error=str(e))
        try:
            async with self.pool.acquire(timeout=5) as conn:
                await usage.insert_batch(conn, [event])
        except Exception as e:  # losing a usage row must not break the answer
            log.error("usage_save_failed", error=repr(e))
