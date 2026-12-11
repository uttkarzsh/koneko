"""Plain-Python token bucket. The spec for Day 5's Lua script: both must decide the same."""

import math
from dataclasses import dataclass


@dataclass(slots=True)
class TokenBucket:
    capacity: float  # also the amount refilled per minute
    tokens: float
    ts_ms: int  # when `tokens` was last written

    @classmethod
    def full(cls, capacity: float, now_ms: int) -> "TokenBucket":
        return cls(capacity, capacity, now_ms)

    @property
    def rate(self) -> float:  # tokens per ms
        return self.capacity / 60_000

    def _refilled(self, now_ms: int) -> float:
        return min(self.capacity, self.tokens + (now_ms - self.ts_ms) * self.rate)

    def take(self, now_ms: int, cost: float) -> int:
        """0 if allowed (and charged), else how many ms until `cost` would fit."""
        available = self._refilled(now_ms)
        if available < cost:
            return math.ceil((cost - available) / self.rate)
        self.tokens, self.ts_ms = available - cost, now_ms
        return 0

    def settle(self, now_ms: int, extra: float) -> None:
        """After the answer: charge `extra` more (may go negative) or refund if negative."""
        self.tokens, self.ts_ms = min(self.capacity, self._refilled(now_ms) - extra), now_ms
