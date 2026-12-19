# ibuffer (InputBuffer): bug report

**Component:** `orbit/liftoff/scanner` (ibuffer.cpp, ibuffer.h) · **ID prefix:** `IBUF`
**PoCs:** [`poc/ibuffer/`](poc/ibuffer/) · **Last reviewed:** 2026-06-15
**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).

---

## IBUF-007: `last_line_` ring wrap reconstructs a garbled line for lines > 1 KiB
**Severity:** Low (diagnostics only) · **Status:** OPEN · **Location:** `ibuffer.cpp:112-129` + `GetCurrentLine` file branch
**Found:** 2026-06-23 · orbit b179a56 · environment not recorded · **Reproducibility:** always

When the current line exceeds `ll_size_` the wrap logic does
`if (ll_end_ == ll_size_) ll_end_ = ll_size_ / 2;`, an arbitrary halving that
drops a chunk of the line and leaves `ll_end_` pointing mid-data.
`GetCurrentLine` then stitches `[ll_end_, ll_size_) + [0, ll_cur_)` producing a
line with a silent gap / wrong prefix. Only affects error-message display for
very long lines, but the reconstruction is simply incorrect. Consider storing
an explicit "line truncated" flag instead.

---

## IBUF-006: `AppendInput`: unbounded growth + O(n²) realloc pattern
**Severity:** Low (REPL only) · **Status:** FIXED (2026-06-15) · **Location:** `ibuffer.cpp` (`AppendInput`)
**Found:** 2026-06-15 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (correctness probe `poc/ibuffer/ibuf-006.cpp`).** `AppendInput`
drops the consumed prefix before appending, so the buffer is reused instead
of growing every line (a REPL session is bounded by about its largest line),
and the capacity doubles instead of growing by each append's length, so n
appends are amortized O(n). The probe runs 2000 append and consume cycles and
checks byte integrity throughout; the memory bound itself is by inspection.

<details><summary>Original report</summary>

Consumed input (`b_cur_`) was never compacted, so a long REPL session grew the
buffer forever. Growth was also by exactly `length` per call, so n appends cost
O(n²) in realloc copies.

**Fix:** compact the consumed prefix and grow geometrically.

</details>

---

## IBUF-005: `b_length_` permanently shrinks after a short read
**Severity:** Low (perf) · **Status:** FIXED (2026-06-15) · **Location:** `ibuffer.cpp` (`ReadFile`) + `ibuffer.h`
**Found:** 2026-06-15 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (by inspection: mid-stream short reads are not reproducible on
demand; the file-mode PoCs exercise the new `ReadFile` without regression).**
The allocated capacity and the valid length are now separate fields:
`ReadFile` always asks for the full capacity, so a short read no longer
shrinks the buffer for the reads after it.

<details><summary>Original report</summary>

`b_length_ = read;` repurposed the *capacity* field as the data length. After
any short read (pipes, ttys, EINTR), every subsequent `fread` requested only the
shrunken size: a 4 KiB buffer could degrade to tiny reads for the rest of the
stream. Functionally correct, just wasteful; needed a separate capacity vs.
valid-length field.

</details>

---

## IBUF-004: Read errors reported as EOF; partial data discarded on error
**Severity:** Low · **Status:** FIXED (2026-06-15) · **Location:** `ibuffer.cpp:144-179` + `fd_error_` flag (`ibuffer.h:31`)
**Found:** 2026-06-15 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live with `poc/ibuffer/ibuf-004.cpp`).** A clean
EOF and a read error are now told apart, and bytes already read when an error
occurs are delivered first, the error being reported at the next underflow.
`ReadFile` returns distinct codes for out of memory and I/O error, and
`Scanner::Peek` maps the second to the new `IO_ERROR` status ("input/output
error while reading source") instead of NOMEM. Opening a directory as a file
makes `fread` fail: the scanner reports `IO_ERROR`, not EOF.

<details><summary>Original report</summary>

```c
if (ferror(fd) != 0 || read == 0 && feof(fd) != 0)
    return 0;
```

`ferror` → `return 0` = EOF: an I/O error was indistinguishable from a clean end
of file, and any bytes `fread` *did* return in that call were thrown away
(`b_length_`/`b_cur_` not updated).

</details>

---

## IBUF-003: `ReadFile` reports allocation failure as EOF
**Severity:** Low · **Status:** FIXED (2026-06-15) · **Location:** `ibuffer.cpp:147-156`
**Found:** 2026-06-15 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (by inspection: the OOM path cannot be triggered through normal
input).** Both allocation failures return the error code, so `Scanner::Peek`
reports NOMEM instead of a silent `END_OF_FILE`.

<details><summary>Original report</summary>

Both `alloc` failure paths did `return false;` in a function returning `int`,
i.e. `0`, which `Scanner::Peek` interpreted as `END_OF_FILE`. An OOM during the
first read surfaced as a silent empty file instead of `NOMEM`.

</details>

---

## IBUF-002: `Peek` cannot distinguish a NUL byte from buffer exhaustion
**Severity:** Medium · **Status:** FIXED (2026-06-13) · **Location:** `ibuffer.cpp:138`
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified.** `Peek` returns -1 on exhaustion instead of 0, so a real
`0x00` byte is distinguishable from the end of the buffer. The scanner uses
the distinction to reject NUL bytes explicitly: see SCAN-007 for the scanner
side and the live verification.

<details><summary>Original report</summary>

`Peek` returned `buffer_[b_cur_]` directly and used `0` as the "no data"
sentinel. A legitimate `0x00` byte in the source therefore looked like
exhaustion, and the scanner turned it into `END_OF_FILE`: everything after the
first NUL byte was silently dropped.

</details>

---

## IBUF-001: `GetCurrentLine`: OOB read + size_t underflow → huge memcpy
**Severity:** High (latent, no callers in tree today) · **Status:** OPEN · **Location:** `ibuffer.cpp:58-78`
**Found:** 2026-06-23 · orbit b179a56 · environment not recorded · **Reproducibility:** not reproduced

String-mode branch (`last_line_ == nullptr`):

```c
length = this->b_cur_ - this->ll_end_;
if (this->buffer_[this->ll_end_] == '\n')
    length--;
if (length == 0)
    return nullptr;
```

Two stacked problems:

1. **OOB read:** after consuming a trailing `'\n'`, `Peek(true)` sets
   `ll_end_ = b_cur_ + 1`, so once the newline is consumed `ll_end_ == b_cur_`,
   and if the newline was the last byte, `ll_end_ == b_length_`. The check
   `buffer_[ll_end_]` then reads one byte past the buffer, which in string
   mode is *caller-owned memory of exact length* (non-owned pointer ctor).
2. **Underflow:** when `length == 0` and `buffer_[ll_end_] == '\n'` (e.g. the
   character after a just-consumed newline is another newline, a blank line),
   `length--` underflows `size_t` to `SIZE_MAX`. The `length == 0` guard then
   passes, `*out_len` becomes -1, and `memcpy(line, ..., SIZE_MAX)` segfaults.

**PoC:** scan `"a\n\nb"`, consume through the first `\n`, call
`GetCurrentLine` → length underflow path.

**Fix:** guard the order: `if (length == 0) return nullptr;` *before* the
newline adjustment, and bound-check `ll_end_ < b_length_` before indexing.

---
