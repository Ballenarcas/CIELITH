import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable


class LoginRateLimiter:
    """In-memory sliding-window limiter for failed logins.

    Single-process only: counters reset on restart and are not shared between
    workers or replicas. Acceptable for the current single-instance deployment;
    move the counters to PostgreSQL before running more than one backend process.
    """

    _MAX_KEYS = 10_000

    def __init__(
        self, max_attempts: int, window_seconds: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._max = max_attempts
        self._window = window_seconds
        self._clock = clock
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._failures[key]
        while q and now - q[0] >= self._window:
            q.popleft()
        if not q:
            self._failures.pop(key, None)
        return q

    def retry_after(self, *keys: str) -> int:
        """Seconds until the next attempt is allowed; 0 if not limited."""
        now = self._clock()
        wait = 0.0
        with self._lock:
            for key in keys:
                q = self._prune(key, now)
                if len(q) >= self._max:
                    wait = max(wait, self._window - (now - q[0]))
        return int(wait) + 1 if wait > 0 else 0

    def record_failure(self, *keys: str) -> None:
        now = self._clock()
        with self._lock:
            if len(self._failures) > self._MAX_KEYS:
                for key in list(self._failures):
                    self._prune(key, now)
            for key in keys:
                self._failures[key].append(now)

    def reset(self, *keys: str) -> None:
        with self._lock:
            for key in keys:
                self._failures.pop(key, None)
