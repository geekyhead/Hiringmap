"""Per-host rate limiting.

One bucket per host, not one global bucket: crawling twenty ATS boards at 1
req/sec each is polite, while hitting one host twenty times a second is not.
"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass


@dataclass(slots=True)
class _Bucket:
    interval: float
    next_allowed_at: float = 0.0
    lock: asyncio.Lock | None = None


class HostRateLimiter:
    """Serializes requests per host to at most one every ``interval`` seconds.

    Deliberately a simple spacing limiter rather than a token bucket: bursts
    are exactly what gets a crawler blocked, so there is no burst allowance to
    accumulate.
    """

    def __init__(self, default_rate_per_sec: float) -> None:
        if default_rate_per_sec <= 0:
            raise ValueError("default_rate_per_sec must be positive")
        self._default_interval = 1.0 / default_rate_per_sec
        self._buckets: dict[str, _Bucket] = {}
        self._overrides: dict[str, float] = {}
        self._create_lock = asyncio.Lock()
        self._waits: defaultdict[str, float] = defaultdict(float)

    def set_host_interval(self, host: str, interval_seconds: float) -> None:
        """Apply a per-host delay, e.g. a robots.txt Crawl-delay.

        Only ever slows a host down. A source asking us to go faster than our
        own default does not get to.
        """
        interval = max(interval_seconds, self._default_interval)
        self._overrides[host] = interval
        bucket = self._buckets.get(host)
        if bucket is not None:
            bucket.interval = interval

    async def _bucket_for(self, host: str) -> _Bucket:
        bucket = self._buckets.get(host)
        if bucket is not None:
            return bucket
        async with self._create_lock:
            existing = self._buckets.get(host)
            if existing is not None:
                return existing
            created = _Bucket(
                interval=self._overrides.get(host, self._default_interval),
                lock=asyncio.Lock(),
            )
            self._buckets[host] = created
            return created

    async def acquire(self, host: str) -> float:
        """Block until this host may be hit again. Returns seconds waited."""
        bucket = await self._bucket_for(host)
        assert bucket.lock is not None
        async with bucket.lock:
            now = time.monotonic()
            delay = max(0.0, bucket.next_allowed_at - now)
            if delay > 0:
                await asyncio.sleep(delay)
            bucket.next_allowed_at = max(now, bucket.next_allowed_at) + bucket.interval
            self._waits[host] += delay
            return delay

    @property
    def total_wait_seconds(self) -> dict[str, float]:
        """Cumulative time spent being polite, per host. Useful in run logs."""
        return dict(self._waits)
