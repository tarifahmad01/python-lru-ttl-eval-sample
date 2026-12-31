"""
AI Code Evaluation & Benchmark Sample — Thread-Safe Bounded LRU-TTL Cache
=========================================================================

Benchmark ID : EVAL-PY-042
Domain       : Python Concurrency, Caching, Systems Engineering
Target Role  : AI Code Evaluation & Quality Benchmarking (Python/JS/TS)

Structure of this file
----------------------
1. PROBLEM_STATEMENT       — Realistic production engineering specification.
2. FlawedLRUTTLCache       — Representative LLM-generated candidate solution
                             containing 6 subtle production defects.
3. ENGINEERING_REVIEW      — Structured line-by-line code review pinpointing
                             each bug, root cause, failure mode, and fix.
4. ThreadSafeLRUTTLCache   — Clean, idiomatic, O(1)-amortized reference
                             implementation with injectable monotonic clock.
5. TestLRUTTLCacheEval     — 14 deterministic unit & concurrency stress tests
                             verifying the reference implementation and
                             reproducing defects in the flawed candidate.

Run verification:
    python -m unittest python_eval_sample.py -v
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import threading
import time
from typing import Callable, Generic, Hashable, TypeVar
import unittest

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")

_MISSING = object()


# =============================================================================
# 1. PROBLEM STATEMENT
# =============================================================================

PROBLEM_STATEMENT = """
Implement a thread-safe, bounded LRU cache with per-entry TTL expiration:
`ThreadSafeLRUTTLCache(capacity: int, default_ttl: float, clock: Callable[[], float] = time.monotonic)`

Requirements:
1. Bounded capacity: store at most `capacity` live entries (`capacity > 0`, else raise `ValueError`).
2. TTL expiration: entries expire when `clock() >= expires_at`. `default_ttl > 0` and any
   per-key `ttl > 0` (else raise `ValueError`). Must use a monotonic clock to prevent
   NTP/wall-clock skew bugs.
3. LRU eviction: `get()` on a live key refreshes recency. Updating an existing key at full
   capacity must NOT evict another key. When inserting a new key at capacity, expired entries
   must be purged before evicting a live LRU entry.
4. Value transparency: `None`, `0`, `False`, and `""` are valid cached values and must be
   distinguishable from cache misses via `get(key, default=...)`.
5. Concurrency safety: all public operations (`get`, `put`, `delete`, `purge_expired`,
   `__contains__`, `__len__`, `stats`) must be safe under concurrent multi-threaded access.
6. Complexity: O(1) amortized `get`, `put`, and `delete` (excluding expired-entry sweeps).
"""


# =============================================================================
# 2. FLAWED AI-GENERATED CANDIDATE SOLUTION
# =============================================================================

class FlawedLRUTTLCache:
    """Typical LLM-generated candidate solution with subtle production defects.

    Passes naive single-threaded happy-path checks, but fails under clock skew,
    concurrency, capacity-boundary updates, expired-key buildup, and falsy inputs.
    """

    def __init__(self, capacity: int, default_ttl: float):
        self.capacity = capacity               # [BUG 5a] No validation for capacity <= 0
        self.default_ttl = default_ttl         # [BUG 5b] No validation for default_ttl <= 0
        self._cache: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key):
        # [BUG 2] TOCTOU race: reading _cache outside self._lock allows concurrent
        # put()/eviction to mutate OrderedDict or delete `key` before lock acquisition.
        if key not in self._cache:
            return None                        # [BUG 6a] Ambiguous None on miss vs cached None
        value, expires_at = self._cache[key]
        # [BUG 1] Uses wall-clock time.time() — breaks on NTP jumps / clock skew.
        if time.time() > expires_at:
            with self._lock:
                self._cache.pop(key, None)
            return None
        with self._lock:
            # [BUG 2 cont.] Key could have been evicted between check above and here -> KeyError
            self._cache.move_to_end(key)
        return value

    def put(self, key, value, ttl=None):
        # [BUG 5c] Falsy `or` treats explicit ttl=0 as default_ttl instead of raising ValueError.
        effective_ttl = ttl or self.default_ttl
        expires_at = time.time() + effective_ttl  # [BUG 1] Non-monotonic wall clock
        with self._lock:
            # [BUG 3] Evicts LRU key BEFORE checking if `key` already exists (over-eviction).
            # [BUG 4] Never purges expired entries before evicting live entries (capacity leak).
            if len(self._cache) >= self.capacity:
                self._cache.popitem(last=False)
            self._cache[key] = (value, expires_at)
            self._cache.move_to_end(key)

    def __contains__(self, key) -> bool:
        # [BUG 6b] Ignores TTL expiration and accesses _cache without lock.
        return key in self._cache

    def __len__(self) -> int:
        # [BUG 4 cont.] Counts expired entries as live and reads without lock.
        return len(self._cache)


# =============================================================================
# 3. STRUCTURED ENGINEERING REVIEW (LINE-BY-LINE EVALUATION)
# =============================================================================

ENGINEERING_REVIEW = """
Code Review Summary — FlawedLRUTTLCache (Verdict: REJECT / Major Revisions Required)
------------------------------------------------------------------------------------
[CRITICAL] Bug 1 — Non-Monotonic Clock (`time.time()` in `get` and `put`)
  - Root Cause: Wall-clock timestamps jump backward/forward on NTP sync or OS clock
    changes, causing entries to expire immediately or persist indefinitely.
  - Fix: Default to `time.monotonic` and accept an injectable `clock` callable for
    deterministic unit tests without `time.sleep()`.

