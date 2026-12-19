# ir: bug report

**Component:** `orbit/liftoff/ir` (instruction.h, linearscan.cpp, irbuilder.cpp, builder.cpp) · **ID prefix:** `IR`
**PoCs:** [`poc/ir/`](poc/ir/) · **Last reviewed:** 2026-12-18
**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).

> Imported 2026-06-15 from `orbit/liftoff/ir/KNOWN_ISSUES.md` (ISSUE-001 → IR-001).

---

## IR-025: Spill slots are reserved uninitialized and the collector scans them
**Severity:** High (crash, reads stale memory) · **Status:** OPEN · **Location:** `orbit/liftoff/ir/intervalspiller.cpp:40` (`IntervalSpiller::Commit`), reader `orbit/orbiter/memory/gc.cpp:381` (`GC::ScanVMStack`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

`IntervalSpiller::Commit` reserves the spill slots of a function with an
`ALLOCA` flagged `AllocaFlags::DEFAULT`, which moves SP without clearing the
slots. `GC::ScanVMStack` treats every word below SP as a root and visits each
one that is tagged as an object. A collection that runs before a slot is first
written (a `gc.collect()`, or any allocation that triggers one) therefore
follows whatever the VM stack held there before: leftovers of an earlier frame,
or fresh heap memory, since `VMStack` does not zero what it allocates or grows.

On a stock run the stale words are usually zero and nothing happens. With
`MALLOC_PERTURB_=65` (fresh heap filled with `0xBE`) the release and debug
builds segfault, and under ASan/UBSan the collector reports "misaligned address
0xbebebebe..." in the trace. In the ASan build this makes the `ortest/gc/*`
suites fail.

**PoC:** [`poc/ir/ir-025.orb`](poc/ir/ir-025.orb): a module with a function,
a class and `gc.collect()` before its first spill (confirmed live: passes on a
stock run, SIGSEGV 3/3 with `MALLOC_PERTURB_=65`).

**Fix (suggested, verified by probe, then reverted):** reserve spill slots
with `AllocaFlags::ZERO_INIT`: no crash under `MALLOC_PERTURB_=65`. Zeroing
the memory `VMStack` allocates and grows would close the same hole for other
slots reserved without initialization.

---

## IR-024: A `yield` inside nested `try` blocks resumes with their contexts inverted: `finally` and `catch` blocks are skipped or taken out of order
**Severity:** High (cleanup skipped, a monitor held for good) · **Status:** FIXED (2026-12-02) · **Location:** `orbit/liftoff/ir/builder.cpp:334` (`CreateYield`), `orbit/liftoff/ir/builder.cpp:688` (`PutBlockReenter`)
**Found:** 2026-12-02 · orbit e190e04 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-027

**Fix verified (confirmed live).** After `YLD`, `CreateYield` enters the blocks
again starting from the outermost one, `try` and `sync` interleaved, in the
order they were first entered in, instead of walking the chain from the
innermost block out. The PoC passes.

<details><summary>Original report</summary>

```orbit
func gen() {
    try {
        try {
            yield 1
            return
        } finally {
            log.append("inner")
        }
    } finally {
        log.append("outer")      # never runs
    }
}
```

A `yield` leaves every `try` and `sync` block around it before `YLD` (`SYNC_EXIT`,
`TEND`) and enters them again after it, once the generator is resumed (`TBGIN`,
`SYNC_ENTER`). `CreateYield` enters them again walking `j_chain` from the innermost
block out, so the innermost `try` gets its context first and the outer one is
pushed on top of it: after the first `yield` the chain is inverted, the inner `try`
now enclosing the outer one. A `return` or a `break` through both runs only the
inner `finally`; a panic goes to the outer `try` first, skipping the inner
`finally`, and an inner `catch` loses to the outer one. With a `sync` between the
two `try`s, the return leaves the block without releasing it: the monitor stays
held and every other fiber blocks on it. The monitors of nested `sync` blocks are
taken again in the same order, innermost first, the reverse of the order they were
first taken in (read in the code; the PoC does not race another fiber on it). A
single `try` or `sync` is not affected.

**PoC:** [`poc/ir/ir-024-yield-in-nested-try.orb`](poc/ir/ir-024-yield-in-nested-try.orb)
*(confirmed live: 7 of 19 checks fail, 3 runs of 3)*.

</details>

---

## IR-023: A nested block inside a `sync` leaves the compiler on the wrong scope: the next block aborts the compile
**Severity:** High (valid source aborts the compiler) · **Status:** FIXED (2026-11-20) · **Location:** `orbit/liftoff/ir/irbuilder.cpp:1604` (`visitSyncBlock`)
**Found:** 2026-11-20 · orbit 26ee605 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-024

**Fix verified (confirmed live).** `visitSyncBlock` enters the scope the
parser gives the body, as `try` does for its blocks. The PoC passes its 12
checks, 3 runs of 3: an `if`, a loop, a `switch` or a `try` inside a `sync`,
followed by an `if`, a loop, or the catch or finally of a `try` around it;
nested `sync` blocks with branches; a generator yielding in a branch of the
body; a closure over a variable of the body. With the fix reverted each case
aborts the compile again.

<details><summary>Original report</summary>

```orbit
func f(x) {
    try {
        sync obj {
            if x {
                io.print("x")
            }
        }
    } catch {             # Assertion failed: (false), function Generate, file irbuilder.cpp
    }
}
```

The parser gives a `sync` block its own nested scope (`orbit-astdump --scopes`
shows it), but `visitSyncBlock` visits the body without entering it, unlike
`if`, loops, `switch` and `try`. A nested block inside the body calls
`EnterNestedScope` from the enclosing scope; it goes down to the innermost scope
covering the offset, through the `sync` one, and its `LeaveNestedScope` goes back
up one level only: the active scope is left on the `sync` block. The next block
entered from there is not inside it, `EnterNestedScope` fails and the
`SymbolTableException` stops on the `assert(false)` of `IRBuilder::Generate`.

Any branch or `try` inside the `sync` (an `if`, a loop, a `try`) followed by a
block outside it aborts: an `if` or loop after the `sync`, the catch or the
finally of a `try` around it. A `sync` whose body has no nested block compiles,
and so does one that is the last block of its function.

**PoC:** [`poc/ir/ir-023-scope-in-sync.orb`](poc/ir/ir-023-scope-in-sync.orb)
*(confirmed live: the compile aborts; each function alone, the two controls compile
and the five cases abort)*.

**Fix (suggested, verified by probe, then reverted):** enter the block's
scope around the body, as `try` does:

```cpp
        const auto cleanup_index = this->builder_.context->cleanup_entries_.size() - 1;

        if (!this->sym_t_->EnterNestedScope(binary->right->loc.start.offset))
            throw SymbolTableException();

        this->visit(binary->right);

        this->sym_t_->LeaveNestedScope();
```

</details>

---

## IR-022: A shift by a register count reads the count from the wrong register
**Severity:** High (silent wrong result) · **Status:** FIXED (2026-11-03) · **Location:** `orbit/liftoff/codegen.cpp:162` (`AND`/`OR`/`XOR`/`SHLR`/`SHRR`), `:188` (`MOV`/`MVN`/`NEG`/`NOT`)
**Found:** 2026-11-02 · orbit 97403c8 · environment not recorded · **Reproducibility:** always
**Related:** found while checking OBJ-005

**Fix verified (confirmed live).** `SHLR`/`SHRR` are emitted like
`AND`/`OR`/`XOR`, with the count's register in the field the VM reads. `4 << b`
and `20 >> b` with `b = 3` give 32 and 2, shifts through function parameters
are right, and a negative count raises RuntimeError in both directions, on
SMIs and heap Numbers alike. The broken `EMIT_DSF` macro is gone: its last
users, which have no flags, use `EMIT_DS`, which encodes the same word; unary
operators and register copies were checked live.

<details><summary>Original report</summary>

Every shift whose count is not a small literal gives a wrong result:

```orbit
a := 4
b := 3
a << b            # 64, not 32
20 >> b           # 0, not 2
func shl(x, n) { return x << n }
shl(1, 2)         # 2, not 4
shl(4, -1)        # no error; ObjectLShift refuses a negative count, but never sees it
a << 3            # 32: a literal count is right (SHLI)
```

The VM decodes `SHLR`/`SHRR` as `OPCODE | 4 DST | 4 SRC | 4 SHIFT_REG`
(`opcode.h`) and reads the count from `REG_N(FETCH_R_RSRC(instr))`, like
`AND`/`OR`/`XOR`. Codegen emits them with `EMIT_DSF` and the instruction's
`flags` (through a cast to `BinaryOpImmInstr`) in that field instead of the
count's register, and `EMIT_DSF` computes `((flags) << 12) & 0xF`, which is
always 0. So the count is always read from register 0, whatever it holds at
that point (a number gives a wrong shift, a function gives "operator '>>' not
supported between 'Number' and 'Function'"). The other `EMIT_DSF` user (`MOV`,
`MVN`, `NEG`, `NOT`) passes 0 and is not affected, but the macro is wrong for
any non-zero flags.

**PoC:** [`poc/ir/ir-022-shift-by-register.orb`](poc/ir/ir-022-shift-by-register.orb)
*(confirmed live: stops on the first variable shift with the "not supported"
error above)*.

**Fix (suggested, verified by probe, then reverted):** emit the
register form like the other three-register operators:

```cpp
case orbiter::OPCode::SHLR:
case orbiter::OPCode::SHRR:
    *(orbiter::MachineWord *) m_code = EMIT_DSS(instr->opcode,
                                                instr->assigned_reg,
                                                ((Instruction*)instr->operands[0].value)->assigned_reg,
                                                ((Instruction*)instr->operands[1].value)->assigned_reg);
    break;
```

`EMIT_DSF`'s mask
(`& 0xF` after the shift) should be fixed on its own (`& 0xF000`, or mask
before shifting).

</details>

---

## IR-021: A method called on an integer literal above 0xFFFF aborts the compiler
**Severity:** High (compile-time abort on valid source) · **Status:** FIXED (2026-11-02) · **Location:** `orbit/liftoff/ir/irbuilder.cpp:888` (`visitCallPrepend`)
**Found:** 2026-11-02 · orbit c7c37a6 · environment not recorded · **Reproducibility:** always
**Related:** found while working on NUM-002

**Fix verified (confirmed live).** The assertion that the receiver is a plain
instruction is gone: the Phi that ties the wide literal's `LDIMM` chunks is
pushed like any other value. Methods on `(65536)`, on a 40-bit literal and on
variables holding wide literals work, and no other assertion of this kind is
left in the IR builder.

<details><summary>Original report</summary>

```orbit
v := 100000
v.max(3)          # Assertion failed: (obj->type() == ObjectType::INSTRUCTION), function visitCallPrepend
(65536).abs()     # same
(65535).abs()     # fine
```

`Builder::LoadImmediate` loads a SMI that does not fit in 16 bits as a chain
of `LDIMM` chunks tied together by a Phi (a same-register constraint, not a
control-flow join), and returns the Phi. A method call reads its receiver
from the selector's first operand and asserts that it is a plain
instruction, so any method called on such a literal (directly, or through a
variable the IR forwards the literal from, at module level or in a function)
aborts the compiler. Passing the same value as an argument (`f(100000)`)
or using it in an expression (`v + 1`) works.

**PoC:** [`poc/ir/ir-021-method-on-wide-immediate.orb`](poc/ir/ir-021-method-on-wide-immediate.orb)
*(confirmed live: aborts at compile time)*.

**Fix (suggested, verified by probe, then reverted):** drop the
assertion; `StackPush` takes the Phi like any other value, and the `PUSH`
reads the register the chunks fill. Whether a Phi can reach
other places that assume an instruction (the same cast exists elsewhere in
`irbuilder.cpp`) was not audited.

</details>

---

## IR-020: A channel send used as a value compiles to code the VM cannot run
**Severity:** High (valid source per the grammar aborts the VM; release behavior not tried) · **Status:** OPEN · **Location:** `orbit/liftoff/ir/irbuilder.cpp:754` (`visitBinary`, `CHAN_SEND`), `orbit/liftoff/parser/parser.cpp:1760` (`ParseInfix`)
**Found:** 2026-11-02 · orbit c7c37a6 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-016

The grammar makes a send an expression (`channel_send_expr = expression,
"<-", expression;` in `expression`), and the parser builds it as an infix
node, but the IR builder emits `CHSND` with `CreateManip`, an instruction
that defines no result. A statement `ch <- v` is fine; a send whose value is
used is not:

```orbit
ch := Chan(capacity=2)
func f() {
    x := ch <- 1          # Assertion failed: (false), function eval, file vm.cpp
}
f()
```

The same abort comes from `ch <- r ? a : b`, at module level or in a
function, because `<-` binds tighter than the ternary: the AST is
`TERNARY(test: CHAN_SEND(ch, r), a, b)`, so `r` is sent and the send's
missing value is tested. That line reads naturally as "send `r ? a : b`",
which is what parenthesizing gives (`ch <- (r ? a : b)` works). The debug VM
stops on `assert(false)` in the `default:` case of the dispatch switch, an
opcode it does not know.

**PoC:** none yet: the behavior to encode depends on the decision below.
Reproducers above *(confirmed live: `x := ch <- 1` in a function,
`ch <- 1 ? 2 : 3` in a function and at module level)*.

**Fix (to decide, not tried):** either a send is a statement only (the parser
refuses it where a value is needed, and its right-hand side is parsed with the
lowest precedence, as an assignment's is, so `ch <- r ? a : b` sends the
ternary), or a send has a value (`CHSND` gets a destination register, e.g. nil
or `true`, and the precedence question stays). The grammar has to follow
either way.

---

## IR-019: A block in a `when` branch leaves the IR in the wrong scope
**Severity:** High (compile-time abort on valid source) · **Status:** FIXED (2026-10-27) · **Location:** `orbit/liftoff/parser/parser.cpp:1259` (`ParseBlock`, declarations only), `:1069` / `:1086` (`ParseWhenStatement`)
**Found:** 2026-10-27 · orbit 61382cb · environment not recorded · **Reproducibility:** always
**Related:** found while checking PARSE-019

**Fixed by restricting `when` (confirmed live).** As the maintainer decided, a
`when` branch holds declarations only (`var`, `let`, `:=`, `func`, `class`,
`trait`, `native`, `import`, decorators, `pub`, a nested `when`); any other
statement is refused with "Invalid statement in a 'when' branch". A
declaration opens no nested scope in the branch, so the abort cannot happen;
code with control flow goes in a function declared in the branch. The grammar
says the same (`when_block = "{", {module_declaration}, "}"`). The PoC,
rewritten as an error test, is refused with that message, and the new suites
`ortest/when/01_declarations.orb`, `02_no_control_flow.orb` and
`03_no_expressions.orb` pass.

<details><summary>Original report</summary>

An `if` in a `when` branch followed by another `if`, after the `when` or in
its `else`, aborts the compiler:

```orbit
when runtime.os != "" {
    if true { a = 1 }
}
if true { a += 10 }
```

```
Assertion failed: (false), function Generate, file irbuilder.cpp, line 2102.
```

`visitWhen` visits the branches without entering their scopes, which the
parser creates (`ParseWhenStatement`) and merges into the module's
(`LeaveMergeNestedScope`). For the inner `if`, `EnterNestedScope` walks from
the module down through the `when`'s scope to the `if`'s; the matching
`LeaveNestedScope` climbs one level, to the `when`'s scope, not to the module.
The next `if` lies outside that scope and is not found. An `if` alone in a
`when`, or any number of them followed by nothing that opens a scope, gets
through.

**PoC:** [`poc/ir/ir-019-block-in-when.orb`](poc/ir/ir-019-block-in-when.orb)
*(confirmed live: the compile aborts)*.

**Fix (suggested, verified by probe, then reverted):** enter and
leave the branch's scope around each branch, as `visitBranch` does for an
`if`: `EnterNestedScope(node->body->loc.start.offset)` /
`LeaveNestedScope()` around the body, and the same around an `else` block
(an `else when` recurses).

</details>

---

## IR-018: `continue` in a loop with a step skips the step, and the loop never ends
**Severity:** High (a hang on valid source) · **Status:** FIXED (2026-10-27) · **Location:** `orbit/liftoff/ir/irbuilder.cpp:1339` (`visitLoop`, the `init; cond; step` form)
**Found:** 2026-10-27 · orbit 61382cb · environment not recorded · **Reproducibility:** always
**Related:** found while checking IR-010

**Fix verified (confirmed live).** The step now lives in the block where
`continue` lands, and the first iteration jumps past it to the condition; a
labeled loop shares its label's block, so `continue outer` runs the outer
loop's step too. The PoC passes 5 of 5 and reports both loops stuck again with
the old code; also checked: a step calling a closure, a loop that never runs,
nested loops with plain and labeled `continue`, `continue` in a generator, and
the loop at module scope.

<details><summary>Original report</summary>

`continue` in a `loop init; cond; step` goes back to the condition without
running the step, so the loop variable never moves:

```orbit
loop i := 0; i < 3; i++ {
    if i == 1 { continue }    // i stays 1 forever
    r += i
}
```

`visitLoop` puts the condition in the loop's `begin` block and emits the step
after the body, in the same flow; `visitJump` sends a `continue` to
`GetJBlockBegin`, the condition. A labeled loop shares its label's `begin`
and `end` blocks (`JBlockTarget`'s constructor), so `continue outer` skips
the outer loop's step the same way. `break`, the `while`-style
`loop cond { }` and for-in loops are fine.

**PoC:** [`poc/ir/ir-018-continue-skips-step.orb`](poc/ir/ir-018-continue-skips-step.orb)
*(confirmed live: the three controls pass; the loop with a step and the
labeled one report STUCK, each loop giving up after 50 iterations instead of
hanging)*.

**Fix (suggested, verified by probe, then reverted):** put the step in the
`begin` block, where `continue` lands, and have the first iteration jump
past it:

```cpp
if (node->init != nullptr)
    this->visit(node->init);

auto *cond = this->builder_.CreateBasicBlock();
this->builder_.CreateJump(cond);                 // the first iteration skips the step

this->builder_.AppendBasicBlock(jb.begin);       // `continue` lands here, labeled or not
if (node->inc != nullptr)
    this->visit(node->inc);

this->builder_.AppendBasicBlock(cond);
// test, JF end, body, JMP begin as today
```

Labeled loops are covered with no change, since they share `begin`.

</details>

---

## IR-017: An `if` in a `switch` case aborts the compiler
**Severity:** High (compile-time abort on valid source) · **Status:** FIXED (2026-10-27) · **Location:** `orbit/liftoff/parser/parser.cpp:764` (`ParseSwitchCase`), `orbit/liftoff/ir/irbuilder.cpp:1584` (`visitSwitchBlock`)
**Found:** 2026-10-27 · orbit 61382cb · environment not recorded · **Reproducibility:** always
**Related:** found while checking IR-010

**Fix verified (confirmed live).** A case ends with its last statement (or
`fallthrough`), or with its colon when the body is empty, and its scope spans
the whole case from `case`/`default`, so it is never empty; the IR enters it
through the case's first token. An empty scope is not harmless: entering an
offset no child contains silently stays in the active scope and the matching
leave goes one level too far, so the PoC also covers an empty case and a
`fallthrough`. It passes 5 of 5.

<details><summary>Original report</summary>

An `if` anywhere in the body of a `case` or of the `default`, in a function
or at module scope, aborts the compile:

```orbit
switch v {
    case 1:
        if true { r = 1 }
}
```

```
Assertion failed: (false), function Generate, file irbuilder.cpp, line 2101.
```

`ParseSwitchCase` creates the case's scope at the first token after the
colon and closes it with `LeaveNestedScope(block->loc.end.offset)`, but
`block->loc.end` is never updated after the case's statements are read: it is
still the end of that first token. The case's scope covers that single token,
the `if`'s scope (its child) lies outside it, and `EnterNestedScope` cannot
reach it from the case's scope, so `visitBranch` throws
`SymbolTableException`. Plain statements in a case, a `for` in a case and an
`if` after the switch compile. It is the second point of PARSE-019 (the case's
`loc.end` is never updated), filed there as Info before its effect was known.

**PoC:** [`poc/ir/ir-017-if-in-switch-case.orb`](poc/ir/ir-017-if-in-switch-case.orb)
*(confirmed live: the compile aborts)*.

**Fix (suggested, verified by probe, then reverted):** set the end
of the case's block to the token that ends the case (the next `case`,
`default` or `}`) before closing its scope:

```cpp
block->loc.end = TKCUR_START;

this->sym_t_->LeaveNestedScope(block->loc.end.offset);
```

</details>

---

## IR-016: A value live across a `spawn` is not saved, and reads back as nil
**Severity:** High (silent nil; a SIGSEGV when the value is a channel) · **Status:** FIXED (2026-10-26) · **Location:** `orbit/liftoff/ir/ircontext.cpp:226` (`IRContext::CallerSaveSpiller`)
**Found:** 2026-10-26 · orbit 4d81d57 · environment not recorded · **Reproducibility:** always
**Related:** found while checking IR-014

**Fix verified (confirmed live).** `CallerSaveSpiller` counts `SPWN` among
the instructions that clobber the registers, next to `CALL`, `EXECSUB` and
`NTCALL`, since it binds its arguments like a call and sets `RR` to nil: a
value live across a spawn is saved before it and reloaded after. The PoC
passes 2 of 2; without the change it fails both, the second as a crash.
`DEFER` is left out: its VM handler does not write `RR`.

<details><summary>Original report</summary>

`spawn f()` is compiled as a call whose opcode is then changed to `SPWN`, and
the VM's `SPWN` binds the arguments like a call and sets `RR`, the result
register, to nil. The caller-save spiller does not know: it saves the
registers live across `CALL`, `EXECSUB` and `NTCALL`, not `SPWN`. A value the
allocator keeps in `RR` across the spawn, typically the result of the call
just before it, reads back as nil:

```orbit
v := id(41)
spawn noop()
v + 1             // NotImplementedError: '+' between 'nil' and 'Number'

ch := Chan(capacity=1)
spawn producer()
<- ch             // SIGSEGV: ChannelRecv on a null channel (asyncrwlock.cpp:86)
```

**PoC:** [`poc/ir/ir-016-value-live-across-spawn.orb`](poc/ir/ir-016-value-live-across-spawn.orb)
*(confirmed live: the call's result reads back as nil, then the receive
crashes)*.

**Fix (suggested, verified by probe, then reverted):** add `SPWN`
to the instructions `CallerSaveSpiller` treats as clobbering the registers.
Whether `DEFER`, built
the same way, needs it too is open: its VM handler does not write `RR`.

</details>

---

## IR-015: A generator that captures a variable is compiled as an ordinary function
**Severity:** High (wrong code; a SIGSEGV in the PoC) · **Status:** FIXED (2026-10-19) · **Location:** `orbit/liftoff/ir/irbuilder.cpp:1036` (`visitFunction`)
**Found:** 2026-10-19 · orbit 70cf97c · environment not recorded · **Reproducibility:** always
**Related:** found while checking SYM-002

**Fix verified (confirmed live).** The generator test checks the generator bit
instead of comparing the whole flag set. A generator that reads an enclosing
variable, one in the middle of a two-level capture and one nested in a method
reading `self` are compiled as generators again; the PoC passes 4 of 4. It
was the only equality comparison on `ScopeFlags` in `orbit/liftoff`.

<details><summary>Original report</summary>

`visitFunction` decides whether a function is a generator with an equality
test on its scope's flags:

```cpp
if (node->symbol->defining_scope->flags == ScopeFlags::GENERATOR)
    f_flags |= orbiter::LoadFuncFlags::GENERATOR;
```

`ScopeFlags` is a bit set. A generator that reads a variable of the function
around it also has `ScopeFlags::CLOSURE`, the equality fails, and the
generator is compiled as an ordinary function: its first `yield` returns the
value. `for x in gen()` then reports "'Number' object is not iterable", and
in the PoC's shape (the generator passed to a helper and iterated there) the
process crashes with SIGSEGV even under `trap`.

The one-level case predates the closure work, since `LookupInsert` always
flagged the reading scope `CLOSURE`. Since the SYM-002 partial fix every
function on the path of a capture is flagged, so a generator in the middle of
a two-level capture is hit as well. Generators nested in methods that read
`self` are hit too, `self` being a captured parameter.

**PoC:** [`poc/ir/ir-015-capturing-generator.orb`](poc/ir/ir-015-capturing-generator.orb)
*(confirmed live: the control passes, the first capturing generator crashes)*.

**Fix:** test the generator bit, not the whole flag set.

</details>

---

## IR-014: A captured variable read after a call returns the value stored before it
**Severity:** High (silent wrong result) · **Status:** FIXED (2026-10-26) · **Location:** `orbit/liftoff/ir/builder.cpp:16` (`MayRunOtherCode`), `:34` (`Builder::AddInstruction`), `:516` (`Builder::LoadFromOffset`)
**Found:** 2026-10-19 · orbit 106270d · environment not recorded · **Reproducibility:** always
**Related:** found while checking SYM-002

**Fix verified (confirmed live).** Both reuse mechanisms of the IR builder
now stop at the same set of instructions: those that run other code (`CALL`,
`NTCALL`, `EXECSUB`) and the synchronization points where other code runs
while the fiber waits (`YLD`, `AWAIT`, `CHRCV`, `CHSND`, `SYNC_ENTER`).
`LoadFromOffset` reuses nothing but the frame's own slots across them, and the
symbol-to-register cache is cleared whenever one is appended. `SPWN` is not
in the set: a variable written by another fiber without synchronization is a
race in the program. The PoC passes 11 of 11, covering closures (a counter, a
write two levels down, a read across a `yield`) and module variables (bumped
by calls, copied before a call, read after an `await` and after a channel
receive).

Known limit, by inspection: class hooks (`compare`, `equal`, `str`, `repr`,
`hash`) run Orbit code inside instructions outside the set (comparisons,
equality, hashing). A hook that changes a module variable the calling code
then reads is not covered; adding those instructions would drop the cache at
nearly every comparison.

<details><summary>Original report</summary>

`LoadFromOffset` walks the current basic block backwards looking for an
earlier access to the same slot. A matching **load** is reused only when no
call lies in between (the comment explains why: the callee may change the
slot). A matching **store** is forwarded unconditionally:

```cpp
if (last != nullptr && last->r_base == r_base && last->offset == offset && last->flags == flags)
    return (Instruction *) last->operands->value;   // no check of `call`
```

For a closure slot (`CLOSTR` then `CLOLDR`) the call in between is exactly how
a nested function changes the variable, so the function that declares it
keeps reading the value it stored itself:

```orbit
func counter() {
    var count = 0
    func tick() { count += 1 }
    tick()
    tick()
    tick()
    return count      // 0
}
```

The nested function does see the declaring function's writes, since it loads
from the closure.

Module variables have the same defect; it was hidden, not
absent. In module code a read is forwarded from a store across a call just
the same, and what made the probed cases come out right is the caller-save
spiller: a value live across a call whose next use is a `STGOFF` is reloaded
from that global slot (`intervalspiller.cpp:61`), which happens to give the
variable's current value. When the two differ, the module reads the wrong
one:

```orbit
func set_a() { a = 9 }

var a = 5
b := a
set_a()
io.print(a, b)    // 9 9, not 9 5
```

There is a second cache on top of `LoadFromOffset`: `IRContext::active_regs_`,
which `IRBuilder::LoadVariable` consults first and which maps a symbol to the
last load of it. It is cleared by a store to the symbol, a new basic block or
a new IR context, never by a call; closures are kept out of it
(`AddActiveVar`), module and global variables are not.

**PoC:** [`poc/ir/ir-014-closure-write-after-call.orb`](poc/ir/ir-014-closure-write-after-call.orb)
*(confirmed live: the control passes, the reads after a call fail, a write two
levels down included)*.

**Fix (suggested, verified by probe, then reverted):** two parts, both
needed, built on one predicate: an instruction after which other code may
have changed any variable except the frame's own slots. That is every
instruction that runs other code (`CALL`, `NTCALL`, `EXECSUB`) and every
synchronization point (`YLD`, `AWAIT`, `CHRCV`, `CHSND`, `SYNC_ENTER`): a
generator must see a captured variable changed across a `yield`, and
`x = await f` must see what `f` wrote.

1. In `LoadFromOffset`, reuse only frame slots (`SKLDR`) across such an
   instruction: a store or a load of a closure, module or global slot is
   never forwarded past it.
2. In `Builder::AddInstruction`, clear `IRContext::active_regs_` whenever such
   an instruction is appended. Part 1 alone is not enough: a module variable
   read after the first call lands in that cache and the next read reuses the
   stale register (`ortest/oop/02_inheritance_resolution.orb` and the IR-013
   PoC regress).

</details>

---

## IR-013: A subclass without an explicit `init` aborts the compiler
**Severity:** High (compile-time abort on valid source in a debug build; release not tried) · **Status:** FIXED (2026-10-16) · **Location:** `orbit/liftoff/ir/irbuilder.cpp:1065` (`visitFunction`, the synthesized `init` of a subclass)
**Found:** 2026-10-16 · orbit a03e649 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-011

**Fix verified (confirmed live).** The synthesized `super.init` call releases
its pushed receiver like every other detached call site. The PoC passes 6 of
6, and `ortest/oop/02_inheritance_resolution.orb` gained five checks for
subclasses without `init`, one and two levels deep, which abort the compile
again without the fix. A two-level chain of synthesized `init`s runs the base
`init` once per construction.

<details><summary>Original report</summary>

A class that extends another and declares no `init` gets a synthesized one,
which calls the superclass's:

```cpp
if (this->ct_active_->extends_type && ENUMBITMASK_ISTRUE(node->symbol->flags, SymbolFlags::SYNTHETIC)) {
    ...
    this->builder_.StackPush(self);

    auto *call = this->builder_.CreateCallDetached(orbiter::OPCode::CALL, s_init, 1, orbiter::CallMode::METHOD);

    this->builder_.AddInstruction(call);
}
```

`StackPush` counts the pushed receiver in the context's `stack_push_count`.
`CreateCall` would release it (`builder.cpp:147`), and every call site that
builds its call detached releases it by hand after `AddInstruction`
(`irbuilder.cpp:899`, `:916`, `:1400`). This one does not, so `LeaveContext`
finds the count at 1:
`Assertion failed: (this->context->stack_push_count ==0), function LeaveContext, file builder.cpp, line 709`.

Any subclass without an explicit `init` aborts the compile: `class D : P { }`,
or one with members of its own. A subclass that writes
`pub init() { super.init() }` is fine, which is why no suite noticed: every
subclass in `ortest/` and `issues/poc/` declares its `init`.

**PoC:** [`poc/ir/ir-013-subclass-without-init.orb`](poc/ir/ir-013-subclass-without-init.orb)
*(confirmed live: the assert fires at compile time)*.

**Fix (suggested, verified by probe, then reverted):** release the pushed receiver after
adding the call, like the other detached call sites:

```cpp
this->builder_.AddInstruction(call);

this->builder_.context->stack_push_count -= 1;
```

</details>

---

## IR-012: `self.prop` in a function nested in a method reads through a null owner type
**Severity:** High (SIGSEGV) · **Status:** FIXED (2026-10-20) · **Location:** `orbit/liftoff/ir/irbuilder.cpp:1456` (`visitSelector`, the `self` fast path) → `orbit/orbiter/vm.cpp:1747` (`TARGET_OP(LDOBJP)`, inline path)
**Found:** 2026-10-16 · orbit 33611ce · environment not recorded · **Reproducibility:** always
**Related:** blocked by SYM-001

**Fix verified (confirmed live).** A function now carries the class its code
was written in, whether it is a method or a function nested in one: `LDFUNC`
copies the running function's class into every function it creates (only the
class, not the METHOD flag, so a closure stored in a property still gets no
receiver). The class is held through the GC trace rather than by reference
count: a class and its methods point at each other, and counted references
would keep both alive forever. The inline `self.prop` load in a nested
function reads the right slots, and private members and `super` work inside
closures too. The PoC passes 6 of 6, including a check that collecting
closures created in a method leaves the class intact, and the new suite
`ortest/gc/02_function_owner.orb` guards the same.

