# decimal: bug report

**Component:** `orbit/orbiter/datatype/decimal.cpp` (Decimal objects, `long double` storage) · **ID prefix:** `DEC`
**PoCs:** none yet (DEC-001 needs a UBSan build, see below) · **Last reviewed:** 2026-12-18
**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).

---

## DEC-001: Decimal objects are allocated at 8-byte alignment but hold a `long double`
**Severity:** Medium (portability, undefined behavior) · **Status:** OPEN · **Location:** `orbit/orbiter/datatype/decimal.cpp:721` (`DecimalNew`), `orbit/orbiter/datatype/decimal.h:13` (`struct Decimal`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

`struct Decimal` stores its value as `DecimalUnderlying`, a `long double`,
which on x86-64 requires 16-byte alignment. `DecimalNew` allocates it with
`MakeObject<Decimal>`, which takes the block from a stratum pool whose blocks
are aligned only to `STRATUM_QUANTUM` (8). A Decimal is therefore not
guaranteed its alignment (UBSan flags every Decimal created by `/`), and the
store in `DecimalNew` and every later access are undefined behavior. x86-64 tolerates misaligned `long double`
loads and stores, so nothing visible happens there; a target or compiler that
relies on the alignment (aligned SSE moves, strict-alignment CPUs) can fault
or read garbage.

**PoC:** no `.orb` PoC, since a normal build shows nothing. With a UBSan build
(clang, `-fsanitize=undefined`), `x := 7 / 2` reports (confirmed live):
`decimal.cpp:724:18: runtime error: store to misaligned address ... for type
'DecimalUnderlying' (aka 'long double'), which requires 16 byte alignment`.

**Fix:** allocate types with an alignment above 8 at their natural alignment
(a 16-byte-aligned size class or a stratum flag), or store the value as
`double`, or copy it with `memcpy` through an unaligned buffer.

---
