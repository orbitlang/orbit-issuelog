# ctbuilder: bug report

**Component:** `orbit/orbiter/datatype/ctbuilder.cpp` (class type construction, instance blueprint, magic-method hook dispatch) · **ID prefix:** `CTB`
**PoCs:** [`poc/ctbuilder/`](poc/ctbuilder/) · **Last reviewed:** 2026-07-17
**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).

---

## CTB-001: Hook dispatchers crash and misname when the receiver is a type object
**Severity:** High (segfault) · **Status:** FIXED (2026-07-17) · **Location:** `orbit/orbiter/datatype/ctbuilder.cpp` (`ClassToString`, `ClassToRepr`, `ClassEqual`, `ClassCompare`, `ClassHash`)
**Found:** 2026-07-17 · orbit 9ebde6f · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** The five dispatchers now tell an instance
from a type object before they read the blueprint: a type object names itself
and runs no instance hook, so `equal`, `compare`, `hash`, `to_string` and
`to_repr` fall back to identity, "not comparable", the identity hash and the
`<TypeName at 0xADDR>` form. `ortest/oop/04_type_object_receiver.orb` passes
its 10 checks, and the PoC passes.

<details><summary>Original report</summary>

`ops.compare`, `ops.to_string` and `ops.to_repr` are installed on *every* class by
`ClassTypeNew`, and a **type object** resolves its ops through its **superclass**.
So `SomeDerivedClass.tostr()` reaches `ClassToString` with the type object, not
an instance, as receiver. Both assumptions the dispatchers make are wrong there:

```cpp
const auto *type  = O_GET_TYPE(self);                    // superclass, not the type itself
const auto *cache = (ClassBlueprint *) type->aux.data;   // null until first instantiation
if (cache->str != nullptr)                               // <-- null deref
```

Two defects, one root:

1. **Segfault.** The blueprint is built lazily by `InitObjectBlueprint`, called
   from `ClassNew`. A class that was never constructed has `aux.data == nullptr`,
   so the dereference crashes. Minimal reproducer, no hooks needed, just a
   subclass whose parent was never instantiated:
   ```orb
   class Base { pub init() { } }
   class D : Base { pub init() { super.init() } }
   D.tostr()      # SIGSEGV
   ```
   Instantiating `Base` first makes it disappear, which confirms the lazy cache
   as the cause.
2. **Wrong name.** Because `type` is the superclass, the fallback prints the
   parent's name: `D.tostr()` gives `<Base at 0x...>` instead of `<D at 0x...>`.

`ClassHash` is reachable the same way: `ops.hash` on a type object resolves
through the superclass, so a parent with a `hash` hook exposes the same null
cache.

**PoC:** [`poc/ctbuilder/ctb-001-type-object-receiver.orb`](poc/ctbuilder/ctb-001-type-object-receiver.orb)
*(confirmed live: SIGSEGV)*.

**Fix:** resolve the receiver first: an instance yields its type and blueprint,
a type object yields itself and no blueprint, and every dispatcher treats a
missing blueprint as "no hook".

</details>

---