<details><summary>Original report</summary>

`visitSelector` lowers `self.<member>` to an inline `LDOBJP` (the member's
slot offset, no name lookup) whenever a class is being built:

```cpp
if (obj_base->kind == scanner::TokenType::SELF
    && this->ct_active_ != nullptr
    && ((PhysInstruction *) this->ct_active_->tp_ptr)->opcode == orbiter::OPCode::MKCLZ) {
    const auto *sym = this->sym_t_->LookupMember(key->value);
    if (sym != nullptr && ENUMBITMASK_ISFALSE(sym->flags, SymbolFlags::CONST))
        return this->builder_.LoadObjectProp(base, sym->offset, false, false);
}
```

`ct_active_` is still the class inside a function nested in a method, so the
nested function gets the inline load too. At run time the inline path finds
the instance slots through the **running** function's class:

```cpp
auto *slot = O_SLOT(obj, this_func->shared->owner_type);
```

Only a function attached to the class has an `owner_type`; the nested
function's is null, and the load crashes (SIGSEGV at address `0x72`,
confirmed under lldb). Copying `self` into a local first (`me := self;
... me.v`) takes the generic path and works.

Blocked by SYM-001: `self` is a parameter, so capturing it crashes before the
property is read. The same inline path is what crashes a decorated method in
IR-011, where the method itself is never given its `owner_type`.

