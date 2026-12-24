import asyncio
import time
from collections import defaultdict, deque
from typing import Protocol

from fastapi import status

from app.core.errors import CampusOSError


class RateLimiterPort(Protocol):
    """
    Rate limiting boundary for sensitive authentication endpoints.

    In single-process development/testing, `InMemorySlidingWindowRateLimiter` provides
    sliding-window throttling. Multi-worker production deployments should bind a
    Redis-backed implementation to this port.
    """

    async def check_and_consume(
        self, key: str, *, max_attempts: int, window_seconds: int
    ) -> None: ...


class InMemorySlidingWindowRateLimiter:
    """Thread/async-safe in-memory sliding window limiter."""

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def check_and_consume(self, key: str, *, max_attempts: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        async with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_attempts:
                raise CampusOSError(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    code="RATE_LIMIT_EXCEEDED",
                    title="Too Many Requests",
                    detail="Too many authentication attempts. Please wait and try again.",
                    error_type="https://campusos.in/errors/rate-limit-exceeded",
                )
            bucket.append(now)

    async def reset(self) -> None:
        async with self._lock:
            self._buckets.clear()
