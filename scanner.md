# scanner: bug report

**Component:** `orbit/liftoff/scanner` (scanner.cpp, scanner.h, token.h) · **ID prefix:** `SCAN`
**PoCs:** [`poc/scanner/`](poc/scanner/) · **Last reviewed:** 2026-06-15
**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).

---

## SCAN-019: `\r` handling quirks
**Severity:** Info · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp` (`NextToken` `\r`/`\n`/`\\` cases)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built and confirmed live).** A `\r\n` pair is now a newline
like `\n`: runs of newlines of either kind collapse into a single
`END_OF_LINE`, and a line continuation accepts `\` followed by either. A lone
`\r` stays `INVALID_TK` by design. CRLF files compile, mixed blank-line runs
collapse, both kinds of continuation work, and a lone `\r` errors.

<details><summary>Original report</summary>

Lone `\r` was `INVALID_TK`; `\n` collapsed runs of newlines into one
`END_OF_LINE` while `\r\n\r\n` produced two tokens (parser inconsistency); line
continuation `\` + `\r\n` was rejected (only `\` + `\n` accepted).

</details>

---

## SCAN-018: `NextToken` frees the token buffer with the scanner's isolate
**Severity:** Info · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp` (`NextTokenInternal` cleanup)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built).** The cleanup frees the previous buffer with the
token's own isolate, the one that allocated it, and only then takes the
scanner's isolate. This matches `Token`'s destructor, so a token recycled
across scanners with different isolates is freed with the right allocator.

<details><summary>Original report</summary>

The cleanup used `this->isolate_`'s allocator and ignored `out_token->isolate`.
A token recycled across scanners with different isolates would be freed with the
wrong allocator.

</details>

---

## SCAN-017: `Token` move-assignment footguns
**Severity:** Info · **Status:** WONTFIX (2026-06-13) · **Location:** `token.h:318-329`
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Not a bug, by design (per author).** Move-assignment intentionally *moves*
the buffer to the recipient; the recipient owns it and frees it on destruction
(unless it is moved on again). If the buffer survives into the next
`NextToken`, it is freed explicitly there (now via the correct isolate, see
SCAN-018). This is the intended ownership protocol, not a leak.

(Possible future tweak under consideration by the author: have `NextToken` do a
`Clear()` rather than a `free`, pending a check that it doesn't disturb other
consumers, the parser in particular.)

<details><summary>Original report</summary>

`operator=(Token&&)` does not free the destination's existing `buffer` and does
not reset `other.type`; flagged as relying on call-site workarounds. Per the
author this is the intended move-ownership behavior, not a defect.

</details>

---

## SCAN-016: Successful `NextToken` can leave `status == END_OF_FILE`
**Severity:** Info · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp` (`NextToken` wrapper) + `scanner.h`
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built; an EOF-terminated token compiles).** The public
`NextToken` is now a thin wrapper around the tokenizing body that sets the
status to GOOD whenever a token is produced, so a lookahead past the last
character no longer leaves a misleading `END_OF_FILE` after a successful
token. The `END_OF_FILE` token itself is signalled by its `TokenType`, not by
`status`.

<details><summary>Original report</summary>

A tokenizer that ended by peeking past the last char (e.g. identifier at EOF)
set `status = END_OF_FILE` as a side effect while the call still returned
`true`. Any caller checking `status` instead of the return value got a false
error.

</details>

---

## SCAN-015: `DefaultPrompt`: 1-byte heap underread on NUL input
**Severity:** Low · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp:126`
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built).** The loop no longer reads the byte before the buffer
when `fgets` returns a line whose first byte is NUL: it reads again instead.
Embedded-NUL interactive lines are still degenerate, but they are now
rejected downstream by the SCAN-007 NUL check rather than causing UB here.

<details><summary>Original report</summary>

`cur += strlen(buf + cur)` then `while (*((buf + cur) - 1) != '\n')`. If
`fgets` read a line that *started* with a NUL byte, `strlen` was 0, `cur` stayed
0, and the loop condition read `buf[-1]` (heap underread).

</details>

---

## SCAN-014: `Scanner::Peek(advance=true)` advances source location at EOF
**Severity:** Low (cosmetic) · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp:992-993`
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (by inspection).** The location advances only on a real
character, never on EOF or NOMEM. Together with the SCAN-007 restructuring,
location tracking stays accurate at end of file.

<details><summary>Original report</summary>

```c
if (advance)
    this->loc.Advance(chr == '\n');