A constraint on the fix: whatever IR-011 does to make a decorator's result
callable as a method of the decorated class, the inline path must take the
slot layout from the class the code was written in, not from the class it ends
up installed in. In `ortest/decorators/04_decorator_objects.orb` the function
installed in `Handler` was written in `Server` and reads `self.call` on the
server: with `Handler` as the layout it would read the server's slots at
`Handler`'s offsets.

**PoC:** [`poc/ir/ir-012-self-prop-in-nested-func.orb`](poc/ir/ir-012-self-prop-in-nested-func.orb)
*(confirmed live once SYM-001 was fixed: the control passes, the first `self.v`
in a nested function crashes)*.

**Fix (suggested, not tried):** take the inline path only when the function
being compiled is the method, i.e. the IR context is the method's own and not
a function nested in it; elsewhere fall back to the named lookup. An
alternative is for the inline path to take the type from the object
(`O_GET_TYPE(obj)`) when the running function has no owner, at the cost of a
branch on the fast path.

</details>

---

## IR-011: A method whose decorator returns a wrapper cannot be called
**Severity:** High (SIGSEGV; a decorated method is unusable) · **Status:** FIXED (2026-10-27) · **Location:** `orbit/liftoff/ir/irbuilder.cpp:1018` (`visitDecorator`, `MKMETH`), `orbit/orbiter/vm.cpp:1777` (`TARGET_OP(MKMETH)`), `:1541` (`TARGET_OP(LDFUNC)`), `orbit/orbiter/orbcall.cpp:138` (`CheckReceiver`)
**Found:** 2026-10-16 · orbit 33611ce · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** A decorated method is callable like any
other method, with the receiver as its wrapper's first argument, following
the maintainer's decisions below:

- **The code class is lexical.** A function inherits the class of the function
  that creates it, and a method gets the class being built before its
  decorators run; `SETPROP` no longer assigns it, so it never rewrites a
  function shared with another class.
- **A decorator's result is installed by a new `MKMETH` instruction**, emitted
  for a method after its decorators: anything but an Orbit function (a value,
  a type, a native function, a callable instance) is installed as it is and
  gets no receiver; a method of this class or of a superclass, or one whose
  `self` is already bound, is installed as it is; a method of an unrelated
  class still waiting for its `self` is refused with a `TypeError`; anything
  else is cloned and promoted to a method, so a function shared elsewhere is
  never turned into one.
- **Receivers are checked in every call mode** (VM-012, VM-011), and a
  selector call always pushes its receiver.
- **Limits, decided:** no decorators in a trait, and `self` cannot name a
  parameter; both pinned by `ortest/decorators/05_traits.orb` and
  `06_self_parameter.orb`.

The PoC passes 3 of 3, and the acceptance suites
`ortest/decorators/02_methods.orb` and `04_decorator_objects.orb` pass with
the rest of `ortest/decorators/`. Configuration passed by name to a curried
decorator is VM-010.

<details><summary>Original report</summary>

A decorator on a method is lowered like one on a function: the method is
compiled as an anonymous function, the decorators are called on it, and the
result is stored in the class member with `SETPROP`. When the decorator returns
the method itself, nothing changes and the method works. When it returns a
wrapper, two things go wrong.

