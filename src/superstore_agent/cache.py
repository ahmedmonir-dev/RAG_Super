"""A small in-memory cache: least recently used entries go first, and entries expire.

It is used twice. Query results are keyed by the structured request, so two wordings of one question
share them. Whole answers are keyed by the question and everything else that could change the reply:
earlier turns, model, prompt, data and documents. New data means a new key, never a stale answer.
"""

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any


def key(*parts: Any) -> str:
    text = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


class Cache[T]:
    def __init__(
        self,
        size: int = 256,
        ttl_seconds: float = 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._size = size
        self._ttl = ttl_seconds
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, T]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, name: str) -> T | None:
        with self._lock:
            found = self._items.get(name)
            if found is None or self._clock() - found[0] > self._ttl:
                self._items.pop(name, None)
                self.misses += 1
                return None
            self._items.move_to_end(name)
            self.hits += 1
            return found[1]

    def put(self, name: str, value: T) -> None:
        with self._lock:
            self._items[name] = (self._clock(), value)
            self._items.move_to_end(name)
            while len(self._items) > self._size:
                self._items.popitem(last=False)
