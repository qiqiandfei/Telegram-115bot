# -*- coding: utf-8 -*-
"""Thread-safe bounded LRU + TTL cache with a standard dict/MutableMapping API."""

from collections import OrderedDict
from collections.abc import MutableMapping
import threading
import time
from typing import Callable, Iterator, Optional


class BoundedTTLCache(MutableMapping):
    """Thread-safe dict-compatible cache with optional maxsize (LRU) and TTL eviction."""

    def __init__(
        self,
        maxsize: int = 1000,
        ttl: Optional[float] = 600.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        if maxsize <= 0:
            raise ValueError("maxsize must be positive")
        self.maxsize = int(maxsize)
        self.ttl = float(ttl) if ttl is not None and ttl > 0 else None
        self._clock = clock
        self._lock = threading.RLock()
        self._data: OrderedDict = OrderedDict()

    def _is_expired(self, expires_at: Optional[float], now: float) -> bool:
        return expires_at is not None and now >= expires_at

    def purge_expired(self) -> int:
        """Remove all expired entries and return how many were removed."""
        if self.ttl is None:
            return 0
        now = self._clock()
        removed = 0
        with self._lock:
            expired_keys = [
                key
                for key, (_, expires_at) in self._data.items()
                if self._is_expired(expires_at, now)
            ]
            for key in expired_keys:
                self._data.pop(key, None)
                removed += 1
        return removed

    def __getitem__(self, key):
        now = self._clock()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                raise KeyError(key)
            value, expires_at = entry
            if self._is_expired(expires_at, now):
                self._data.pop(key, None)
                raise KeyError(key)
            self._data.move_to_end(key)
            return value

    def __setitem__(self, key, value):
        now = self._clock()
        expires_at = (now + self.ttl) if self.ttl is not None else None
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
            self._data[key] = (value, expires_at)
            if len(self._data) > self.maxsize:
                self.purge_expired()
                while len(self._data) > self.maxsize:
                    self._data.popitem(last=False)

    def __delitem__(self, key):
        with self._lock:
            if key not in self._data:
                raise KeyError(key)
            del self._data[key]

    def __contains__(self, key) -> bool:
        now = self._clock()
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return False
            _, expires_at = entry
            if self._is_expired(expires_at, now):
                self._data.pop(key, None)
                return False
            return True

    def __iter__(self) -> Iterator:
        self.purge_expired()
        with self._lock:
            return iter(list(self._data.keys()))

    def __len__(self) -> int:
        self.purge_expired()
        with self._lock:
            return len(self._data)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