**The wrapper is not given the receiver.** It is a plain function, not a
method, and `PUSHIF` pushes the receiver only for a method (VM-008). So
`c.get()` calls a wrapper declared `w(me)` with no arguments; Orbit curries a
call with too few arguments, and `c.get()` returns a `Function` instead of
calling anything. That is the "not callable" symptom. A forwarding wrapper
(`w(...args)`) is called, but forwards no receiver, so the method it calls
curries in turn.

**The method is never attached to its class.** `SETPROP` sets
`shared->owner_type` only on the value it stores, and only when that value is
a method:

```cpp
if (O_IS_OBJECT(value)
    && O_IS_TYPE(value, InstanceType::FUNCTION)
    && ((Function *) value)->shared->IsMethod())
    ((Function *) value)->shared->owner_type = tp;
```

The wrapper is stored, so the decorated method keeps a null `owner_type`. When
the wrapper is given a receiver by hand (`Counter.get(c)`, or `h := Counter.get;
h(c)`) and calls the method, `self.v` takes the inline `LDOBJP` path, which
reads the slots through `owner_type`: SIGSEGV at address `0x72` (confirmed
under lldb). The same wrapper applied by hand to an undecorated method
(`wrap(P.get)(p)`) works, because that method was attached to `P` when the
class was built. A private member reached by name from the method would also be
refused, since the access check uses the same `owner_type` (by inspection,
`vm.cpp:465`).

How a decorated method should receive its receiver is a design choice, to be
discussed before fixing:

- bind any function stored as a class member when it is reached through an
  instance, the way Python binds plain functions;
- mark the decorator's result as a method when the decorated function was one
  (only possible when the result is a fresh `Function`, and it would rewrite
  a function the decorator may share);
- or bind the receiver as the decorator's first argument and leave the wrapper
  unbound.

Whichever is chosen, the decorated method also has to get its `owner_type`
from the class, not from whatever the decorator returns.

Found from a maintainer's report (decorated methods are not callable), while
building `ortest/decorators/02_methods.orb`.

**PoC:** [`poc/ir/ir-011-decorated-method.orb`](poc/ir/ir-011-decorated-method.orb)
*(confirmed live: the control passes, the call through an instance returns a
`Function`, the call with an explicit receiver crashes)*. Its wrappers copy the
decorated function into a local, so they do not depend on SYM-001.

**Acceptance criteria (maintainer):** two decorator shapes a framework needs,
in `ortest/decorators/04_decorator_objects.orb`: a method of another object
that returns an anonymous function closing over `self` and `f`, and one that
returns a curried private method of its own (`self.wrapper(f)`).

**Decisions (maintainer):**
- A decorator's result installed in a `func` member is callable as a method of
  that class: the receiver arrives as its first argument.
- A plain function returned by a decorator is **cloned** before it is
  promoted (a new `FuncShared`, the same code, closure and currying), so a
  function shared elsewhere is never turned into a method. A method of the
  class or of a superclass is installed as it is; a curried method whose
  receiver is already bound counts as a plain function.
- Access to private and protected members is **lexical**: it follows the class
  the code was written in, not the class a function ends up installed in.
  Functions nested in a method therefore see their class's private members.
- Consequently a function carries two types that `owner_type` conflates: the
  class its code belongs to (access checks, `super`, inline slot layout) and
  the receiver type it accepts as a method (`NormalizeMethod`).

</details>

---

## IR-010: Any block nested in a `catch` body aborts the compiler
**Severity:** High (compile-time abort on valid source; release: the `assert` is gone and `Generate` returns an empty handle) · **Status:** FIXED (2026-10-27) · **Location:** `orbit/liftoff/parser/parser.cpp:1238` (`ParseBlock`), `:840` (`ParseTryCatchFinally`)
**Found:** 2026-10-14 · orbit 9d17e10 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-004

**Fix verified (confirmed live).** Fixed at the root, in the parser (the first
point of PARSE-019): a block's location and scope now end with its `}`, so a
`try` block's scope stops before the `catch` keyword and the scopes nested in
the catch body are reachable. Every pair of adjacent blocks had the same
overlap, so the fix covers them all. In the same change the whole try
statement's location ends with its last catch or its `finally`. The PoC passes
4 of 4.

<details><summary>Original report</summary>

An `if` or a `for` inside a `catch` body is enough:

```orb
try {
    boom()
} catch e {
    if e.kind == @X { r = 1 }
}
```

```
Assertion failed: (false), function Generate, file irbuilder.cpp, line 2074.
```

It happens in a function and at module scope, with or without a name for the
error. The same blocks inside `try` and inside `finally` compile, and the same
catch body without the nested block compiles too, so the nested scope is the
whole trigger.

