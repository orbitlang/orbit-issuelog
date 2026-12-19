# list: bug report

**Component:** `orbit/orbiter/datatype/list.cpp` (List objects, type ops) · **ID prefix:** `LIST`
**PoCs:** [`poc/list/`](poc/list/) · **Last reviewed:** 2026-12-18
**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).

---

## LIST-002: `==` on cyclic or deeply nested containers overflows the native stack
**Severity:** High (crash, not catchable) · **Status:** OPEN · **Location:** `orbit/orbiter/datatype/list.cpp:128` (`ListEqual`), `orbit/orbiter/datatype/dict.cpp:120` (`DictEqual`), `orbit/orbiter/datatype/oops.cpp:435` (`Equal`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

`ListEqual` compares elements with `Equal`, which dispatches back to
`ListEqual` (or `DictEqual`) for a nested container. There is no depth limit
and no cycle check, so comparing two lists that contain themselves recurses
until the C stack overflows: the process dies with SIGSEGV, and `trap` cannot
catch it. The same happens with self-containing dicts and with lists nested
about 200000 deep. `tostr` detects cycles (through `RGuard`, see VM-032) but
also recurses natively and crashes the same way at about 100000 levels.

**PoC:** [`poc/list/list-002.orb`](poc/list/list-002.orb): `trap (a == b)`
on two self-containing lists, then on two self-containing dicts (confirmed
live: SIGSEGV on the first comparison).

**Fix:** guard the recursive comparisons as `tostr` does (track the pairs
being compared and treat a pair met again as equal, or raise a catchable
error), and bound the native recursion depth with a `RecursionError`
for both `Equal` and `tostr`.

---

## LIST-001: Two empty Lists are not always equal: `ListEqual` leaves its result unset
**Severity:** Medium (silent wrong result: `[] == []` is false now and then) · **Status:** FIXED (2026-12-15) · **Location:** `orbit/orbiter/datatype/list.cpp:135` (`ListEqual`)
**Found:** 2026-12-14 · orbit 82b6bd1 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** `ListEqual` now sets the result to true
after the element loop, as the other containers do, so two distinct Lists of
the same length whose elements are all equal (none, for two empty Lists)
compare equal. [`poc/list/list-001.orb`](poc/list/list-001.orb) passes.

<details><summary>Original report</summary>

`ListEqual` sets `out` when the two Lists are the same object, when either is
not a List, when the lengths differ, and from `Equal` on each pair of elements.
Two distinct Lists of the same length with no element reach the end of the loop
without any of these, and it returns `true` with `out` untouched: the caller
reads a `bool` it never set.

```orbit
[] == []        // false now and then: 10 of 300 in a loop, 1000 of 1000 in another
```

`TupleEqual`, `DictEqual` and `SetEqual` end with `out = true;` after their
loops; `ListEqual` lacks it.

**Found** while refactoring the call binder: checks comparing empty Lists
failed intermittently.

**PoC:** [`poc/list/list-001.orb`](poc/list/list-001.orb)
*(confirmed live: the two controls pass, 1000 of 1000 comparisons of empty
Lists are false)*.

**Fix (suggested):** `out = true;` after the loop, as the other containers do.

</details>

---
