"""Small in-memory sliding-window rate limiter.

Per process only: fine for a single backend instance. If the backend is scaled to
several instances, move this to a shared store (e.g. Postgres or Redis).
"""

import time
from collections import defaultdict, deque
from threading import Lock

from app.core.errors import RateLimited


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def hit(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.limit:
                retry = max(1, int(self.window - (now - q[0])))
                raise RateLimited(
                    "Too many requests, slow down", details={"retry_after_seconds": retry}
                )
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
