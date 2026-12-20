"""Rate limiters, per-thread HTTP sessions, and a pool for side lookups."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests


class RateLimiter:
    """Spaces request START times; threads sleep outside the lock so requests overlap."""

    def __init__(self, min_interval):
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self):
        with self._lock:
            now = time.monotonic()
            delay = max(0.0, self._next - now)
            self._next = max(now, self._next) + self.min_interval
        if delay:
            time.sleep(delay)


igdb_limiter = RateLimiter(0.26)    # IGDB allows ~4 req/sec
notion_limiter = RateLimiter(0.34)  # Notion averages 3 req/sec
hltb_limiter = RateLimiter(0.30)
steam_limiter = RateLimiter(0.20)

_tls = threading.local()


def http():
    """One requests.Session per thread (connection reuse = faster)."""
    s = getattr(_tls, "session", None)
    if s is None:
        s = requests.Session()
        _tls.session = s
    return s


# Small pool for the per-game side lookups (HLTB, Steam) so they run side by side.
# Created on first use and recreated after shutdown_io_pool().
_io_pool = None
_io_pool_lock = threading.Lock()


def submit_io(fn, *args):
    global _io_pool
    with _io_pool_lock:
        if _io_pool is None:
            _io_pool = ThreadPoolExecutor(max_workers=8)
        return _io_pool.submit(fn, *args)


def shutdown_io_pool():
    global _io_pool
    with _io_pool_lock:
        pool, _io_pool = _io_pool, None
    if pool is not None:
        pool.shutdown(wait=False)