**Cause, confirmed under lldb.** `visitBranch` throws `SymbolTableException`
because `EnterNestedScope` cannot find the `if`'s scope (offset 61 in the
reproducer) from the active scope, and the active scope is `[11, 46)`: the
**try** block's, not the catch's. The catch body is entered with
`EnterNestedScope(catch_block->loc.start.offset)`, the offset of the `catch`
keyword (40), and the try block's scope reaches past it: `ParseBlock` closes a
scope with `LeaveNestedScope(TKCUR_END.offset)` after it has consumed the `}`,
so the range ends with the token *after* the block, which for a `try` is the
`catch` keyword itself. That is PARSE-019 ([parser.md](parser.md)), which was
filed as Info; this is the first observed consequence. The walk in `EnterNestedScope`
picks the first child that contains the offset, the try scope, and the catch
scope, where the `if`'s scope lives, is never entered. Symbols declared in the
catch body still resolve, because lookups fall back to the parent; only a
nested scope exposes it.

**PoC:** [`poc/ir/ir-010-block-in-catch.orb`](poc/ir/ir-010-block-in-catch.orb)
*(confirmed live: aborts the compiler; the same file with the nested blocks
flattened prints `ALL TESTS PASSED`)*.

**Fix (suggested, not tried):** end a block's scope at the `}` it consumed
rather than at the token after it (PARSE-019), which keeps sibling scopes from
overlapping. Fixing only the catch, by entering its scope through something
other than an offset that a neighbour may cover, would leave the overlap in
place for every other pair of adjacent blocks.

</details>

---

## IR-009: `BasicBlock::AddInstructionFirst` dereferenced a null head on an empty block
**Severity:** High (compile-time crash on valid source; release: null write) · **Status:** FIXED (2026-10-05) · **Location:** `orbit/liftoff/ir/basicblock.h:149` (`AddInstructionFirst`)
**Found:** 2026-07-13 · orbit 34be899 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-003 · same pattern as IR-002

**Fix verified (confirmed live).** `AddInstructionFirst` handles an empty
block as its two siblings do, and sets the block's tail when it had none. The
PoC compiles, and restoring the old line makes the new
`ortest/exceptions/01_abrupt_exit.orb` segfault.

<details><summary>Original report</summary>

```cpp
void AddInstructionFirst(Instruction *instr) noexcept {
    instr->basic_block = this;

    instr->next = this->instr.head;
    this->instr.head->prev = instr;   // <- null when the block is empty

    this->instr.head = instr;
    ...
}
```

`AllocStackSlots` calls it to place an `ALLOCA` at the top of the function's
entry block, and that block is still empty when the function's first statement
is a construct that needs stack slots. A `try` needs them for its
`ExceptionContext`, so nine lines are enough:

```orb
func m() {
    loop {
        try { } finally { }
        break
    }
    return 1
}
```

```
EXC_BAD_ACCESS (code=1, address=0x48)
BasicBlock::AddInstructionFirst(...) at basicblock.h:153
```

No jump, no panic and no abrupt exit are involved: the same source with a
single declaration before the loop compiles and runs, which is why this stayed
hidden. In a release build the assert-free path writes through the null pointer.