```

This ran even when `chr == -1` (EOF/NOMEM), so every `Next()` at EOF inflated
`column`/`offset`. Error locations at end-of-file drifted past the real end.

</details>

---

## SCAN-013: Lone `@` produces an empty ATOM token
**Severity:** Low · **Status:** FIXED (2026-06-13) · **Location:** `TokenizeAtom` (`scanner.cpp:311-315`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built and confirmed live).** `TokenizeAtom` raises
`INVALID_TK` when no atom character was collected: a lone `@` errors with
"invalid token", while `@atom` and the decorator `@[` are unaffected.

<details><summary>Original report</summary>

`TokenizeAtom` had no minimum-length requirement: `@` followed by anything
non-alphanumeric yielded `ATOM` with `length == 0`, `buffer == nullptr`.

</details>

---

## SCAN-012: `123abc` lexes as two tokens (no trailing-character check for decimals)
**Severity:** Low · **Status:** FIXED (2026-06-13) · **Location:** `TokenizeDecimal` (`scanner.cpp:466-470`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built and confirmed live).** `TokenizeDecimal` rejects a letter
right after the digits (other than the `u`/`U` suffix) with a new status,
`INVALID_NUMBER_LITERAL` ("invalid digit in number"). `123abc` now errors;
`123`, `123u` and `1.5` still compile.

<details><summary>Original report</summary>

Binary/octal/hex literals validated the character following the literal;
decimal did not. `123abc` → `NUMBER(123)` + `IDENTIFIER(abc)` with no error,
deferring a confusing diagnostic to the parser.

</details>

---

## SCAN-011: `ParseEscape`: lost NOMEM + garbage byte at EOF
**Severity:** Low · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp:195-199`
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified.** The failure of either write is now propagated, so an
allocation failure on the second `PutChar` reports NOMEM instead of silently
truncating the token.

Benign residual (part 2): an EOF right after a backslash still pushes a
transient `\` + `0xFF`, but it is always discarded: both callers then hit EOF
and error out (confirmed live: a string ending in `\` reports "unterminated
string"), and `Clear()` wipes the buffer next round.

<details><summary>Original report</summary>

```c
ok = this->sbuf_.PutChar('\\');
if (ok)
    this->sbuf_.PutChar((unsigned char) value);   // result discarded
```

1. The second `PutChar`'s failure was ignored → on allocation failure the
   token was silently truncated instead of reporting NOMEM.
2. If `Next()` returned -1 (EOF right after a backslash), the default branch
   stored `\` + `0xFF` before the enclosing tokenizer eventually errored out.

</details>

---

## SCAN-010: Raw strings (`r"..."`) still process escape sequences
**Severity:** Medium · **Status:** FIXED (2026-06-15) · **Location:** `scanner.cpp:634-639` (`TokenizeString`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (with a standalone scanner probe, exact output bytes).** A
string is raw (backslashes verbatim) when it has the `r` prefix or when it is
hash-delimited; everything else processes escapes. Normal strings process
every escape, plain byte strings every escape but `\u`/`\U`, and `r"..."`,
`r#"..."#` and `b#"..."#` keep backslashes verbatim. The hash count, not the
prefix letter, decides whether a hash form is raw: the prefix alone cannot
tell `b"..."` (escapes) from `b##"..."##` (raw). Byte strings must keep their
escapes: the stdlib relies on them (`io.print` ends lines with `b"\n"`), and
the grammar that describes them as raw (`grammar.ebnf:47`) is stale.

<details><summary>Original report</summary>

The `\\` escape handling ran regardless of whether the string was introduced
with the `r` prefix or hashes. `r"C:\temp\new"` interpreted `\t` and `\n`. Raw
strings should keep backslashes verbatim; byte and normal strings should not.

</details>

---

## SCAN-009: `ParseUnicode` is little-endian-only and violates strict aliasing
**Severity:** Medium (portability) · **Status:** OPEN · **Location:** `scanner.cpp:266`
**Found:** 2026-06-23 · orbit b179a56 · environment not recorded · **Reproducibility:** always

```c
const int len = orbiter::datatype::StringIntToUTF8(*((unsigned int *) sequence), buf);
```

Bytes are stored as `sequence[(width-1)-i] = byte` and then reinterpreted as a
`u32`: correct only on little-endian hosts; on big-endian every `\u`/`\U`
escape decodes to the wrong codepoint. The cast is also undefined behavior
(strict aliasing, alignment is fine only by luck of the stack layout).

**Fix:** build the value arithmetically: `value = (value << 8) | byte` inside
the read loop. (Same pattern exists in `stringbuilder.cpp:121`, see
`utf8-stringbuilder.md`.)

Note: surrogate codepoints (`\uD800`–`\uDFFF`) are not rejected here either;
`StringIntToUTF8` happily encodes them (see UTF8-004).

---

## SCAN-008: `sbuf_` not cleared on tokenize failure (stale bytes leak into next token)
**Severity:** Medium · **Status:** FIXED (2026-06-13) · **Location:** `NextToken` (`scanner.cpp:690`) + `sbuffer.cpp:99` (`StoreBuffer::Clear`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (by inspection; the REPL-only PoC cannot run in batch mode).**
A new `StoreBuffer::Clear()` discards partial content and keeps the allocated
capacity, and `NextToken` calls it first, so bytes left over from a failed
tokenization can no longer prefix the next token. Batch compilation stops at
the first scanner error, so the leak only showed in REPL error recovery.

<details><summary>Original report</summary>

The only thing that reset `StoreBuffer` was the ownership transfer in
`GetBuffer()`, which happens on *success*. Every failure path (e.g.
`TokenizeBinary` after consuming `1` of `0b12`) left the partial bytes in
`sbuf_`. If the caller kept scanning after an error (REPL error recovery), the
next token's buffer was prefixed with the stale bytes.

**PoC (REPL):** enter `0b12`, get error, enter `foo` → token buffer is `"1foo"`.

</details>

---

## SCAN-007: NUL byte in source silently truncates the input
**Severity:** Medium · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp:916-957` (`Scanner::Peek`) + `ibuffer.cpp:138` + `scanner.cpp:895`
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built and confirmed live).** Three coordinated changes:
`InputBuffer::Peek` returns -1 on exhaustion, so a real `0x00` byte is
distinguishable from the end of the buffer (the IBUF-002 fix); `Scanner::Peek`
raises the new `INVALID_NULLBYTE` status on a NUL byte; and `NextToken` emits
`END_OF_FILE` only on a real end of file, so the NUL error (and a latent NOMEM
read as EOF) is propagated. Leading, interior and trailing NUL bytes now all
raise "null-byte '\0' is not allowed in source code"; code after the former
truncation point is no longer dropped.

<details><summary>Original report</summary>

`InputBuffer::Peek` returned the raw byte; a `0x00` byte in the source was
indistinguishable from "buffer exhausted" (returned 0). `Scanner::Peek` treated
it as underflow → `END_OF_FILE`. Everything after the first NUL byte was
silently ignored, with no error.

Security angle: source smuggling: a file can carry code visible to humans /
other tools that the compiler silently never sees.

</details>

---

## SCAN-006: `/**/` (empty doc comment) lexes as unterminated comment
**Severity:** Medium · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp:794-806` (`NextToken`, case `'/'`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built and confirmed live).** The doc-comment branch looks one
character past the second `*`: for `/**/` it consumes the closing `/` and
emits a plain, empty `COMMENT`. `/**/` followed by code compiles; `/***/`,
`/*!*/`, real doc comments and block comments are unaffected. A plain
`COMMENT` is deliberate: an empty `/**/` carries no documentation, and the doc
path would feed an empty buffer to `GetDocString` (see PARSE-002).

<details><summary>Original report</summary>

For `/**/`: the scanner consumes `/`, `*`, then sees the second `*` and
consumes it as the doc-comment marker. `TokenizeComment` then reads `/` as
content (the closing `*` is already gone) and scans to EOF → error. Same
shape, `/*!*/` and `/***/`, work fine; only the exactly-empty doc comment
breaks.

</details>

---

## SCAN-005: Inline comment at EOF (no trailing newline) is a lexing error
**Severity:** Medium · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp:397-399` (`TokenizeComment`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built and confirmed live).** EOF now ends an inline comment
normally; the error is kept only for unterminated block comments. A file
ending in `# comment` without a trailing newline scans cleanly.

<details><summary>Original report</summary>

The loop exits with `peek <= 0` at EOF, and `if (peek <= 0) return false;`
treated that as an error even for inline comments, where EOF is a perfectly
valid terminator. A source file whose last line was `# comment` *without* a
final newline failed to scan (status `END_OF_FILE`).

</details>

---

## SCAN-004: `0x` / `0b` / `0o` with no digits produce empty number tokens
**Severity:** Medium · **Status:** FIXED (2026-06-13) · **Location:** `TokenizeBinary` / `TokenizeOctal` / `TokenizeHex` (`scanner.cpp:322, 463, 536`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built and confirmed live).** Each radix tokenizer rejects a
literal with no digits, with its own status: `0x`, `0b`, `0o` and `0xu` raise
the matching "invalid ... literal" error, while `0xFF`, `0b101`, `0o17` and
`0xFFu` still compile.

<details><summary>Original report</summary>

None of the radix tokenizers required at least one digit. `0x` followed by
EOF/space/newline yielded a `NUMBER_HEX` token with `buffer == nullptr`,
`length == 0`. Downstream conversion saw an empty literal (likely 0 or a crash
depending on the parser).

Also inconsistent: `0b2` errored (`isdigit` trailing check) but `0bf` lexed as
*empty binary number* + identifier `f`.

**PoC:** `let a = 0x` → accepted by the scanner.

</details>

---

## SCAN-003: Octal escapes decode incorrectly
**Severity:** High · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp:221-245` (`ParseOctEscape`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (built and confirmed live).** `ParseOctEscape` accumulates the
digits left to right, which is correct for one, two or three digits, and
range-checks the result with a new status, `INVALID_OCT_BYTE`: `\7`, `\50`,
`\100` and `\101` decode to 7, 40, 64 and 65, and `\400` to `\777` raise
"octal escape value out of range".

<details><summary>Original report</summary>

```c
for (int i = 0, mul = 0; i < 3; i++) {
    byte |= sequence[i] << (unsigned char) (mul * 3);
    if (sequence[i] != 0)
        mul++;
}
```

`mul` was only incremented for non-zero digits. That trick made short
sequences (`\5`) work, but corrupted any sequence with an interior or trailing
`0` digit because the positional weight collapsed:

- `\100` → 1 (expected 64, `'@'`)
- `\101` → 9 (expected 65, `'A'`)
- `\50` → 5 (expected 40, `'('`)

Related (Low): nothing rejects `\400` to `\777`, which overflow a byte.

**Fix:** accumulate left to right and range-check the result.

</details>

---

## SCAN-002: Empty inline comment swallows the newline and the next line
**Severity:** High · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp:377-380` (`TokenizeComment`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** The skip loop skips blanks only, so an
inline comment no longer consumes the trailing newline: `x := 1 #` followed by
`y := 2` parses both statements.

<details><summary>Original report</summary>

```c
for (int skip = this->Peek();
     isspace(skip) || (!inline_comment && skip == '\n');
     this->Next(), skip = this->Peek());
```

`isspace()` already matches `'\n'`, so the second clause is dead and inline
(`#`) comments also skip newlines at comment start. If an inline comment body
is empty or whitespace-only (`#` alone on a line, `#   \n`), the loop consumes
the line terminator and the *next line's code becomes the comment body*. No
`END_OF_LINE` token is emitted, so two statements get merged.

**PoC:**
```
x := 1 #
y := 2
```
`y := 2` is consumed as comment text.

</details>

---

## SCAN-001: String literals starting with `#` are mis-lexed
**Severity:** High · **Status:** FIXED (2026-06-13) · **Location:** `scanner.cpp:556-557` (`TokenizeString`)
**Found:** 2026-06-13 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** The opening hashes are counted only on the
raw and byte string path: `x := "#tag"` compiles instead of failing with
"unterminated string".

<details><summary>Original report</summary>

**Location (original):** `scanner.cpp:556` (`TokenizeString`)

The opening-hash counting loop runs unconditionally, even when the string is a
normal `"`-delimited string (`check_prefix == false`, called from `NextToken`
case `'"'`):

```c
// Count beginning hashes
for (; this->Peek() == '#'; this->Next(), hashes++);
```

For `"#hello"` the `#` *inside* the string is counted as a raw-string hash
(`hashes = 1`). When the closing `"` is found, `count (0) != hashes (1)`, so the
quote is re-embedded as content and scanning continues past the end of the
literal, swallowing the rest of the line/file until EOF (`unterminated string`)
or until a spurious `"#` match.

**PoC:** `let s = "#tag"` → scanner error / wrong tokenization.

</details>

---
