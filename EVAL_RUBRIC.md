# AI Code Evaluation Rubric — Systems & Concurrency Tasks

**Benchmark Sample:** `EVAL-PY-042` (`ThreadSafeLRUTTLCache`)  
**Scoring Scale:** 0–4 per dimension (weighted to 100 pts)  
**Pass Threshold:** ≥ 80/100 with **no** Critical (P0) correctness or concurrency defects.

---

## 1. Scoring Dimensions

| Dimension | Weight | 4 — Production-Ready | 3 — Minor Gaps | 2 — Flawed / Risky | 1 — Broken | 0 — Non-Functional |
|---|---|---|---|---|---|---|
| **Correctness & Concurrency** | **40%** | All spec invariants hold under single- and multi-threaded execution; atomic lock boundaries; monotonic time. | Logic correct in single-thread; minor non-fatal race or observability inaccuracy. | Subtle TOCTOU race, clock-skew bug, or eviction-order defect under contention. | Core algorithm fails basic LRU/TTL contracts or deadlocks. | Crashes, syntax errors, or fails to implement spec. |
| **Edge Cases & Input Validation** | **25%** | Handles falsy values (`None`, `0`, `False`, `""`), boundary TTLs, capacity-full updates, expired-key buildup, and invalid args (`ValueError`). | Handles most edge cases; misses 1 minor boundary (e.g., `bool` passed as `int` capacity). | Silently swallows invalid inputs (`ttl=0` via `or`), leaks expired keys into capacity, or conflates `None` with miss. | Multiple unhandled edge cases causing silent corruption. | No validation or boundary handling. |
| **Time & Space Complexity** | **20%** | O(1) amortized `get`/`put`/`delete` via `OrderedDict` or hash+DLL; bounded O(`capacity`) memory; expired keys reclaimed before live eviction. | O(1) ops, but minor extra allocation or unnecessary O(n) scan on non-full `put`. | O(n) hot-path operations (`list.remove`) or unbounded memory leak from unpurged expired entries. | O(n²) or unbounded growth violating capacity cap. | Asymptotically unusable. |
| **Idiomatic Style & Testability** | **15%** | Clean type hints (`Generic[K, V]`), `@dataclass(slots=True)`, injectable clock for deterministic zero-sleep tests, clear docstrings & invariants. | Readable and typed, but hardcodes `time.monotonic` directly (forcing flaky `sleep` tests). | Untyped, unclear lock scope, magic values, or brittle API surface. | Poor naming, tangled state, untestable. | Unreadable / unmaintainable. |

---

## 2. Severity Classification for Defect Tagging

- **CRITICAL (P0 — Auto-Reject):** Data races / TOCTOU bugs, deadlocks, memory leaks violating bounds, non-monotonic clock usage in TTL/rate-limiter logic, or silent data corruption.
- **HIGH (P1 — Major Revision):** Eviction-order bugs (e.g., evicting live keys before expired keys, or evicting on update-at-capacity), broken `len()`/`__contains__` invariants.
- **MEDIUM (P2 — Minor Revision):** Missing `ValueError` validation on `<= 0` inputs, falsy-value ambiguity (`None` vs miss), missing per-key TTL overrides.
- **LOW (P3 — Polish):** Missing type annotations, suboptimal slot/memory overhead, minor docstring/naming improvements.

---

## 3. Worked Evaluation Scorecard (`python_eval_sample.py`)

| Dimension | Weight | `FlawedLRUTTLCache` (Candidate) | `ThreadSafeLRUTTLCache` (Reference) | Key Evidence |
|---|---:|---:|---:|---|
| **Correctness & Concurrency** | 40% | 1 / 4 (10 pts) | 4 / 4 (40 pts) | Candidate has P0 TOCTOU race in `get()` and uses wall-clock `time.time()`. Reference uses `RLock` + injectable `time.monotonic`. |
| **Edge Cases & Input Validation** | 25% | 1 / 4 (6.25 pts) | 4 / 4 (25 pts) | Candidate over-evicts on update-at-capacity, swallows `ttl=0`, leaks expired slots, and conflates `None` with miss. Reference passes all 14 edge/stress tests. |
| **Time & Space Complexity** | 20% | 2 / 4 (10 pts) | 4 / 4 (20 pts) | Candidate uses `OrderedDict` (O(1)) but fails to reclaim expired slots before evicting live entries. Reference is O(1) amortized with O(`capacity`) bound. |
| **Idiomatic Style & Testability** | 15% | 2 / 4 (7.5 pts) | 4 / 4 (15 pts) | Candidate lacks generics, sentinel defaults, and clock injection. Reference uses `Generic[K, V]`, `@dataclass(slots=True)`, and `_FakeClock` for deterministic tests. |
| **Total Score** | **100%** | **33.75 / 100 (REJECT)** | **100 / 100 (ACCEPT)** | **Verdict:** Candidate rejected due to 2 P0 + 2 P1 + 2 P2 defects. |

---

## 4. Verification Protocol

1. **Static Inspection:** Audit lock boundaries, clock source, falsy-branch logic (`or` vs `is None`), and eviction ordering before running tests.
2. **Deterministic Unit Suite:** Inject a fake monotonic clock to test exact expiration boundaries (`now < expires_at` vs `now >= expires_at`) with zero `time.sleep()` flakiness.
3. **Concurrency Stress Test:** Run barrier-synchronized multi-threaded workers exercising mixed `put`/`get`/`delete`/`__contains__`/`len` operations and assert zero exceptions and `len(cache) <= capacity`.
4. **Defect Reproduction:** Include explicit regression tests proving the candidate's reported bugs actually trigger (eliminating false-positive review comments).
