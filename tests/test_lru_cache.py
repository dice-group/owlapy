"""Tests for owlapy.utils.cache.LRUCache."""
import functools
import random
import threading
import unittest

import pytest

from owlapy.utils import cache as cache_module
from owlapy.utils.cache import LRUCache


def order(c):
    """Keys of the linked list, walking from root.NEXT until the root is reached."""
    keys = []
    node = c.root[LRUCache.NEXT]
    while node is not c.root:
        keys.append(node[LRUCache.KEY])
        node = node[LRUCache.NEXT]
    return keys


def list_length(c):
    return len(order(c))


# --- 1 ---------------------------------------------------------------------

def test_empty_cache_info_and_not_full():
    c = LRUCache(maxsize=3)
    info = c.cache_info()
    assert (info.hits, info.misses, info.maxsize, info.currsize) == (0, 0, 3, 0)
    assert info == cache_module.CacheInfo(hits=0, misses=0, maxsize=3, currsize=0)
    assert c.full is False


# --- 2 ---------------------------------------------------------------------

def test_setitem_getitem_roundtrip():
    c = LRUCache(maxsize=3)
    c["k"] = "v"
    assert c["k"] == "v"


# --- 3 ---------------------------------------------------------------------

def test_contains_counts_hit_and_miss():
    c = LRUCache(maxsize=3)
    c["a"] = 1
    assert ("a" in c) is True
    assert ("zzz" in c) is False
    info = c.cache_info()
    assert info.hits == 1
    assert info.misses == 1


# --- 4 ---------------------------------------------------------------------

def test_eviction_of_oldest():
    c = LRUCache(maxsize=2)
    for k in "abc":
        c[k] = k.upper()
    assert c.cache_info().currsize == 2
    assert c.cache_get("a") is None
    assert c["b"] == "B"
    assert c["c"] == "C"


# --- 5 ---------------------------------------------------------------------

def test_getitem_refreshes_recency():
    c = LRUCache(maxsize=2)
    c["a"] = 1
    c["b"] = 2
    assert c["a"] == 1
    c["c"] = 3
    assert c.cache_get("b") is None
    assert c["a"] == 1
    assert c["c"] == 3


# --- 6 ---------------------------------------------------------------------

def test_linked_list_order_and_move_to_end():
    c = LRUCache(maxsize=3)
    for k in "abc":
        c[k] = k
    assert order(c) == ["a", "b", "c"]
    c["a"]
    assert order(c) == ["b", "c", "a"]


# --- 7 ---------------------------------------------------------------------

def test_overflow_keeps_last_three():
    c = LRUCache(maxsize=3)
    for i in range(10):
        c[i] = i
    assert c.cache_info().currsize == 3
    assert c.full is True
    assert order(c) == [7, 8, 9]


# --- 8 ---------------------------------------------------------------------

def test_unbounded_never_evicts():
    c = LRUCache(maxsize=None)
    for i in range(1000):
        c[i] = i
    assert c.cache_info().currsize == 1000
    assert c.full is False
    assert c[0] == 0


# --- 9 ---------------------------------------------------------------------

def test_cache_clear_resets_everything():
    c = LRUCache(maxsize=2)
    c["a"] = 1
    c["b"] = 2
    assert "a" in c
    assert "x" not in c
    c.cache_clear()
    info = c.cache_info()
    assert (info.hits, info.misses, info.currsize) == (0, 0, 0)
    assert c.full is False
    assert c.cache_get("a") is None
    assert c.cache_get("b") is None


def test_cache_usable_and_evicts_after_clear():
    c = LRUCache(maxsize=2)
    for k in "abc":
        c[k] = k
    c.cache_clear()
    for k in "xyz":
        c[k] = k
    assert c.cache_info().currsize == 2
    assert c.cache_get("x") is None
    assert order(c) == ["y", "z"]
    assert c["y"] == "y"


# --- 10 --------------------------------------------------------------------

def test_cache_info_is_module_level_namedtuple():
    info = LRUCache(maxsize=4).cache_info()
    assert isinstance(info, cache_module.CacheInfo)
    assert info == (0, 0, 4, 0)
    assert cache_module.CacheInfo._fields == ("hits", "misses", "maxsize", "currsize")


def test_cache_info_type_is_same_across_calls_and_instances():
    a = LRUCache(maxsize=1).cache_info()
    b = LRUCache(maxsize=2).cache_info()
    assert type(a) is type(b) is cache_module.CacheInfo