**Sibling of IR-002.**
Commit `de39847` ("fix(ir): handle edge cases for instruction insertion in
`BasicBlock`", 2026-07-13) added the `tail` update to `AddInstructionAfter` and
replaced `AddInstructionBefore`'s `assert(instr->prev != nullptr)` with a proper
`head` update. It left the third insertion helper untouched, and
`basicblock.h` was not modified again until this fix.

Found while validating `break`/`continue` out of a `try` (VM-003): the
reproducer that exposed it contains no jump at all, so it is unrelated to that
work beyond having been reached through it.

**PoC:** [`poc/ir/ir-009-addfirst-empty-block.orb`](poc/ir/ir-009-addfirst-empty-block.orb).

**Fix:** handle the empty block, setting the tail too, as the two sibling
helpers do.

</details>

---

## IR-008: `continue` out of a `try` block asserts at compile time
**Severity:** Medium (compile-time abort on valid source; release: returns nullptr into codegen) · **Status:** FIXED (2026-10-05) · **Location:** `orbit/liftoff/ir/jblock.cpp:94` (`FindLabeledBlock`)
**Found:** 2026-10-01 · orbit 848b39e · environment not recorded · **Reproducibility:** always
**Related:** same root cause as VM-003

**Fix verified (confirmed live with `ortest/exceptions/01_abrupt_exit.orb` and
the VM-003 PoC).** Same cause and same fix as VM-003: an unlabelled jump
target now resolves only to a loop, never to the `try` block in between, so the
block handed to `GetJBlockBegin` always has a beginning. This finding and
VM-003 were the two halves of one defect, seen through a rejecting assert and
through a tolerant lookup.

<details><summary>Original report</summary>

```orb
for var i in [1, 2, 3, 4, 5] {
    try {
        if i == 3 { continue }
    } catch e {
    }
}
```

```
Assertion failed: (false), function GetJBlockBegin, file jblock.cpp, line 72.
```

`irbuilder` walks the jblock chain looking for the loop to continue, and when it
crosses a `TCF` block it calls `GetJBlockBegin(b_target)`. That function only
answers for `LOOP`, `FOR_IN` and `LABEL`, and asserts on everything else; the
block it is handed here is not one of the three. In a release build the assert
is gone and the `nullptr` it returns flows into the emission of the `TSPA`
operand.

The `break` spelling of the same construct compiles and is wrong at runtime
instead: see VM-003 ([vm.md](vm.md)). **Not a regression** from the concurrent
`ExceptionContext` work: verified against both revisions, identical.

**PoC:** none filed; it aborts rather than producing output, and the six lines
above reproduce it directly *(confirmed live)*.

**Fix:** resolve the continue target from the loop block rather than from the
`TCF` block that interrupts the walk, so `GetJBlockBegin` is asked about a block
that has a beginning. Fix alongside VM-003, since the two are the two halves of
"leave a loop from inside a try".

</details>

---

## IR-007: A blank (`_`) used as a value asserts instead of reporting an error
**Severity:** Medium (debug: abort; release: null dereference) · **Status:** OPEN · **Location:** `orbit/liftoff/ir/irbuilder.cpp` (`visitIdentifier`)
**Found:** 2026-09-30 · orbit 0a5bf65 · environment not recorded · **Reproducibility:** always
**Related:** blocked by COMP-001

`_` is a discard: it names no storage, so it can only ever appear as the target
of a declaration or an assignment. Reading it is meaningless, and the parser
accepts it anyway, because `ParseIdentifier` builds a BLANK identifier without
knowing whether the caller wants a target or a value. The IR builder is where
that is caught, and today it catches it with an assert:

```cpp
Instruction *IRBuilder::visitIdentifier(const parser::Identifier *node) {
    if (node->kind != scanner::TokenType::IDENTIFIER) {
        assert(false); // TODO: exception here
    }
```

In a debug build the program aborts with no diagnostic beyond the assert text.
In a release build `NDEBUG` removes the assert, execution falls through, and
the `node->symbol` that follows is the `nullptr` the parser stored for a blank.

```orb
io.print(_)      // Assertion failed: (false), visitIdentifier
y := _           // same
_ + 1            // same
```

**Blocked by COMP-001 ([compiler.md](compiler.md)).** This is not a defect in the check, which
is in the right place and detects the right thing: the compiler has no way to
raise a diagnostic at all, which is what COMP-001 records. The assert is a
deliberate placeholder for the exception that belongs there. When the compiler
gains error propagation, this becomes a message along the lines of *"`_`
discards a value and cannot be read"*, with the offending location, and closes.

**PoC:** none filed; a PoC would assert-abort rather than produce output, and
the three lines above reproduce it directly *(confirmed live)*.

**Fix:** replace the assert with the compiler's error path once COMP-001 lands,
reporting the identifier's own `loc`. Note that the condition should name the
case it rejects (`node->kind == scanner::TokenType::BLANK`) rather than
excluding everything that is not `IDENTIFIER`: `ParseIdentifier` also sets
`SELF` and `SUPER` on nodes that reach this visitor legitimately.

---

## IR-006: The call-protocol registers (R10/R11/R12) are pinned on the value's producer, so two such values collide
**Severity:** High (silent miscompile + interpreter crash) · **Status:** FIXED (2026-07-24) · **Location:** `SetNargs`/`SetRest`/`SetKwargs` (`orbit/liftoff/ir/instruction.h:170-186`), fixed in `IRBuilder::CreateCall` (`orbit/liftoff/ir/irbuilder.cpp`)
**Found:** 2026-07-24 · orbit 908140a · environment not recorded · **Reproducibility:** always
**Related:** same pattern as IR-003

**Fix verified (confirmed live).** The pin is kept but its live range is
shortened: `IRBuilder::CreateCall` copies the value into the protocol register
right before the call instead of homing its producer there, so the pinned
interval spans only the copy and the call and cannot overlap another call's.
R10, R11 and R12 stay general-purpose in the allocator's pool; neither
LinearScan, the codegen nor the VM needed changing. The PoC passes its 12
checks, where it asserted before the fix. Call-mechanics coverage now lives in
`ortest/calls/`.

<details><summary>Original report</summary>

Named, rest and keyword arguments reach the callee through fixed registers
(`kCallNArgsReg = 10`, `kCallRestReg = 11`, `kCallKWArgsReg = 12`), read back by
`ArgumentBinder::Bind` from `regs.r10/r11/r12`.

`SetRest` (and its siblings) apply the pin to the **producing** instruction:

```cpp
void SetRest(Instruction *instr) const {
    instr->assigned_reg = kCallRestReg;   // the producer is homed in R11 for its whole life
    this->SetOperand(2, instr);
}
```

so the value stays homed in R11 for its entire live range rather than just
around the call. With two spread calls whose operands are live at the same time,
**both producers are homed to R11**: two overlapping intervals sharing one
register, the exact invariant violation of IR-003, only on R11 instead of RR.

`AllocateSpecificRegister` does handle pins on pool registers (it spills both and
keeps the longer-lived as owner-of-record, "*from interval.start onward the
register is shared scratch*"), but that only works when the uses are separated.
Two long, interleaved live ranges sharing a home register cannot both be correct:
the reloads overwrite each other.

```orb
func f(a, ...rest) { return tostr(a) + "|" + tostr(rest) }

x := [1, 2, 3]
y := [7, 8, 9]

f(x...)   # ok
f(y...)   # assertion, or silently receives the previous call's rest list
```

Two symptoms, depending on what the clobbered register held:

- **crash**: a container under construction lived in R11, the call wrote the
  rest list over it, and `ADDELEM` asserted on a non-object (`vm.cpp`, `assert(O_IS_OBJECT(obj))`);
- **silent miscompile**: a later call read a stale R11 and received the
  *previous* call's rest list (`h(args...)` returned `7,99|[8]` instead of `1,99|[2, 3, 4, 5]`).

Confirmed in the IR dump: both list literals were assigned `REG: 11`.

Found while testing the rest-argument paths of `ArgumentBinder`; no suite
covered argument passing at the time, so the gate was green with this bug live.

**PoC:** [`poc/ir/ir-006-spread-reg-collision.orb`](poc/ir/ir-006-spread-reg-collision.orb)
*(confirmed live: assertion)*.

**Fix:** keep the pin, but shorten its live range: copy the value into the
protocol register immediately before the call instead of homing the producer
there.

</details>

---

## IR-005: Instantiating a class three levels deep in an inheritance chain hangs
**Severity:** High (interpreter hang) · **Status:** FIXED (2026-07-22) · **Location:** `LoadFromObjectProp` SUPER branch (`orbit/orbiter/vm.cpp:779`)
**Found:** 2026-07-15 · orbit 9ebde6f · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** The `super` lookup starts from the class
that encloses the running method instead of the receiver's runtime type, so
each `init` in the chain reaches its own superclass's. The PoC terminates and
passes, and `ortest/oop/02_inheritance_resolution.orb` now exercises 3- and
4-level chains (fields and a `super.who()` method chain).

<details><summary>Original report</summary>

`A <- B` constructs fine; `A <- B <- C` makes `new C()` spin forever. The hang is
at **runtime**: compilation completes and statements before the construction run
and print normally.

```orb
class A  { pub init() { } }
class B : A { pub init() { super.init() } }
class C : B { pub init() { super.init() } }

new B()   # ok
new C()   # hangs
```

**Root cause (confirmed).** `super.m()` resolves the lookup base from the
*receiver's runtime type* (`GetTypeInfoFromObject(self)`, always the
most-derived class) rather than from the class that lexically defines the
running method. As the constructor chain runs, `self`'s type never changes, so
`super.init()` inside an inherited `init` resolves to that same `init` again:
`B.init` reached during `new C()` computes `super` off `C` and gets `B` again,
an unbounded recursion that grows the VMStack without limit (a sample shows
the thread permanently inside `VMStack::Grow`/`MemoryCopy`, not a C++ loop).
Two levels work only by coincidence: the top method's owner equals the
receiver type.

**Pre-existing**, and independent of IR-004: it reproduces identically with
the IR-004 fix reverted.

**PoC:** [`poc/ir/ir-005-three-level-chain-hang.orb`](poc/ir/ir-005-three-level-chain-hang.orb)
*(confirmed live: hangs)*.

**Fix:** in the SUPER branch of `LoadFromObjectProp`, start from the enclosing
class (`O_GET_TYPE(func->shared->owner_type)`).

</details>

---

## IR-004: A derived class resolves its own members through its superclass (wrong `init`, shadowed properties)
**Severity:** High (silent wrong behaviour) · **Status:** FIXED (2026-07-17) · **Location:** `orbit/orbiter/vm.cpp` (`LoadFromObjectProp`)
**Found:** 2026-07-17 · orbit 9ebde6f · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** Root cause found by the maintainer: the
`type_` field is overloaded. For a builtin type object it points at the
metatype, but for a user class it points at the superclass, and
`LoadFromObjectProp` resolved a type object through it first, so
`new Derived()` looked up `init` starting at `Base` and ran Base's constructor:
the derived constructor never ran at all. The metatype-first order is kept for
builtins (it keeps an instance method from being applied to a type object);
for a class type object, outside a `super` lookup, the class's own chain is now
searched first. It was not limited to constructors: any member read off a
derived class type object returned the superclass's version (`D.who == B.who`
was true with `who` overridden in `D`). The PoC passes.

<details><summary>Original report</summary>

The parser *requires* `super.init(...)` to be the first statement of a derived
class constructor (`parser.h:95`). Everything after it is then silently dead: the
constructor body simply does not run past that point. No error, no diagnostic.

Consequences, all silent:

- a derived class's own field defaults (`pub var b = 20`) stay `nil`;
- explicit assignments in the constructor (`self.c = 30`) are lost;
- any other constructor logic (side effects, validation) is skipped.

```orb
class Base    { pub var a = 10   pub init() { } }
class Derived : Base {
    pub var b = 20
    pub init() { super.init()   self.b = 99 }   # neither the default nor the assignment lands
}
new Derived().b   # -> nil (expected 99)
```

Storage and slot resolution are **not** at fault: the identical write from an
ordinary method works (`p.setd()` → `p.d == 7` in the PoC), and the inherited
field set by the super's constructor is correct.

**PoC:** [`poc/ir/ir-004-derived-ctor-body.orb`](poc/ir/ir-004-derived-ctor-body.orb)
*(confirmed live: 3 checks fail, the 2 controls pass)*.

</details>

---

## IR-003: Two call results live simultaneously collide in the return register R13
**Severity:** High (silent miscompile) · **Status:** FIXED (2026-07-17) · **Location:** `orbit/liftoff/ir/linearscan.cpp`, `orbit/liftoff/ir/intervalspiller.{h,cpp}`, `orbit/liftoff/ir/ircontext.cpp` (`CallerSaveSpiller`)
**Found:** 2026-07-16 · orbit 20fede6 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** The allocation pipeline was restructured
along the path the report suggested: a new caller-save pre-pass, between two
liveness computations, turns the save and reload of every interval that spans
a call into real IR, so after it no interval spans a call and each reload is a
fresh, unpinned value the allocator assigns normally: two call results never
share R13. The spill mechanism was extracted into `IntervalSpiller`. The
review also hardened `LinearScan`: on contention both sharers of a register
are spilled, and RR is no longer in the allocatable pool, so an ordinary value
can never receive it and collide with a pinned call result. The PoC passes,
and `ortest/regalloc/01..05` are green, including suite 04, which isolates
this bug (`two_call` = 16, `three_call` = 123), plus a targeted stress with the
pool exhausted.

<details><summary>Original report</summary>

Every `CALL` result is pinned to the return register R13 and *keeps* R13 as its
`assigned_reg`. When two call results are bound to locals and stay live together,
the allocator ends up with **two overlapping intervals both assigned R13**, a
violation of the core invariant that overlapping intervals never share a
register. Both are spilled across the intervening call and, at their shared use,
both reload into R13 back-to-back; the second reload overwrites the first.