[CRITICAL] Bug 2 — TOCTOU Concurrency Race in `get()`
  - Root Cause: Membership check and tuple unpacking occur outside `self._lock`.
    Under concurrent writes/evictions, `self._cache.move_to_end(key)` can raise
    `KeyError`, or `OrderedDict` internal doubly-linked pointers can be observed
    mid-mutation.
  - Fix: Guard the entire read-check-expire-promote sequence inside a single lock
    acquisition (`threading.RLock`).

[HIGH] Bug 3 — Spurious Eviction When Updating an Existing Key at Capacity (`put`)
  - Root Cause: `if len(self._cache) >= self.capacity:` runs before checking
    `if key in self._cache:`. Updating an existing key when full unnecessarily
    evicts a live LRU entry, shrinking effective cache size to `capacity - 1`.
  - Fix: Handle existing-key updates first (refresh value, TTL, and LRU position)
    and return early without touching other keys.

[HIGH] Bug 4 — Expired-Entry Capacity Leak (`put` and `__len__`)
  - Root Cause: Stale expired entries remain in `_cache` until individually queried.
    When `put()` reaches capacity, `popitem(last=False)` can evict a *live* key
    while expired entries occupy slots, and `len()` over-reports live count.
  - Fix: Purge expired entries before evicting any live key on capacity pressure,
    and exclude expired entries from `__len__` and `__contains__`.

[MEDIUM] Bug 5 — Missing Input Validation & Falsy `ttl=0` Fallback (`__init__`, `put`)
  - Root Cause: `capacity <= 0` or `default_ttl <= 0` are silently accepted, and
    `ttl or self.default_ttl` silently replaces `ttl=0` with `default_ttl`.
  - Fix: Explicitly check `if ttl is None:` and validate `capacity > 0`,
    `default_ttl > 0`, and `effective_ttl > 0`, raising `ValueError` otherwise.

[MEDIUM] Bug 6 — `None` Value Ambiguity & Stale `__contains__` (`get`, `__contains__`)
  - Root Cause: `get()` hardcodes `None` on miss, making a cached `None`
    indistinguishable from a miss. `__contains__` returns `True` for expired keys.
  - Fix: Support `get(key, default=None)` with an internal `_MISSING` sentinel and
    validate expiration inside `__contains__` under the lock.
