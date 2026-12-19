# symtable: bug report

**Component:** `orbit/liftoff` (symtable.h, symtable.cpp) · **ID prefix:** `SYM`
**PoCs:** [`poc/symtable/`](poc/symtable/) · **Last reviewed:** 2026-10-27
**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).

---

## SYM-004: A named scope's root starts at offset 0
**Severity:** Low (a range check that accepts too much; no wrong behavior observed) · **Status:** FIXED (2026-10-27) · **Location:** `orbit/liftoff/symtable.cpp:12` (`Scope::New`), `:489` (`DeclareSymbolScope`), `:707` (`SymbolTable::New`)
**Found:** 2026-10-27 · orbit 61382cb · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live with `tools/astdump --scopes`).** `Scope::New`
takes the offset where the scope starts and gives it to the root, so no scope
can be built without one: every named scope's root now starts at its
declaration (`function f` declared at 21 has its root at `[21, 208)`), and
`EnterNestedScope` refuses an offset that lies before the scope. `ortest` and
the PoC gate are unchanged, and every file under `stdlib/` compiles.

<details><summary>Original report</summary>

The scope of a function, method, class, trait or native function covers
`[0, end)` instead of `[declaration, end)`. `Scope::New` builds the root
`SubScope` with `offset{}`, and `DeclareSymbolScope` uses the offset it is
given only for the symbol, never for the new scope's root; `LeaveScope` sets
the end only. The module's scope starts at 0 rightly.

```
$ orbit-astdump --scopes file.orb
    f func/module @21
      function f, lines 5-16
        root [0, 208)          <- f starts at 21
```

The only reader of a root's start is `EnterNestedScope`
(`symtable.cpp:280`), which checks that the offset it is given falls in the
active scope before walking its children. With the root starting at 0, any
offset before the function's end passes, including one that lies before the
function: a wrong offset from the IR builder is then taken for the function's
own root instead of failing, which is how the scope bugs fixed on 2026-10-27
(IR-010, IR-017) stayed hidden. Nothing misbehaves today because the IR
enters a named scope by name (`EnterScope`), not by offset.

Found with `tools/astdump`, on its first run.

**PoC:** none at run time, since nothing misbehaves; `tools/astdump --scopes`
shows it on any file that declares a function or a class.

**Fix (suggested, verified by probe, then reverted):** set the root's
start where the scope's symbol is declared:

```cpp
// DeclareSymbolScope, after Scope::New
new_scope->back = this->scope;
new_scope->scope.offset.start = offset;
```

</details>

---

## SYM-003: A nested function reaches a name the enclosing function declares only later
**Severity:** High (silent wrong value, or a call to `nil`) · **Status:** FIXED (2026-10-19) · **Location:** `orbit/liftoff/symtable.cpp:121` (`ComputeLocalVarOffset`, the `UNKNOWN` branch)
**Found:** 2026-10-19 · orbit 70cf97c · environment not recorded · **Reproducibility:** always
**Related:** found while checking SYM-002

**Fix verified (confirmed live).** `ComputeLocalVarOffset` no longer aliases
an undeclared name to a declaration of an enclosing **function**: the name
falls through to `GLOBAL`, which finds a module name at run time or raises
`NameError`. Aliases to module declarations and to class and trait members are
kept, so module-level forward references still work. The PoC passes 6 of 6: a
sibling function and a local declared later, and a function declared later
used two levels down, now raise `NameError`, and a module name stays visible
when the enclosing function declares the same name only later.

A consequence to accept knowingly: two nested functions that call each other
cannot both be declared directly; one has to be declared as a variable first
(`var is_odd = nil`) and assigned after. At module level mutual recursion keeps
working.

<details><summary>Original report</summary>

The rule in Orbit's function scopes (user, 2026-10-19): a name is visible
only after its declaration. A name used before it is declared is looked up in
the enclosing scopes, out to the module; if it is nowhere, it is an error.
Modules are the exception by nature: their names are keys looked up at run
time, so a forward reference at module level works, and is expected to.