# --- 11 characterisation (documented, not endorsed) ------------------------

def test_getitem_miss_returns_none():
    # Documented, not endorsed: a missing key returns None instead of raising KeyError.
    c = LRUCache(maxsize=2)
    assert c["missing"] is None


def test_getitem_does_not_change_counters():
    # Documented, not endorsed: __getitem__ never touches hits/misses.
    c = LRUCache(maxsize=2)
    c["a"] = 1
    c["a"]
    c["nope"]
    info = c.cache_info()
    assert (info.hits, info.misses) == (0, 0)


def test_contains_does_not_refresh_recency():
    # Documented, not endorsed: `in` does not move the key to most-recent.
    c = LRUCache(maxsize=2)
    c["a"] = 1
    c["b"] = 2
    assert "a" in c
    c["c"] = 3
    assert c.cache_get("a") is None
    assert c.cache_get("b") is not None



# --- 12 regression: call count ---------------------------------------------

def _wrap(f, c):
    def wrapped(k):
        if k in c:
            return c[k]
        v = f(k)
        c[k] = v
        return v
    return wrapped


def test_cached_function_called_once_per_distinct_key():
    calls = []

    def f(k):
        calls.append(k)
        return k * 2

    g = _wrap(f, LRUCache(maxsize=None))
    for _ in range(50):
        for k in range(10):
            assert g(k) == k * 2
    assert len(calls) == 10
    assert sorted(calls) == list(range(10))


def test_uncached_baseline_calls_every_time():
    calls = []

    def f(k):
        calls.append(k)
        return k * 2

    for _ in range(50):
        for k in range(10):
            f(k)
    assert len(calls) == 500


# --- 13 regression: functools parity ---------------------------------------

@pytest.mark.parametrize("maxsize", [1, 2, 5, 16, None])
def test_parity_with_functools_lru_cache(maxsize):
    rng = random.Random(12345)
    seq = [rng.randrange(40) for _ in range(2000)]

    ours_calls = []
    theirs_calls = []

    def f_ours(k):
        ours_calls.append(k)
        return k + 1

    @functools.lru_cache(maxsize=maxsize)
    def f_theirs(k):
        theirs_calls.append(k)
        return k + 1

    c = LRUCache(maxsize=maxsize)
    g = _wrap(f_ours, c)
    for k in seq:
        assert g(k) == f_theirs(k)

    assert ours_calls == theirs_calls
    assert tuple(c.cache_info()) == tuple(f_theirs.cache_info())


# --- 14 thread safety ------------------------------------------------------

def test_thread_safety_smoke():
    c = LRUCache(maxsize=8)
    errors = []

    def work(seed):
        rng = random.Random(seed)
        try:
            for _ in range(500):
                k = rng.randrange(20)
                op = rng.randrange(3)
                if op == 0:
                    _ = k in c
                elif op == 1:
                    c[k]
                else:
                    c[k] = k
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=work, args=(s,)) for s in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    size = c.cache_info().currsize
    assert size <= 8
    assert list_length(c) == size


# --- 16 public attributes --------------------------------------------------

def test_public_attributes_preserved():
    c = LRUCache(maxsize=2)
    for name in ["cache", "hits", "misses", "full", "cache_get", "cache_len",
                 "lock", "root", "maxsize", "sentinel", "PREV", "NEXT", "KEY", "RESULT"]:
        assert hasattr(c, name), name
    assert (LRUCache.PREV, LRUCache.NEXT, LRUCache.KEY, LRUCache.RESULT) == (0, 1, 2, 3)


# --- 15 readability --------------------------------------------------------

@pytest.mark.parametrize("obj", [LRUCache, LRUCache.__contains__, LRUCache.__getitem__,
                                 LRUCache.__setitem__, LRUCache.cache_info])
def test_docstrings_present(obj):
    assert obj.__doc__ and obj.__doc__.strip()


def test_class_docstring_replaced():
    assert "Constants shares by all lru cache instances" not in LRUCache.__doc__


# --- overwriting an existing key (fix: the value is replaced, the key becomes most recent) ---

def _full_cache(maxsize=3):
    c = LRUCache(maxsize=maxsize)
    for i in range(maxsize):
        c[f"k{i}"] = i
    return c


