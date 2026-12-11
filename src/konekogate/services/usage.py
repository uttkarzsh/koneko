"""Counts tokens while a stream passes through and saves one usage row at the end.

Temporary: the insert runs inline in `finally`. Day 4 shows it fails on client disconnect,
Day 6 moves it to a Redis Stream and a worker.
"""

import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field

import anyio
import structlog

from konekogate.db import DbPool
from konekogate.db.repositories import usage
from konekogate.db.repositories.keys import KeyContext
from konekogate.errors import upstream_error
from konekogate.limits.redis_limiter import Limiter
from konekogate.providers.base import Chunk, Delta, ProviderError, UsageChunk

log = structlog.get_logger()


@dataclass(slots=True)
class Meter:
    pool: DbPool
    request_id: str
    key: KeyContext
    model_id: str
    limiter: Limiter
    reserved: int  # tokens taken from the TPM bucket at admission
    prompt_tokens: int  # an estimate until the provider reports the exact count
    completion_tokens: int = 0
    ttft_ms: int | None = None
    started: float = field(default_factory=time.perf_counter)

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
        event = usage.UsageEvent(
            request_id=self.request_id,
            api_key_id=self.key.key_id,
            org_id=self.key.org_id,
            model_id=self.model_id,
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            status=status,
            error_code=code,
            ttft_ms=self.ttft_ms,
            latency_ms=self._ms(),
        )
        # Reserve, then settle: give back what wasn't used, or charge what went over.
        await self.limiter.settle(
            self.key, self.prompt_tokens + self.completion_tokens - self.reserved
        )
        try:
            async with self.pool.acquire(timeout=5) as conn:
                await usage.insert(conn, event)
        except Exception as e:  # losing a usage row must not break the answer
            log.error("usage_save_failed", error=repr(e))