Inside functions the rule is broken. When a nested function uses a name that
the enclosing function declares **later**, the name is not declared yet at
the point of use, so `LookupInsert` makes it an `UNKNOWN` symbol of the nested
scope. `ComputeLocalVarOffset` then resolves it anyway:

```cpp
if (symbol->type == SymbolType::UNKNOWN) {
    if (scope->type != ScopeType::MODULE) {
        auto *tmp = LookupInEnclosing(symbol->name, scope);
        if (tmp != nullptr) {
            symbol->alias = tmp;   // also for a later declaration in a function
            continue;
        }
    }
    symbol->location = StorageLocation::GLOBAL;
}
```

`LookupInEnclosing` finds the later declaration, and the alias makes the
nested function use it. Nothing turns it into a capture either, so the
declaration stays a stack local of the enclosing function and the nested
function reads **its own** frame at that slot:

- a sibling declared later is called as `nil` (`TypeError`: "invalid call to
  a non-callable object('nil')");
- a local declared later reads whatever the nested frame holds (`34` in the
  PoC).

A name declared nowhere already behaves as the rule wants: it falls through to
`GLOBAL` and raises `NameError: name '...' is not defined` at run time.

Found while verifying SYM-002: its "function declared after the one that
captures it" check failed for this reason. Present before the closure work
(reproduced on `33611ce`).

**PoC:** [`poc/symtable/sym-003.orb`](poc/symtable/sym-003.orb)
*(confirmed live: the controls pass; the three later declarations give a
`TypeError` or a wrong value instead of `NameError`)*. It also pins down that a
module name stays visible when the enclosing function declares the same name
only later.

**Fix:** do not alias an undeclared name to a later declaration of an
enclosing function; let it fall through to `GLOBAL`.

</details>

---

## SYM-002: A variable captured two levels down reaches the innermost function through an unset closure
**Severity:** High (SIGSEGV on a nested closure) · **Status:** FIXED (2026-10-19) · **Location:** `orbit/liftoff/symtable.cpp:626` (`LookupInsert`), `orbit/liftoff/symtable.cpp` (`ComputeClosureDepth`), `orbit/orbiter/datatype/closure.cpp` (`ClosureGet`, `ClosureSet`), `orbit/orbiter/vm.cpp` (`CLONEW`, `CLOLDR`, `CLOSTR`)
**Found:** 2026-10-19 · orbit 106270d · environment not recorded · **Reproducibility:** always
**Related:** found while checking IR-012

**Fix verified (confirmed live).** Closures are now linked: each one keeps the
closure of the function around it, and a captured variable is addressed by
(depth, index). Every function scope between the reader and the declaring
function is flagged, so each of them hands a closure down; each function
numbers only its own captured variables; `CLOLDR` and `CLOSTR` carry the depth
in their four reserved bits, and `ClosureGet`/`ClosureSet` follow the parent
links. A depth above 15 stops on an assertion instead of wrapping silently; a
proper compile error waits for the compiler to be able to report one.

The PoC passes 9 of 9: two- and three-level captures of a local, a parameter
and `self`, one value from each of two levels, a middle function called twice
whose values each closure must keep, and a recursive middle function. A flat
closure shared through the levels would give every call of a middle function
the same slot, which is why the layout is linked. Two checks moved to the
defects they belong to: SYM-003 (a function declared after the one that
captures it) and IR-014 (a write two levels down).

<details><summary>Original report</summary>

When a nested function reads a variable of an enclosing function,
`LookupInsert` marks the variable `CLOSURE` and flags the scope that reads it:

```cpp
sym->location = StorageLocation::CLOSURE;
this->scope->flags |= ScopeFlags::CLOSURE;
```

Only that scope. When the variable lives two or more levels up, the functions
in between are not flagged, so none of them loads its closure into its frame
(`LoadClosureObject`, done only for a `CLOSURE` scope). The innermost function
is still built with the `CLOSURE` flag, and `LDFUNC` reads the middle
function's closure slot, which was never set: the innermost function gets no
usable closure and its first read crashes (SIGSEGV).

```orbit
func outer() {
    n := 5
    func mid() {
        func inner() { return n }   // mid never reads n itself
        return inner()
    }
    return mid()
}
```

A captured local, a parameter and `self` all crash the same way. A middle
function that copies the value into a local of its own (`m := n`) works.

Not related to SYM-001, which was about one level, and present before it.
Found while checking that functions nested in a method inherit the
method's class: a closure two levels inside a method crashed for this reason.

**PoC:** [`poc/symtable/sym-002.orb`](poc/symtable/sym-002.orb)
*(confirmed live on HEAD: the control passes, the first two-level capture
crashes)*.

**Fix:** flag every function between the reader and the declaring function,
so each of them loads and passes on a closure.

</details>

---

## SYM-001: A parameter captured by a nested function gets no closure slot
**Severity:** High (SIGSEGV on a basic closure; every wrapping decorator hits it) · **Status:** FIXED (2026-10-16) · **Location:** `orbit/liftoff/symtable.cpp:109` (`ComputeLocalVarOffset`, the `PARAMETER` branch)
**Found:** 2026-10-16 · orbit 33611ce · environment not recorded · **Reproducibility:** always
**Related:** found while checking IR-011

**Fix verified (confirmed live).** A captured parameter now gets both numbers,
the way `LoadParameter` expects them: its parameter index and its closure
index. The enclosing function creates its closure and the nested function
reads the captured value from it. The PoC passes 7 of 7 and
`ortest/decorators/01_functions.orb` 13 of 13; the deepest recursion is
unchanged. A closure that reads `self.prop` still crashed: that was IR-012,
which this fix unblocked.

<details><summary>Original report</summary>

When a nested function reads a parameter of the function around it,
`LookupInsert` marks the parameter `StorageLocation::CLOSURE` and the nested
scope `ScopeFlags::CLOSURE`. The slots are laid out afterwards, and
`ComputeLocalVarOffset` handles parameters before it looks at the storage
location:

```cpp
if (symbol->type == SymbolType::PARAMETER) {
    symbol->offset = scope->parameter_count++;

    continue;
}
...
case StorageLocation::CLOSURE:
    symbol->offset = scope->closure_count++;
    symbol->stack_offset = scope->stack_count++;
```

A captured parameter therefore never counts towards `closure_count`. Then:

- the enclosing function sees `ShouldCreateClosure() == false`, so it emits
  no `CLONEW` and reserves no slot for the closure object;
- `CaptureParametersIntoClosure` still finds the parameter marked
  `CLOSURE` and stores it, at a closure offset that was never assigned;
- the nested function is built by `LDFUNC` with the `CLOSURE` flag, which
  reads the enclosing frame's closure slot, here past the end of the frame
  and zero: the function gets a null closure;
- its first read of the captured value, `CLOLDR`, calls
  `ClosureGet(nullptr, …)`: SIGSEGV (`closure.cpp:43`, lock at address
  `0x18`; confirmed under lldb).

A captured **local** variable takes the `CLOSURE` case and works, as does
copying the parameter into a local first (`n := p`). `self` is a parameter, so
a closure in a method that uses `self` crashes too.

This is what makes decorators look broken on plain functions: any decorator
that returns a wrapper around its argument (`func deco(f) { func w(x) {
return f(x) } return w }`) captures the parameter `f`.

Found while building the decorator suites (`ortest/decorators/`) for
IR-011. No suite exercised a captured parameter before.

**PoC:** [`poc/symtable/sym-001.orb`](poc/symtable/sym-001.orb)
*(confirmed live: crashes at the first captured parameter; the captured local
passes)*.

**Fix (suggested, verified by probe, then reverted):** give a captured parameter both
numbers, the way `LoadParameter` already expects (`stack_offset` as the
parameter index, `offset` as the closure index):

```cpp
if (symbol->type == SymbolType::PARAMETER) {
    if (symbol->location == StorageLocation::CLOSURE) {
        symbol->stack_offset = scope->parameter_count++;
        symbol->offset = scope->closure_count++;
    } else
        symbol->offset = scope->parameter_count++;

    continue;
}
```

</details>

---
