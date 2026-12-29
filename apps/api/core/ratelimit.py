"""A small in-memory limit per key (one API process). Supabase and the host limit too."""

import threading
import time


class RateLimit:
    def __init__(self, times: int, seconds: float) -> None:
        self._times, self._seconds = times, seconds
        self._seen: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        """True if this one is allowed (and counted)."""
        now = time.monotonic()
        with self._lock:
            if len(self._seen) > 10_000:  # forget idle keys, so strangers can't grow this forever
                self._seen = {k: v for k, v in self._seen.items() if now - v[-1] < self._seconds}
            recent = [t for t in self._seen.get(key, []) if now - t < self._seconds]
            allowed = len(recent) < self._times
            if allowed:
                recent.append(now)
            if recent:
                self._seen[key] = recent
            return allowed