"""


# =============================================================================
# 4. CLEAN FIXED REFERENCE IMPLEMENTATION
# =============================================================================

@dataclass(slots=True)
class _CacheEntry(Generic[V]):
    value: V
    expires_at: float


@dataclass(frozen=True, slots=True)
class CacheStats:
    hits: int
    misses: int
    evictions: int
    expirations: int
    size: int


class ThreadSafeLRUTTLCache(Generic[K, V]):
    """Thread-safe bounded LRU cache with monotonic TTL expiration.

    Time Complexity:
        - `get`: O(1)
        - `delete`: O(1)
        - `put`: O(1) amortized (O(n) worst-case only when sweeping expired entries
          at full capacity)
        - `purge_expired`: O(n)
    Space Complexity:
        - O(capacity)
    """

    def __init__(
        self,
        capacity: int,
        default_ttl: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity <= 0:
            raise ValueError(f"capacity must be a positive integer, got {capacity!r}")
        if default_ttl <= 0:
            raise ValueError(f"default_ttl must be > 0, got {default_ttl!r}")

        self._capacity = capacity
        self._default_ttl = float(default_ttl)
        self._clock = clock
        self._store: OrderedDict[K, _CacheEntry[V]] = OrderedDict()
        self._lock = threading.RLock()

        self._hits = 0
        self._misses = 0
        self._evictions = 0
        self._expirations = 0

    @property
    def capacity(self) -> int:
        return self._capacity

    def _purge_expired_locked(self, now: float) -> int:
        expired_keys = [
            key for key, entry in self._store.items() if now >= entry.expires_at
        ]
        for key in expired_keys:
            del self._store[key]
        self._expirations += len(expired_keys)
        return len(expired_keys)

    def get(self, key: K, default: object = None) -> V | object:
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self._misses += 1
                return default

            if self._clock() >= entry.expires_at:
                del self._store[key]
                self._expirations += 1
                self._misses += 1
                return default

            self._store.move_to_end(key)
            self._hits += 1
            return entry.value

    def put(self, key: K, value: V, ttl: float | None = None) -> None:
        effective_ttl = self._default_ttl if ttl is None else float(ttl)
        if effective_ttl <= 0:
            raise ValueError(f"ttl must be > 0, got {ttl!r}")

        with self._lock:
            now = self._clock()
            expires_at = now + effective_ttl

            if key in self._store:
                self._store[key] = _CacheEntry(value=value, expires_at=expires_at)
                self._store.move_to_end(key)
                return

            if len(self._store) >= self._capacity:
                self._purge_expired_locked(now)

            if len(self._store) >= self._capacity:
                self._store.popitem(last=False)
                self._evictions += 1

            self._store[key] = _CacheEntry(value=value, expires_at=expires_at)

    def delete(self, key: K) -> bool:
        with self._lock:
            return self._store.pop(key, None) is not None

    def purge_expired(self) -> int:
        with self._lock:
            return self._purge_expired_locked(self._clock())

    def stats(self) -> CacheStats:
        with self._lock:
            self._purge_expired_locked(self._clock())
            return CacheStats(
                hits=self._hits,
                misses=self._misses,
                evictions=self._evictions,
                expirations=self._expirations,
                size=len(self._store),
            )

    def __contains__(self, key: object) -> bool:
        with self._lock:
            entry = self._store.get(key)  # type: ignore[arg-type]
            if entry is None:
                return False
            if self._clock() >= entry.expires_at:
                del self._store[key]  # type: ignore[arg-type]
                self._expirations += 1
                return False
            return True

    def __len__(self) -> int:
        with self._lock:
            self._purge_expired_locked(self._clock())
            return len(self._store)


# =============================================================================
# 5. COMPREHENSIVE UNIT & CONCURRENCY TEST SUITE (14 TESTS)
# =============================================================================

class _FakeClock:
    """Deterministic monotonic clock for zero-flakiness TTL testing."""

    def __init__(self, start: float = 1000.0) -> None:
        self._now = start

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("Monotonic clock cannot move backwards")
        self._now += seconds


class TestLRUTTLCacheEvaluation(unittest.TestCase):
    def test_01_basic_put_get_and_lru_eviction(self) -> None:
        clock = _FakeClock()
        cache: ThreadSafeLRUTTLCache[str, int] = ThreadSafeLRUTTLCache(
            capacity=2, default_ttl=60.0, clock=clock
        )
        cache.put("a", 1)
        cache.put("b", 2)
        # Access "a" so "b" becomes LRU
        self.assertEqual(cache.get("a"), 1)
        cache.put("c", 3)

        self.assertEqual(cache.get("a"), 1)
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.get("c"), 3)

    def test_02_falsy_values_and_none_distinguished_from_miss(self) -> None:
        clock = _FakeClock()
        cache: ThreadSafeLRUTTLCache[str, object] = ThreadSafeLRUTTLCache(
            capacity=5, default_ttl=30.0, clock=clock
        )
        cache.put("none", None)
        cache.put("zero", 0)
        cache.put("false", False)
        cache.put("empty", "")

        self.assertIsNone(cache.get("none", default=_MISSING))
        self.assertEqual(cache.get("zero", default=_MISSING), 0)
        self.assertIs(cache.get("false", default=_MISSING), False)
        self.assertEqual(cache.get("empty", default=_MISSING), "")
        self.assertIs(cache.get("absent", default=_MISSING), _MISSING)

    def test_03_ttl_expiration_exact_boundary(self) -> None:
        clock = _FakeClock(start=100.0)
        cache: ThreadSafeLRUTTLCache[str, str] = ThreadSafeLRUTTLCache(
            capacity=3, default_ttl=10.0, clock=clock
        )
        cache.put("token", "xyz")

        clock.advance(9.999)
        self.assertEqual(cache.get("token"), "xyz")

        clock.advance(0.001)  # now == 110.0 == expires_at
        self.assertIs(cache.get("token", default=_MISSING), _MISSING)

    def test_04_update_existing_key_at_capacity_does_not_evict(self) -> None:
        clock = _FakeClock()
        cache: ThreadSafeLRUTTLCache[str, int] = ThreadSafeLRUTTLCache(
            capacity=2, default_ttl=60.0, clock=clock
        )
        cache.put("a", 1)
        cache.put("b", 2)
        # Updating "a" must NOT evict "b"
        cache.put("a", 10)

        self.assertEqual(len(cache), 2)
        self.assertEqual(cache.get("a"), 10)
        self.assertEqual(cache.get("b"), 2)

    def test_05_expired_entries_purged_before_evicting_live_keys(self) -> None:
        clock = _FakeClock()
        cache: ThreadSafeLRUTTLCache[str, str] = ThreadSafeLRUTTLCache(
            capacity=2, default_ttl=100.0, clock=clock
        )
        cache.put("live", "keep_me", ttl=100.0)
        cache.put("short", "expire_me", ttl=5.0)
        # Refresh "short" so "live" is technically older in LRU order
        self.assertEqual(cache.get("short"), "expire_me")

        # Advance past "short"'s TTL; "live" is still valid
        clock.advance(6.0)
        cache.put("new", "fresh", ttl=50.0)

        self.assertEqual(cache.get("live"), "keep_me")
        self.assertEqual(cache.get("new"), "fresh")
        self.assertIsNone(cache.get("short"))
        self.assertEqual(cache.stats().evictions, 0)

    def test_06_per_key_ttl_override_and_invalid_ttl_rejected(self) -> None:
        clock = _FakeClock()
        cache: ThreadSafeLRUTTLCache[str, int] = ThreadSafeLRUTTLCache(
            capacity=3, default_ttl=100.0, clock=clock
        )
        cache.put("fast", 1, ttl=2.0)
        cache.put("slow", 2)

        clock.advance(3.0)
        self.assertIsNone(cache.get("fast"))
        self.assertEqual(cache.get("slow"), 2)

        with self.assertRaises(ValueError):
            cache.put("bad_zero", 3, ttl=0)
        with self.assertRaises(ValueError):
            cache.put("bad_neg", 4, ttl=-5.0)

    def test_07_invalid_init_arguments_raise_value_error(self) -> None:
        for bad_cap in (0, -1, -100, True, False, 1.5):
            with self.assertRaises(ValueError):
                ThreadSafeLRUTTLCache(capacity=bad_cap, default_ttl=10.0)  # type: ignore[arg-type]

        for bad_ttl in (0, 0.0, -0.1, -10):
            with self.assertRaises(ValueError):
                ThreadSafeLRUTTLCache(capacity=10, default_ttl=bad_ttl)

    def test_08_contains_and_len_exclude_expired_entries(self) -> None:
        clock = _FakeClock()
        cache: ThreadSafeLRUTTLCache[str, int] = ThreadSafeLRUTTLCache(
            capacity=3, default_ttl=5.0, clock=clock
        )
        cache.put("k1", 1, ttl=5.0)
        cache.put("k2", 2, ttl=20.0)

        self.assertIn("k1", cache)
        self.assertEqual(len(cache), 2)

        clock.advance(5.0)
        self.assertNotIn("k1", cache)
        self.assertIn("k2", cache)
        self.assertEqual(len(cache), 1)

    def test_09_delete_existing_and_missing_key(self) -> None:
        clock = _FakeClock()
        cache: ThreadSafeLRUTTLCache[str, int] = ThreadSafeLRUTTLCache(
            capacity=3, default_ttl=10.0, clock=clock
        )
        cache.put("x", 42)
        self.assertTrue(cache.delete("x"))
        self.assertFalse(cache.delete("x"))
        self.assertFalse(cache.delete("never_existed"))
        self.assertEqual(len(cache), 0)

    def test_10_purge_expired_returns_removed_count(self) -> None:
        clock = _FakeClock()
        cache: ThreadSafeLRUTTLCache[str, int] = ThreadSafeLRUTTLCache(
            capacity=5, default_ttl=10.0, clock=clock
        )
        cache.put("a", 1, ttl=2.0)
        cache.put("b", 2, ttl=4.0)
        cache.put("c", 3, ttl=20.0)

        clock.advance(5.0)
        removed = cache.purge_expired()
        self.assertEqual(removed, 2)
        self.assertEqual(len(cache), 1)
        self.assertEqual(cache.get("c"), 3)

    def test_11_stats_tracking_accuracy(self) -> None:
        clock = _FakeClock()
        cache: ThreadSafeLRUTTLCache[str, int] = ThreadSafeLRUTTLCache(
            capacity=2, default_ttl=10.0, clock=clock
        )
        cache.put("a", 1)
        cache.put("b", 2)
        _ = cache.get("a")        # hit 1
        _ = cache.get("missing")  # miss 1
        cache.put("c", 3)         # evicts "b" (eviction 1)

        clock.advance(11.0)
        _ = cache.get("a")        # expired + miss 2

        st = cache.stats()        # purges "c" (expiration 2)
        self.assertEqual(st.hits, 1)
        self.assertEqual(st.misses, 2)
        self.assertEqual(st.evictions, 1)
        self.assertEqual(st.expirations, 2)
        self.assertEqual(st.size, 0)

    def test_12_high_concurrency_stress_no_race_or_capacity_violation(self) -> None:
        capacity = 16
        cache: ThreadSafeLRUTTLCache[int, int] = ThreadSafeLRUTTLCache(
            capacity=capacity, default_ttl=0.05
        )
        num_threads = 12
        iterations = 400
        barrier = threading.Barrier(num_threads)
        errors: list[Exception] = []

        def worker(tid: int) -> None:
            try:
                barrier.wait()
                for i in range(iterations):
                    key = (tid * 7 + i) % 32
                    op = i % 5
                    if op in (0, 1):
                        cache.put(key, i, ttl=0.05)
                    elif op == 2:
                        _ = cache.get(key)
                    elif op == 3:
                        _ = key in cache
                    else:
                        cache.delete(key)
                    if i % 50 == 0:
                        self.assertLessEqual(len(cache), capacity)
            except Exception as exc:  # pragma: no cover - captured for assertion
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(t,)) for t in range(num_threads)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [], f"Concurrency errors occurred: {errors}")
        self.assertLessEqual(len(cache), capacity)

    def test_13_reproduce_flawed_candidate_update_eviction_bug(self) -> None:
        """Verifies our review finding (Bug 3) on FlawedLRUTTLCache."""
        flawed = FlawedLRUTTLCache(capacity=2, default_ttl=60.0)
        flawed.put("a", 1)
        flawed.put("b", 2)
        # Updating existing MRU key "b" erroneously evicts live LRU key "a"
        flawed.put("b", 99)
        self.assertIsNone(flawed.get("a"), "Flawed candidate erroneously evicted live key 'a'")
        self.assertEqual(len(flawed), 1, "Flawed candidate should shrink cache size to 1")

    def test_14_reproduce_flawed_candidate_falsy_ttl_zero_bug(self) -> None:
        """Verifies our review finding (Bug 5c) on FlawedLRUTTLCache."""
        flawed = FlawedLRUTTLCache(capacity=2, default_ttl=60.0)
        # Should raise ValueError, but flawed candidate silently falls back to default_ttl
        flawed.put("k", "v", ttl=0)
        self.assertEqual(flawed.get("k"), "v", "Flawed candidate silently accepts ttl=0")


if __name__ == "__main__":
    unittest.main()