Post-linearscan bytecode of `two_call` (`a := id(7); b := id(9); return a + b`):

```
CALL  R13        # a
...
CALL  R13        # b
SKLDR R13        # reload a into R13
SKLDR R13        # reload b into R13   <-- overwrites a
ADD   R0         # R0 = R13 + R13 = b + b
```

So `a + b` evaluates to `b + b` (7+9 → 18). The reload strategy
(`load->assigned_reg = instruction->assigned_reg`) faithfully reloads each value
into its own home register, which is correct *unless* two live values were given
the same home, which R13 pinning does.

**Scope.** Only triggers when two or more call results are **bound and kept
live** into a later op. Results consumed immediately (pushed as call args,
folded once) are fine, because they never co-reside in R13, so
`add(add(1,2), add(3,4))` and `sq(add(2,3))` are correct. `three_call`
(`a*100 + b*10 + c`) happens to pass because its arithmetic forces the results
out of R13.

**PoC:** [`poc/ir/ir-003-r13-crosscall.orb`](poc/ir/ir-003-r13-crosscall.orb)
*(confirmed live)*. Broader tiered coverage lives in `ortest/regalloc/*.orb`
(suite 04 isolates this; 01 to 03 and 05 stay green), run via `ortest/run.sh`.

**Fix (suggested).** Model the call result as an ordinary SSA value instead of
leaving it pinned to R13. The cleanest form is a dedicated pre-pass after
`ComputeLiveIntervals`: find calls, materialise the spill store and reload of
every interval that spans them as real IR, re-run `ComputeLiveIntervals`, then
allocate. That makes every reloaded value first-class, dissolves the R13
special case and removes the fragile mutate-IR-during-allocation coupling.
Since the VM clobbers all registers on a call (no callee-saved), spilling every
spanning value is optimal, not wasteful.

</details>

---

## IR-002: `trap new X()` asserts in `AddInstructionBefore` (compile-time crash)
**Severity:** High (silent wrong codegen, panics swallowed) · **Status:** FIXED (2026-07-13) · **Location:** `orbit/liftoff/ir/basicblock.h:126` (`AddInstructionBefore`), `basicblock.h:101` (`AddInstructionAfter`)
**Found:** 2026-07-06 · orbit 8027139 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** `AddInstructionBefore` updates the block's
head when it inserts before the first instruction, and `AddInstructionAfter`
symmetrically updates the tail. The real caller was not the trap guard: the
allocator spills the result of `new` and inserts its reload before its use,
the store-result of `trap`, which is the first instruction of the trap's
finally block. Just dropping the assertion would not do: the reload would stay
invisible to every forward walk of the block while still counted in its size,
so the trap handler offset would drift and panics would be swallowed. The PoC
covers value integrity on the success path and panic catching on the failure
path, under register pressure. The tail update fixes a symmetric latent flaw,
never reproduced.

Note for PoC writers: a bare property access used as a statement (`q.boom`)
is a pure value with no use and is removed by dead-code elimination, so it
never panics at run time. Use a call (`q.boom()`) to make a panic real.

<details><summary>Original report</summary>

**Reproducer (minimal, 1 line: crashes at compile time, no execution needed):**

```orb
trap new A()
```

Any variant crashes identically: `err := trap new Error(@x, "y")`,
parenthesized `trap (new ...)`, inside a function body, with any class.
`trap` on a plain call (`trap f()`) is fine; `new` without `trap` is fine.
The combination is what breaks: first observed via
`err := trap new Pattern("(unclosed")` in a regex test.

```
Assertion failed: (instr->prev != nullptr), function AddInstructionBefore,
file basicblock.h, line 131.
```

**PoC:** [`poc/ir/ir-002-trap-new.orb`](poc/ir/ir-002-trap-new.orb)
*(confirmed live: assertion at compile time)*.

</details>

---

## IR-001: Phi targets bypass live-range conflict detection in LinearScan
**Severity:** High (silent miscompile) · **Status:** FIXED (2026-06-15) · **Location:** `orbit/liftoff/ir/linearscan.cpp` (`LinearScan::Allocate`), `instruction.h` (`PhiInstr::AddTarget`/`SetRegister`), `irbuilder.cpp` (join sites)
**Found:** 2026-06-15 · orbit b179a56 · environment not recorded · **Reproducibility:** always

**Fix verified (regression suite `poc/ir/ir-001-phi-regalloc.orb`, confirmed live).**
Resolved with a variant of possible fix 1: a register-to-register `MOV` was
added to the VM, and at every control-flow join each Phi target is copied by a
`MOV` at the end of its branch, so the branch values get ordinary,
conflict-checked intervals and the register shared by the Phi is written only
right before the join. This also fixed two latent issues: a `CALL` used
directly as a Phi target had its pinned return register overwritten, and a Phi
whose value is discarded was never allocated. `Builder::LoadImmediate`'s
chain of `LDIMM` chunks intentionally keeps the direct target (a
same-register constraint, not a join).

<details><summary>Original report</summary>

**Symptoms**

When a function contains a ternary expression (or an `AND`/`OR` short-circuit)
whose two branches contain instructions that allocate registers, one of those
intermediate instructions may end up assigned to the **same** physical register
as the Phi targets. The result is that a value the codegen believes lives in
register R is silently overwritten by a sibling instruction also assigned R,
because the allocator never recorded a conflict.

Concretely observed: emitting `LDIMM 0` (slice start of `retval[:nbytes]`) inside
the `else` branch of a ternary clobbers the register that, after Phi propagation,
is supposed to hold the value coming out of the `then` branch of the same ternary.

**Root cause**

`PhiInstr::AddTarget(src)` marks each target with
`src->assigned_reg = kDoNotAllocateReg`:

```cpp
PhiInstr *AddTarget(Instruction *src) noexcept {
    assert(this->index<2);
    src->assigned_reg = kDoNotAllocateReg;   // <-- target made invisible to allocator
    this->SetOperand(this->index++, src);
    return this;
}
```

`LinearScan::Allocate` then **skips** any interval whose instruction has
`assigned_reg == kDoNotAllocateReg`:

```cpp
for (auto &interval : intervals) {
    if (interval.instr->assigned_reg == kDoNotAllocateReg)
        continue;
    ...
}
```

This means the target's live interval, `[target_offset, phi_offset]`, is never
represented in `active_`, so the register it will eventually receive from the
Phi is **not reserved** during that window.

When the Phi itself is finally processed at `phi_offset`, `SetRegister` is called
and propagates the chosen register back to every target:

```cpp
void SetRegister(const I16 reg) noexcept override {
    this->assigned_reg = reg;
    for (auto i = 0; i < this->index; i++)
        ((Instruction *) this->operands[i].value)->SetRegister(reg);
}
```

But by then, any interval whose lifetime fell strictly between `target_offset`
and `phi_offset` may have been allocated the **same** register, because at
allocation time it looked free.

In the observed case the offending intermediate is an `LDIMM 0` emitted by
`visitSubscript` (line 1319) for the implicit slice-start; any short-lived
instruction inside the same Phi-target window can trigger it.

**Why it surfaced**

A fix in `visitAssignment`/`visitUpdate` (removal of `RFindFirstInstruction`)
made the IR more correct: the LHS `LDOBJP` is converted to `STOBJP` while RHS
loads survive. Before the fix the RHS loads were partially mutilated, which
incidentally kept register pressure lower. With the corrected IR there are more
concurrent intervals, and one now reliably falls into the unguarded window
between a Phi target and the Phi itself.

**Possible fixes** (in order of invasiveness)

1. **(Simplest, correct)** Stop marking Phi targets as `kDoNotAllocateReg`. Let
   them be allocated normally and emit an explicit move from the target's
   register to the Phi's register at the end of each incoming edge. Textbook,
   always correct; costs one MOV per branch when coalescing fails.
2. **(Mid)** Replace `kDoNotAllocateReg` with a "register hint": allocate Phi
   targets as ordinary intervals but ask the allocator to try the same register
   for all targets and the Phi. On success no MOV; on failure fall back to #1.
3. **(Invasive)** Pre-allocate Phi registers up front via
   `AllocateSpecificRegister` per target before the linear sweep, using eviction
   to resolve conflicts, at the cost of less optimal register choice.

**Recommended path:** start with fix #1 (drop the mark, emit a MOV at the join);
layer fix #2 later as an optimization once move-coalescing exists.

</details>

---
