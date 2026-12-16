"""LRU cache adaptation, decoupled from functools.lru_cache internals so it can be reused directly."""
from collections import namedtuple
from typing import Generic, Optional, TypeVar

_K = TypeVar('_K')  #:
_V = TypeVar('_V')  #:

CacheInfo = namedtuple("CacheInfo", ["hits", "misses", "maxsize", "currsize"])
"""Statistics snapshot returned by :meth:`LRUCache.cache_info`."""


class LRUCache(Generic[_K, _V]):
    """A thread-safe least-recently-used cache with a dict-like interface.

    Adapted from ``functools.lru_cache``, but usable directly (not only as a decorator).

    Entries are stored in a dict (``cache``) that maps each key to a *link*: a list
    ``[prev, next, key, result]`` that is part of a circular doubly linked list. The list is
    ordered from least to most recently used, starting at ``root``. When the cache is full,
    adding a new key recycles the oldest link (the one after ``root``) for the new entry.

    Typical use, mirroring ``functools.lru_cache``::

        if key in cache:          # counts a hit or a miss
            value = cache[key]    # marks the key as most recently used
        else:
            value = compute(key)
            cache[key] = value    # evicts the least recently used key if the cache is full

    Note:
        Only ``in`` updates the hit/miss statistics, and only ``[]`` updates the recency order.
        ``cache[key]`` returns ``None`` for a missing key instead of raising ``KeyError``, and
        assigning to a key that is already present does not replace its value.

    Attributes:
        sentinel: Unique object used to signal cache misses.
        PREV: Index of the previous-link field in a link.
        NEXT: Index of the next-link field in a link.
        KEY: Index of the key field in a link.
        RESULT: Index of the cached-value field in a link.
        maxsize: Maximum number of entries, or ``None`` for an unbounded cache.
        hits: Number of successful ``in`` checks since creation or the last ``cache_clear``.
        misses: Number of failed ``in`` checks since creation or the last ``cache_clear``.
        full: Whether ``maxsize`` entries are stored, so the next new key evicts the oldest one.
    """

    sentinel = object()
    PREV, NEXT, KEY, RESULT = 0, 1, 2, 3  # names for the link fields

    def __init__(self, maxsize: Optional[int] = None):
        from _thread import RLock

        self.cache = {}
        self.hits = self.misses = 0
        self.full = False
        self.cache_get = self.cache.get  # bound method to lookup a key or return None
        self.cache_len = self.cache.__len__  # get cache size without calling len()
        self.lock = RLock()  # because linkedlist updates aren't threadsafe
        self.root = []  # root of the circular doubly linked list
        self.root[:] = [self.root, self.root, None, None]  # initialize by pointing to self
        self.maxsize = maxsize

    def __contains__(self, item: _K) -> bool:
        """Check whether ``item`` is cached, counting a hit or a miss. Does not change the recency order."""
        with self.lock:
            link = self.cache_get(item)
            if link is not None:
                self.hits += 1
                return True
            self.misses += 1
            return False

    def __getitem__(self, item: _K) -> _V:
        """Return the cached value and mark ``item`` as most recently used.

        Returns ``None`` if ``item`` is not cached. Does not change the hit/miss statistics.
        """
        with self.lock:
            link = self.cache_get(item)
            if link is not None:
                # Move the link to the most recently used end of the circular queue (just before root)
                link_prev, link_next, _key, result = link
                link_prev[LRUCache.NEXT] = link_next
                link_next[LRUCache.PREV] = link_prev
                last = self.root[LRUCache.PREV]
                last[LRUCache.NEXT] = self.root[LRUCache.PREV] = link
                link[LRUCache.PREV] = last
                link[LRUCache.NEXT] = self.root
                return result

    def __setitem__(self, key: _K, value: _V):
        """Cache ``value`` under ``key`` as the most recently used entry.

        If the cache is full, the least recently used entry is evicted. If ``key`` is already
        cached, nothing happens (the stored value is kept).
        """
        with self.lock:
            if key in self.cache:
                # Getting here means that this same key was added to the
                # cache while the lock was released.  Since the link
                # update is already done, we need only return the
                # computed result and update the count of misses.
                pass
            elif self.full:
                # Use the old root to store the new key and result.
                oldroot = self.root
                oldroot[LRUCache.KEY] = key
                oldroot[LRUCache.RESULT] = value
                # Empty the oldest link and make it the new root.
                # Keep a reference to the old key and old result to
                # prevent their ref counts from going to zero during the
                # update. That will prevent potentially arbitrary object
                # clean-up code (i.e. __del__) from running while we're
                # still adjusting the links.
                self.root = oldroot[LRUCache.NEXT]
                oldkey = self.root[LRUCache.KEY]
                _oldresult = self.root[LRUCache.RESULT]  # noqa: F841
                self.root[LRUCache.KEY] = self.root[LRUCache.RESULT] = None
                # Now update the cache dictionary.
                del self.cache[oldkey]
                # Save the potentially reentrant cache[key] assignment
                # for last, after the root and links have been put in
                # a consistent state.
                self.cache[key] = oldroot
            else:
                # Put result in a new link at the front of the queue.
                last = self.root[LRUCache.PREV]
                link = [last, self.root, key, value]
                last[LRUCache.NEXT] = self.root[LRUCache.PREV] = self.cache[key] = link
                # Use the cache_len bound method instead of the len() function
                # which could potentially be wrapped in an lru_cache itself.
                if self.maxsize is not None:
                    self.full = (self.cache_len() >= self.maxsize)

    def cache_info(self) -> CacheInfo:
        """Report cache statistics as a ``(hits, misses, maxsize, currsize)`` named tuple."""
        with self.lock:
            return CacheInfo(self.hits, self.misses, self.maxsize, self.cache_len())

    def cache_clear(self):
        """Clear the cache and cache statistics."""
        with self.lock:
            self.cache.clear()
            self.root[:] = [self.root, self.root, None, None]
            self.hits = self.misses = 0
            self.full = False