class TestLRUCacheReassign(unittest.TestCase):

    def test_reassign_replaces_value(self):
        c = LRUCache()
        c['a'] = 1
        c['a'] = 99
        self.assertEqual(c['a'], 99)

    def test_reassign_returns_new_not_old_value(self):
        c = LRUCache(maxsize=3)
        c['a'] = 'old'
        c['a'] = 'new'
        self.assertEqual(c['a'], 'new')
        self.assertNotEqual(c['a'], 'old')

    def test_reassign_keeps_size_unbounded(self):
        c = LRUCache()
        c['a'] = 1
        c['b'] = 2
        c['a'] = 3
        self.assertEqual(c.cache_info().currsize, 2)
        self.assertEqual(c['b'], 2)

    def test_reassign_on_full_cache_keeps_size_and_evicts_nothing(self):
        c = _full_cache(3)
        c['k1'] = 'new'
        self.assertEqual(c.cache_info().currsize, 3)
        self.assertEqual(c['k0'], 0)
        self.assertEqual(c['k1'], 'new')
        self.assertEqual(c['k2'], 2)

    def test_reassign_makes_key_most_recently_used(self):
        c = _full_cache(3)  # LRU order: k0, k1, k2
        c['k0'] = 'new'  # k0 becomes MRU; k1 is now LRU
        c['x'] = 'x'  # must evict k1
        self.assertIsNone(c['k1'])
        self.assertEqual(c['k0'], 'new')
        self.assertEqual(c['k2'], 2)
        self.assertEqual(c['x'], 'x')
        self.assertEqual(c.cache_info().currsize, 3)

    def test_reassign_does_not_change_hits_and_misses(self):
        c = _full_cache(3)
        _ = 'k0' in c
        _ = 'nope' in c
        before = c.cache_info()
        c['k1'] = 'new'
        after = c.cache_info()
        self.assertEqual((after.hits, after.misses), (before.hits, before.misses))
        self.assertEqual((after.hits, after.misses), (1, 1))

    def test_getitem_does_not_touch_hits_and_misses(self):
        c = LRUCache(maxsize=3)
        c['a'] = 1
        _ = c['a']
        _ = c['missing']
        info = c.cache_info()
        self.assertEqual((info.hits, info.misses), (0, 0))


class TestLRUCacheGetItem(unittest.TestCase):

    def test_getitem_miss_returns_none_without_raising(self):
        c = LRUCache(maxsize=2)
        self.assertIsNone(c['missing'])
        c['a'] = 1
        self.assertIsNone(c['missing'])

    def test_getitem_marks_key_most_recently_used(self):
        c = _full_cache(3)  # LRU order: k0, k1, k2
        self.assertEqual(c['k0'], 0)  # k1 becomes LRU
        c['x'] = 'x'
        self.assertIsNone(c['k1'])
        self.assertEqual(c['k0'], 0)
        self.assertEqual(c['k2'], 2)

    def test_getitem_recency_before_full(self):
        c = LRUCache(maxsize=3)
        c['a'] = 1
        c['b'] = 2
        _ = c['a']  # b is LRU
        c['c'] = 3  # now full
        c['d'] = 4  # evicts b
        self.assertIsNone(c['b'])
        self.assertEqual(c['a'], 1)
        self.assertEqual(c['c'], 3)
        self.assertEqual(c['d'], 4)

    def test_repeated_getitem_and_reassign_eviction_order(self):
        c = _full_cache(3)  # k0, k1, k2
        _ = c['k0']  # k1, k2, k0
        c['k2'] = 'n'  # k1, k0, k2
        c['x'] = 1  # evicts k1 -> k0, k2, x
        c['y'] = 2  # evicts k0 -> k2, x, y
        self.assertIsNone(c['k1'])
        self.assertIsNone(c['k0'])
        self.assertEqual(c['k2'], 'n')
        self.assertEqual(c['x'], 1)
        self.assertEqual(c['y'], 2)


class TestLRUCacheConcurrency(unittest.TestCase):

    def test_concurrent_reassign_and_get_stay_consistent(self):
        c = LRUCache(maxsize=5)
        keys = [f"k{i}" for i in range(5)]
        for k in keys:
            c[k] = -1
        errors = []

        def worker(tid):
            try:
                for n in range(2000):
                    k = keys[n % 5]
                    c[k] = (tid, n)
                    v = c[k]
                    if v is not None and not isinstance(v, (tuple, int)):
                        errors.append(v)
            except Exception as e:  # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(c.cache_info().currsize, 5)
        for k in keys:
            self.assertIsInstance(c[k], tuple)  # every key was reassigned to a tuple


if __name__ == '__main__':
    unittest.main()
