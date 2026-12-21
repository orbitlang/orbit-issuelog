# vm: bug report

**Component:** `orbit/orbiter` (interpreter: trap/panic unwind, register file) · **ID prefix:** `VM`
**PoCs:** [`poc/vm/`](poc/vm/) · **Last reviewed:** 2026-12-21
**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).

---

## VM-037: A send to queued receivers overwrites a value not yet read: lost, null received
**Severity:** High (silent data loss) · **Status:** FIXED (2026-12-21) · **Location:** `orbit/orbiter/datatype/chan.cpp:56` (`ChannelSendCommon`)
**Found:** 2026-12-21 · orbit a308010 (plus the uncommitted VM-030 fix) · macOS 27.3 arm64, Apple clang 21, debug build · **Reproducibility:** always
**Related:** found while checking VM-030

**Fix verified (confirmed live).** `ChannelSendCommon` takes its fast path
only when a receiver is queued and the buffer has a free slot. A send that
finds receivers queued but the slot still holding a value a woken receiver has
not popped yet falls through and blocks like a send on a full channel; the
receiver that pops wakes it, and it retries. Every value now arrives exactly
once and no receiver gets a null object pointer. The PoC passes, the VM-030
PoC still passes, and the comments in `ChannelSendCommon` and
`ChannelRecvCommon` that assumed an empty buffer behind a queued receiver were
corrected. The feature suite `ortest/channels/01_unbuffered_rendezvous.orb`
(in the target) now covers receivers queued before the sends, on `Chan()` and
on `Chan(capacity=1)`. `RingBuffer::Push` still does not check the capacity:
its callers keep the invariant.

<details><summary>Original report</summary>

`ChannelSendCommon` takes its fast path whenever a receiver is queued: it
pushes the value into the buffer and wakes one receiver. The comment there
assumes the buffer is empty in that case, but a receiver woken by a previous
send stays off the queue without having popped yet, so a second send that
still finds another receiver queued pushes into an occupied buffer.
`RingBuffer::Push` does not check the capacity: on an unbuffered channel (one
physical slot) the tail wraps onto the head, the second value overwrites the
first and `length` becomes 2. The first receiver pops the second value; the
next pops the slot the first `Pop` cleared and gets a null object pointer. A
buffered channel with more receivers queued than free slots loses values the
same way.

The null pointer reaches user code: it prints as `nil` and compares equal to
`nil`, but `v ?? x` keeps it and `tp_name(v)` reports `Type` (confirmed live).
Any queued-receiver pattern (a pool of workers reading one channel) hits it as
soon as the producer sends twice before the first worker runs.

**PoC:** [`poc/vm/vm-037.orb`](poc/vm/vm-037.orb): two receivers queued on
`Chan()`, then two sends from one fiber; three receivers queued on
`Chan(capacity=1)`, then three sends (confirmed live: the unbuffered case
receives `32` and the null pointer, the buffered one `4` and two null
pointers).

**Fix:** take the fast path only when the buffer has room
(`channel->buffer.length < channel->buffer.capacity`); otherwise queue the
sender as for a full channel, and the receiver that pops wakes it. Verified by
probe, reverted: with that condition the PoC receives every value, and the
VM-030 PoC and the channels feature suite still pass. A guard in
`RingBuffer::Push` (assert or refuse when full) would catch the next caller
that breaks the invariant.

</details>

---

## VM-036: The detached IOLoop thread outlives the Orbiter it reads at shutdown
**Severity:** Medium (use after free at exit, data race) · **Status:** OPEN · **Location:** `orbit/orbiter/runtime.cpp:602` (`Initialize`), `orbit/orbiter/runtime.cpp:578` (`Finalize`), `orbit/orbiter/runtime.cpp:206` (`IOLoop`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

`Initialize` starts the event loop with `std::thread(&Orbiter::IOLoop, orbiter_).detach()`.
`Finalize` sets `should_exit_`, notifies both condition variables, waits only for
the scheduler threads (`ost_total_ == 0`) and then runs `delete orbiter_`. Nothing
waits for the IOLoop thread, which may still be inside `ev_loop_cond_.wait` or
about to re-lock `ev_loop_lock_` and read `should_exit_`: it then touches a freed
`Orbiter` (its mutex, its condition variable, the flag). This use after free
follows from the code (by inspection); it was not caught crashing.

`should_exit_` is also a plain `bool` written under `ost_lock_` and read by
IOLoop under `ev_loop_lock_`, so the two sides never synchronize on the same
mutex: TSan reports this data race (write at `runtime.cpp:567`, read at
`runtime.cpp:210`) on every program that exits normally. In the stress runs, `VCore::stealable` (a plain `bool`) is read by
`StealWork` without the lock that guards its writes (`runtime.cpp:111`/`129`
against `:151`); lower risk, since a stale read only skips or retries a steal.

**PoC:** none for the use after free, which needs the IOLoop thread to be
scheduled at the wrong instant. The race is shown by a TSan build
(`-fsanitize=thread`, clang) on any program, e.g. `import "io"; io.print(1)`
(confirmed live: one "data race" on `should_exit_` per run, 5/5 runs).

**Fix:** keep the IOLoop `std::thread` (do not detach it) and `join` it in
`Finalize` before `delete orbiter_`, after setting `should_exit_` under
`ev_loop_lock_`; or make `should_exit_` a `std::atomic<bool>` and also wait
for the IOLoop on `ost_cond_exit_`. Make `VCore::stealable` atomic or read it
under the lock.

---

## VM-035: Many pending `async` calls fail at random: the global queue is capped at 300
**Severity:** Medium (nondeterministic failure in a normal path, undocumented limit) · **Status:** OPEN · **Location:** `orbit/orbiter/runtime.cpp:733` (`EvalAsync`), `orbit/orbiter/runtime.h:22` (`kGlobalQueueLengthMax`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

Each call to an `async` function creates a fiber and pushes it on the global
fiber queue, sized `kGlobalQueueLengthMax = 300`. When the queue is full,
`EvalAsync` deletes the fiber and raises
`SchedulerError: failed to enqueue fiber for execution` instead of waiting
or running the call elsewhere:

```cpp
if (!this->fiber_queue_.Enqueue(fiber)) {
    ...
    ErrorSet(isolate, SchedulerError::Details[SchedulerError::Reason::ID], nullptr,
             SchedulerError::Details[SchedulerError::Reason::FIBER_QUEUE_FULL]);
    return HFuture(nullptr);
}
```

Whether the queue fills depends on how fast the scheduler threads drain it, so
a program that creates a batch of futures before awaiting them fails some runs
and passes others. The limit is not documented anywhere a user would find it.

**PoC:** [`poc/vm/vm-035.orb`](poc/vm/vm-035.orb): 20 batches of 5000 `sq(i)`
futures, then awaited. Nondeterministic (confirmed live: about one run in 40
of a single 5000-future batch fails on a 4-CPU Linux machine), so a pass proves
little.

**Fix:** make the caller wait or yield when the global queue is full (as a
blocked channel send does), or fall back to the current VCore's local queue;
at the least document the limit and make it configurable.

---

## VM-034: A generator iterated by two fibers at once yields duplicates and a spurious `nil`
**Severity:** High (silent wrong results) · **Status:** OPEN · **Location:** `orbit/orbiter/vm.cpp:1932` (`ITRNXT`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

`CallGenerator` returns `CallResult::BUSY` when another fiber is running the
generator. `CALL` handles it (the fiber yields and re-executes the call), but
`ITRNXT` checks only ERROR, CONTINUE and EXHAUST: on BUSY it falls through to
`DISPATCH` and the loop body runs with whatever `RR` held, the previous element
or `nil`.

```cpp
TARGET_OP(ITRNXT) {
    auto res = (CallResult) VMGetIterNext(fiber, (OObject *) ACCESS_REG_SRC(instr), &regs->RR.reg);
    if (res == CallResult::ERROR)
        goto ERROR;
    if (res == CallResult::CONTINUE)
        goto BEGIN;
    if (res == CallResult::EXHAUST) { ... }
    DISPATCH;   // BUSY lands here
}
```

**PoC:** [`poc/vm/vm-034.orb`](poc/vm/vm-034.orb): one `counter(20000)`
generator drained by two spawned `for var v in g` loops (confirmed live:
32754 items instead of 20000, 12754 duplicates or spurious values, among them
`nil`). Draining the generator from one fiber at a time is correct.

**Fix:** handle `CallResult::BUSY` in `ITRNXT` like `CALL` does: refuse it
inside a `sync` call barrier, otherwise yield and re-execute the instruction.

---

## VM-033: Two concurrent `gc.collect()` deadlock the stop-the-world
**Severity:** High (hang, every time) · **Status:** OPEN · **Location:** `orbit/orbiter/memory/gc.cpp:290` (`RequestSTW`), `orbit/orbiter/memory/gc.cpp:536` (`ParkAtSafepoint`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

Two defects, and both must be fixed for the hang to go away:

1. `RequestSTW`: when a collection is already requested, the second requester
   waits for `!requested_` on `wait_barrier_` without counting itself in
   `parked_mutators_`. The first requester waits for
   `parked_mutators_ == mutators_ - 1`, which can then never hold.
2. `ParkAtSafepoint` increments `parked_mutators_` and waits without calling
   `notify_all`: a collector already waiting in `RequestSTW` is never woken to
   re-check its predicate (lost wakeup).

```cpp
void GC::RequestSTW() noexcept {
    std::unique_lock lock(this->barrier_lock_);
    if (this->requested_) {
        this->wait_barrier_.wait(lock, [this] { return !this->requested_; });  // not counted as parked
    }
    this->requested_ = true;
    this->wait_barrier_.wait(lock, [this] {
        return this->parked_mutators_ == this->mutators_ - 1;
    });
}
```

gdb on the hung process shows one thread at `gc.cpp:296` and one at `:304`.

**PoC:** [`poc/vm/vm-033.orb`](poc/vm/vm-033.orb): two spawned fibers each
call `gc.collect()` (confirmed live: hangs every run; with one fiber it
completes). May be behind an intermittent hang of a channel stress program
(about 1 run in 90), not reproduced.

**Fix:** count the waiting requester as parked (increment `parked_mutators_`
around its wait and `notify_all` first), and `notify_all` in
`ParkAtSafepoint` after the increment. Verified by probe (both changes
in a local build, then reverted): the PoC passes 10/10 and a 16-fiber
concurrent-collect stress passes 16/16.

---

## VM-032: `RGuard::Reserve` sizes its stack in elements where the allocator takes bytes: heap overflow in `tostr`
**Severity:** High (memory corruption) · **Status:** OPEN · **Location:** `orbit/orbiter/datatype/rguard.cpp:20` (`RGuard::Reserve`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

`IsolateAllocator::alloc<T>` and `realloc<T>` take a size in bytes, as every
other caller passes it (`count * sizeof(void *)`). `RGuard::Reserve` passes
element counts:

```cpp
this->stack_ = allocator.alloc<OObject *>(size);                                  // size bytes, not pointers
...
const auto tmp = allocator.realloc<OObject *>(this->stack_, this->capacity_ * 2); // bytes again
this->stack_ = tmp;
this->capacity_ += size;                                                          // and not the new size
```

The first block holds 1 byte, each growth reallocates to `2 * capacity_` bytes
(copying only that many bytes of the old pointers), and `Push` writes
`stack_[length_++]` past the block into the neighbouring stratum pool blocks.
`tostr` of a container uses the guard for cycle detection, so any `tostr` of
containers nested 2 or more deep writes out of bounds. The overflow stays
inside stratum pools, so ASan does not see it.

Symptoms: at depth 64, `io.print(tostr(l).length())` fails with
`OSError: OS error 14 (Bad address): fd 1`; at depth 1000 the process aborts with `free(): invalid pointer`.
Much deeper nesting crashes in the native recursion instead (LIST-002).

**PoC:** [`poc/vm/vm-032.orb`](poc/vm/vm-032.orb): `tostr` of a list nested
1000 deep (confirmed live: SIGABRT, `free(): invalid pointer`).

**Fix:** pass bytes (`size * sizeof(OObject *)`, `new_cap * sizeof(OObject *)`),
grow to `max(capacity_ * 2, length_ + size)` and set `capacity_` to that new
capacity. Verified by probe (local build, then reverted): the overflow
symptoms above are gone.

---

## VM-031: Receiving from a closed, drained channel ends the fiber silently
**Severity:** High (silent control-flow loss: handlers skipped, exit 0) · **Status:** FIXED (2026-12-21) · **Location:** `orbit/orbiter/vm.cpp:1563` (`CHRCV`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

**Fix verified (confirmed live).** `CHRCV` no longer treats CLOSED as a
failure: it stores nil in the destination register and goes on, as the
contract in `chan.h` says. A receive on a closed channel still delivers the
buffered values first, then returns nil; the rest of the block runs, `finally`
runs, `trap` gets a success, and a receiver blocked before the close is woken
with nil and continues. The PoC passes. The new feature suite
`ortest/channels/02_closed_receive.orb` (in the target) covers these cases and
checks that `try_recv` and `is_closed` agree.

<details><summary>Original report</summary>

`chan.h` documents that a receive on a closed, empty channel returns nil
without a panic, and `ChannelRecvCommon` returns `ChannelRecvStatus::CLOSED`
with no error set. `CHRCV` treats it as a failure:

```cpp
if (status == ChannelRecvStatus::CLOSED)
    goto ERROR;
```

`ERROR` finds no pending panic, so nothing catches anything: the fiber ends,
`trap` gets no error, `catch` and `finally` blocks do not run, and in the main
module the program exits with status 0 and skips everything after the receive.

**PoC:** [`poc/vm/vm-031.orb`](poc/vm/vm-031.orb): `<- c` inside a
`try/finally` on a closed unbuffered channel, then on a closed buffered
channel after its last value (confirmed live: no output at all, exit 0).

**Fix:** on CLOSED store the nil the channel returned in the destination
register and `DISPATCH`, as for DELIVERED.

</details>

---

## VM-030: An unbuffered channel deadlocks when the sender arrives before the receiver
**Severity:** High (hang) · **Status:** FIXED (2026-12-21) · **Location:** `orbit/orbiter/datatype/chan.cpp:139` (`ChannelRecvCommon`)
**Found:** 2026-12-18 · orbit 06bad7d · Linux x86_64, clang 22, debug build · **Reproducibility:** always

**Fix verified (confirmed live).** `ChannelRecvCommon` now wakes one queued
sender right after it queues a receiver that found an unbuffered channel empty.
The sender retries its send, finds the receiver waiting and hands its value
over through the fast path, so whichever side arrives first the two fibers
meet instead of parking forever. The PoC passes. The new feature suite
`ortest/channels/01_unbuffered_rendezvous.orb` (in the target) covers both
arrival orders, several senders queued before one receiver and a long run of
exchanges. Found while verifying: VM-037.

<details><summary>Original report</summary>

A sender that finds no waiting receiver on an unbuffered channel queues itself
in `senders` without its value; it re-executes the send once woken. A receiver
arriving later finds the buffer empty and queues itself in `receivers`
without waking the queued sender (the comment there assumes the senders queue
is "normally empty" for unbuffered channels). Nobody is left to wake either
fiber, so both stay parked forever. Receiver first works: the sender then takes
the fast path and hands its value over.

**PoC:** [`poc/vm/vm-030.orb`](poc/vm/vm-030.orb): a spawned receiver sleeps
200 ms, then `<- c`; the main fiber sends on `Chan()` first (confirmed
live: hangs, the runner reports a timeout).

**Fix:** in `ChannelRecvCommon`, before a receiver blocks on an empty
unbuffered channel, dequeue and push one waiting sender: when it retries it
finds the receiver queued and delivers through the fast path.

</details>

---

## VM-029: A named argument that is not a default is ignored on a function with defaults
**Severity:** Low (silent wrong result: the name is dropped, no error) · **Status:** FIXED (2026-12-12) · **Location:** `orbit/orbiter/orbcall.cpp:49` (`CheckNamedArgs`), callers `orbcall.cpp:75` (`CreateCurrying`) and `orbcall.cpp:191` (`ExpandDefaultArgs`)
**Found:** 2026-12-12 · orbit 82b6bd1 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-010

**Fix verified (confirmed live).** A named argument must name a parameter with
a default: every key of the named-argument dict is looked up among the
defaults, and the first one that is not there is refused with a new
`TypeError` reason ("'t' got an unexpected named argument 'z'"), in a full call
and in a curried one alike. The keys of a `*kwargs` dict are not checked: those
that are not defaults go to the function's `*kwargs` parameter. The PoC
passes, and `ortest/calls/01_argument_passing.orb` checks the refusal too.

<details><summary>Original report</summary>

Only a parameter with a default can be given by name (by design, see
`ortest/calls/01_argument_passing.orb`). On a function without defaults any name
is refused: `g(1, 2, z=9)` on `func g(a, b)` is a `TypeError` ("does not accept
named arguments"). On a function with defaults, `ExpandDefaultArgs` looks up the
names of the defaults only, and the other keys of the named-argument dict are
dropped without an error:

| Call on `func t(a, b, c=5)` | Result | Expected |
|---|---|---|
| `t(1, 2, z=9)` | `[1, 2, 5]` | `TypeError` |
| `t(1, 2, b=9)` | `[1, 2, 5]` | `TypeError` |
| `t(1, b=2)` | a curried function, `b=2` dropped | `TypeError` |
| `t(1, z=9)(2)` | `[1, 2, 5]` | `TypeError` |

A required parameter given by name falls in the same case: the call counts
only its positional arguments, so `t(1, b=2)` curries.

**PoC:** [`poc/vm/vm-029-named-arg-not-a-default.orb`](poc/vm/vm-029-named-arg-not-a-default.orb)
*(confirmed live: the two controls pass, the five other checks fail)*.

**Fix (suggested):** count the names that match a default while they are
applied, in `ExpandDefaultArgs` and in `CreateCurrying`, and refuse the call when
the named-argument dict has more keys than that. The keys of a `*kwargs` dict
are not concerned: the ones that are not defaults go to the function's `*kwargs`
parameter.

</details>

---

## VM-028: A panic raised in a `finally` skips the `catch` of an enclosing `try` in the same frame, and escapes every `trap`
**Severity:** High (a handled panic escapes to the top level) · **Status:** FIXED (2026-11-26) · **Location:** `orbit/orbiter/vm.cpp:2152` (`ERROR`)
**Found:** 2026-11-25 · orbit fe055de · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-019

**Fix verified (confirmed live).** `ERROR` walks the contexts of the frame: a
spent one is released and the next one is looked at, until one has a live
handler or the frame has none left, and only then does the unwind leave the
frame. The cleanup of the `sync` blocks runs once the context that takes the
panic is on top. The PoC passes 15 of 15, 5 runs of 5: an outer `catch` of the
same frame takes a panic raised in a `finally` or in a spent `catch`, its own
or a callee's; with an outer `finally` only, the `trap` gets the second panic;
a `sync` around both `try`s stays held while the `catch` runs and is released
once.

<details><summary>Original report</summary>

```orbit
func f() {
    try {
        try {
            panic Error(@First, "first")
        } finally {
            panic Error(@Second, "second")
        }
    } catch {
        # never runs
    }
}
r := trap f()    # does not catch either: the panic reaches the top level
```

The second panic reaches `ERROR` with the inner `try` on top of `CP`, its `catch`
and `finally` both spent. `ERROR` releases that context and goes straight to
`UnwindStack`, which pops the frame without looking at the other contexts of the
frame: the enclosing `try`, whose `catch` would take the panic, is skipped. Its
context is still on top of `CP` once the frame is popped (`PopState` does not
restore `CP`), so `UnwindStack` compares a context of a dead frame with the BP of
every caller and never reaches the `trap` below it. The same with the panics
raised by callees, and from a spent `catch` instead of a `finally`.

**PoC:** [`poc/vm/vm-028-panic-from-finally.orb`](poc/vm/vm-028-panic-from-finally.orb) *(confirmed
live: the first check already lets the panic through the `trap`, and the run ends
with it)*.

**Fix (suggested, verified by probe, then reverted):** before the
handlers of the top context are looked at, release the contexts of this frame whose
handlers are spent, so that the next one of the same frame gets the panic; the
cleanup of the `sync` blocks then keeps the ones that hold that context's handler:

```cpp
ERROR:
    if (fiber->IsPanicking()) {
        auto *except = ExContextGet(fiber->vm.stack.stack, regs->CP.reg);

        // A context of this frame whose handlers are spent is released first: the next one
        // of the same frame may still take the panic
        while (except != nullptr && except->key == regs->BP.reg && except->catch_off == 0 && except->finally_off == 0) {
            ReleaseExceptionContext(fiber, regs);

            except = ExContextGet(fiber->vm.stack.stack, regs->CP.reg);
        }

        if (except != nullptr) {
            ...
```

</details>

---

## VM-027: A `return` through two `try` blocks runs only the innermost `finally`
**Severity:** High (cleanup silently skipped) · **Status:** FIXED (2026-12-02) · **Location:** `orbit/orbiter/vm.cpp:2067` (`TEND`, the RETURN branch)
**Found:** 2026-11-26 · orbit fe055de · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-019

**Fix verified (confirmed live).** The RETURN branch of `TEND` hands the
return to the enclosing `try` of the same frame, as `break` does, when that
`try`'s `finally` has not started yet; since every `try` has a `finally` (an
empty one when none is written), the return is carried outwards one `finally`
at a time. A `return` from inside a `finally` run by a panic releases both
contexts and lets the panic go on. The `sync` blocks the jump leaves are
released, and the inner `finally` runs with every block held. The PoC passes.

<details><summary>Original report</summary>

```orbit
func f() {
    try {
        try {
            return 7
        } finally {
            log.append("inner")
        }
    } finally {
        log.append("outer")      # never runs
    }
}
```

A `return` inside a `try` becomes a pending return, run by the `TEND` of the
innermost `try` once its `finally` is done. The RETURN branch of `TEND` runs the
deferred calls and `Return` right away. The branch for `break` and `continue` hands
the action to the enclosing `try` of the same frame and jumps to its `finally`; the
RETURN branch does not, so every `finally` beyond the innermost is skipped. The same
for a `return` from a `catch` with a `finally` around it, through a `try` with only
a `catch`, and in a loop. A `return` from a `try` inside a `finally` run by a panic
returns to an Orbit caller with its value, the panic still hidden.

**PoC:** [`poc/vm/vm-027-return-through-finally.orb`](poc/vm/vm-027-return-through-finally.orb)
*(confirmed live: 11 of 28 checks fail)*.

**Fix:** hand the return to the enclosing `try` of the frame, as the branch for
`break` and `continue` does.

</details>

---

## VM-026: `FiberQueue::Dequeue` leaves the new head linked to the fiber it removed: a thief walks past the queue, crashes or loses fibers
**Severity:** Critical (any program whose fibers run on several threads: a crash in the scheduler, or fibers lost and the program hung) · **Status:** FIXED (2026-11-24) · **Location:** `orbit/orbiter/fqueue.cpp:66` (`FiberQueue::Dequeue`)
**Found:** 2026-11-24 · orbit b19444b · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-022

**Fix verified (confirmed live).** `Dequeue` cuts the links when a fiber
leaves the queue: the new head no longer points at the fiber handed out, and
that fiber carries no stale link into the next queue, so a walk from the tail
ends at the head. The PoC passes 20 runs of 20, where it failed 10 of 10 with
hangs and crashes in `FiberQueue::Steal`, and hangs again with the change
reverted. No other code walks the links, and the contended `sync` PoCs of
VM-022 and VM-025 no longer hang behind it.

<details><summary>Original report</summary>

```orbit
func work(n, done) {
    w := 0
    loop i := 0; i < n * 200; i++ { w = w + 1 }
    done <- w
}
loop r := 0; r < 10; r++ {
    done := Chan(capacity=8)
    loop f := 0; f < 8; f++ { spawn work(30, done) }
    loop f := 0; f < 8; f++ { <- done }      # hangs, or SIGSEGV in FiberQueue::Steal
}
```

A `FiberQueue` links its fibers from `tail_` (the newest) to `head_` (the oldest)
through `queue.next`. `Dequeue` moves `head_` to `ret->queue.prev` but leaves the
new head's `queue.next` on `ret`, the fiber it hands out, which then runs, or is
queued elsewhere. `Steal`, which an idle thread runs on another thread's queue,
walks from `tail_` through `queue.next` until `nullptr`, with no stop at `head_`:
it goes on into fibers that are not in the queue, through links other threads are
changing. It counts fibers that are not there, cuts the queue in the wrong place,
and moves fibers it does not own; when the walk ends early it finds `mid` null and
writes `mid->queue.prev` (`fqueue.cpp:124`). Seen live: `EXC_BAD_ACCESS` at
`0x170` in `FiberQueue<true>::Steal` from `StealWork` / `FindExecutable` (three
crash reports, the same frame), and runs that hang with fibers lost from every
queue. No `sync`, channel wait or shared variable is needed: fibers that compute
and send one result each are enough.

**PoC:** [`poc/vm/vm-026-fiber-queue-steal.orb`](poc/vm/vm-026-fiber-queue-steal.orb) *(confirmed
live: 10 of 10 runs fail, 8 hang, 2 crash in `Steal`)*.

**Fix (suggested, verified by probe, then reverted):** cut the links when
a fiber leaves the queue, so that a walk from `tail_` ends at `head_`:

```cpp
    auto *ret = this->head_;
    if (ret != nullptr) {
        this->head_ = ret->queue.prev;

        if (this->head_ == nullptr)
            this->tail_ = nullptr;
        else
            this->head_->queue.next = nullptr;

        ret->queue.next = nullptr;
        ret->queue.prev = nullptr;

        this->count_ -= 1;
    }
```

`Relinquish` unlinks a fiber without clearing its own
links either; no caller was seen to depend on them.

</details>

---

## VM-025: Two fibers can be inside `sync` blocks on the same object: the monitor reads as free while it is handed over
**Severity:** High (mutual exclusion broken under contention: lost updates, silently) · **Status:** FIXED (2026-11-24) · **Location:** `orbit/orbiter/sync/monitor.cpp:55` (`Monitor::Release`)
**Found:** 2026-11-24 · orbit b19444b · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-022

**Fix verified (confirmed live).** `Release` takes the first waiter before it
touches the owner field, and stores either that waiter or 0: the monitor never
reads as free while a fiber waits for it, so the lock-free fast path of
`Acquire` cannot take it during the handover; a fiber that finds it held goes
the slow way and queues behind the waiter. The PoC passes 100 runs of 100,
where it failed 10 of 10 once VM-026 was fixed, and fails again with the
change reverted; 16 fibers running 300 contended blocks, preempted while held,
end every run with the exact count and never two fibers inside.

<details><summary>Original report</summary>

```cpp
void Monitor::Release() {
    this->SpinLock();
    this->locks -= 1;
    ...
    this->lock_id_.store(0, std::memory_order_release);    // the monitor reads as free

    auto *fiber = this->queue_.Dequeue();
    if (fiber != nullptr) {
        ...
        this->lock_id_.store((uintptr_t) fiber, std::memory_order_release);   // handed to the waiter
        orbiter->PushFiber(fiber);
    }
```

`Release` clears `lock_id_` before it looks at the queue. Between the two stores the
monitor reads as free, and `Acquire` takes a free monitor with a compare-exchange
outside the spinlock: a fiber on another thread that runs `SYNC_ENTER` in that
window gets it. `Release` then overwrites `lock_id_` with the waiter and wakes it;
the waiter's `SYNC_ENTER` finds its own id and enters as a recursive acquire. Both
fibers are inside the block, and both bump the unsigned `locks` (the fast path does
so outside the spinlock).

Live, with 16 fibers each running 300 `sync` blocks preempted while held, 4 runs of
100 (20 such rounds each) lose an increment. When each fiber also works between its blocks, so that entries keep arriving during
the handover (and with VM-026 fixed by probe, whose hangs come first otherwise), 17
runs of 20 lose one and 3 hang: a `locks` bumped twice at once can come out wrong,
and a monitor whose count never returns to 0 stays held.

**PoC:** [`poc/vm/vm-025-sync-handoff-race.orb`](poc/vm/vm-025-sync-handoff-race.orb) *(confirmed
live, with VM-026 fixed by probe: 7 of 10 runs lose an increment, 3 hang; while
VM-026 is open its own hangs come first)*.

**Fix (suggested, verified by probe, then reverted):** look at the queue
first, and store either the waiter or 0, so the monitor never reads as free while
someone waits for it:

```cpp
    auto *fiber = this->queue_.Dequeue();
    if (fiber == nullptr)
        this->lock_id_.store(0, std::memory_order_release);

    if (fiber != nullptr) {
        ...
        this->lock_id_.store((uintptr_t) fiber, std::memory_order_release);
        orbiter->PushFiber(fiber);
    }
```

A fiber that finds the monitor held then goes the slow way, under the spinlock that
`Release` holds, and queues behind the waiter.

</details>

---

## VM-024: A `return` out of a `sync` block inside a `try` keeps the monitor held
**Severity:** High (any other fiber syncing on the object blocks forever) · **Status:** FIXED (2026-11-20) · **Location:** `orbit/liftoff/ir/builder.cpp:263` (`CreateReturn`), `orbit/liftoff/ir/builder.cpp:710` (`PutSyncExit`)
**Found:** 2026-11-19 · orbit 5b0e4f4 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-020

**Fix verified (confirmed live).** `CreateReturn` releases the `sync` blocks
between the `return` and the innermost `try` before it jumps to the `try`'s
end, with the helper `break` and `continue` use. The blocks around the `try`
are left alone: `TEND` runs the pending return inside their range, and
`Return` releases them there. The PoC, grown to 44 checks, passes 5 runs of 5:
a `return` out of one or two blocks inside a `try`/`catch`, a `try`/`finally`
or two `try`s, through a `finally`, from a catch, a loop or an `if`; each
monitor is probed twice, so a block released twice fails; the value is still
returned and the `finally` runs once per `return`.

<details><summary>Original report</summary>

```orbit
func get() {
    try {
        sync obj {
            return 1
        }
    } catch {
    }
}
get()
# obj's monitor is still held
```

Outside a `try`, a `return` reaches `RET` with IP inside the block's cleanup range,
and `Return` releases the monitor. Inside a `try`, `CreateReturn` turns it into a
pending return and jumps to the end of the `try`; `TEND` runs the `RET` later, from
outside the range of every block the `return` left, and no `SYNC_EXIT` was emitted
for them: `break` and `continue` get theirs from `PutSyncExit`, a `return` does not.
The same through a `finally`, and through two `try`s. A `try` inside the block is
fine: its `TEND` is still inside the block's range.

**PoC:** [`poc/vm/vm-024-sync-return-in-try.orb`](poc/vm/vm-024-sync-return-in-try.orb) *(confirmed
live: the three controls pass, the three cases keep the monitor)*.

**Fix (suggested, verified by probe, then reverted):** release the blocks
between the `return` and the innermost `try` before the pending jump, as `break`
does, after the value is computed:

```cpp
Instruction *IRBuilder::visitReturn(const parser::Unary *unary) {
    auto *value = unary->value != nullptr ? this->visit(unary->value) : this->builder_.LoadNilValue();

    // A return inside a try becomes a pending return, run by TEND outside the sync blocks it leaves
    const auto *tcf = this->builder_.context->GetActiveContextIf(JBlockType::TCF);
    if (tcf != nullptr)
        this->PutSyncExit(tcf);

    return this->builder_.CreateReturn(value);
}
```

</details>

---

## VM-023: A panic caught inside a `sync` block releases its monitor early, and the block releases it again
**Severity:** High (the rest of the block runs without the monitor, and the monitor is broken afterwards: the next fiber that leaves it keeps it) · **Status:** FIXED (2026-11-19) · **Location:** `orbit/orbiter/vm.cpp:510` (`ExecuteCleanupForPC`), `orbit/orbiter/vm.cpp:2129` (`ERROR`)
**Found:** 2026-11-16 · orbit 5b0e4f4 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-020

**Fix verified (confirmed live).** Resolved by VM-020's fix: the cleanup that
`ERROR` runs before it jumps to a handler leaves alone the blocks holding the
handler of the frame's own exception context, and runs once per frame, so the
block's own `SYNC_EXIT`, or the unwind after the handler, releases the monitor
once. The PoC passes 8 of 8, 5 runs of 5 (a panic caught by a `catch` inside
the block, taken by a `finally` inside it, or raised again by the catch), and
no monitor is released while unheld in 81 programs, counted with a probe in
`Monitor::Release`.

<details><summary>Original report</summary>

```orbit
func update() {
    sync obj {
        try {
            panic Error(@Bad, "x")
        } catch {
        }
        # obj is no longer held here
    }   # SYNC_EXIT releases it a second time
}
```

When a panic is raised in the frame that holds the handler, `ERROR` runs
`ExecuteCleanupForPC` before it jumps to the catch or the finally. The cleanup
releases every `sync` block whose range covers IP, the ones around the `try` too,
which the handler runs inside: another fiber waiting on the object enters while the
block is still running (checked live). The block then releases the monitor a second
time: its `SYNC_EXIT` after a catch; the unwind after a finally, or after a second
panic raised by the catch (with both handlers spent `ERROR` runs the cleanup, then
`UnwindStack` runs it again on the same IP). `Monitor::locks` is unsigned: the extra
release wraps it, so the next fiber that acquires and leaves the monitor finds the
count above zero and keeps it, and nobody enters again.

A panic from a callee, caught inside the block, is released correctly: there
`UnwindStack` jumps to the catch without the cleanup.

**PoC:** [`poc/vm/vm-023-sync-catch-inside.orb`](poc/vm/vm-023-sync-catch-inside.orb) *(confirmed
live: the control passes, then each of the three cases releases twice: the
monitor is free right after, held for good by the next fiber that uses it)*.

**Fix (suggested, verified by probe, then reverted):** leave alone the
blocks the handler resumes in. `ExecuteCleanupForPC` takes the address the handler
resumes at and skips the entries whose range covers it:

```cpp
void ExecuteCleanupForPC(const Fiber *fiber, const FiberContext *context, PtrSize resume = 0);

        // The handler resumes inside this block: it stays held
        if (resume >= (PtrSize) entry->m_start && resume < (PtrSize) entry->m_end)
            continue;
```

and `ERROR` runs it inside the two branches, with the catch or the finally address,
and not at all when both are spent (`UnwindStack` does it next):

```cpp
                if (except->catch_off != 0) {
                    ExecuteCleanupForPC(fiber, &fiber->context, (PtrSize) code->m_code + except->catch_off);
                    JMP_TO(except->catch_off);
                    ...
                if (except->finally_off != 0) {
                    ExecuteCleanupForPC(fiber, &fiber->context, (PtrSize) code->m_code + except->finally_off);
                    JMP_TO(except->finally_off);
```

</details>

---

## VM-022: A fiber waiting on a contended `sync` stays runnable: it spins, queues itself again and again, and corrupts the scheduler's queues
**Severity:** High (any contended `sync`: a crash in the scheduler, a hang, a fiber entering a held block, a monitor handed to a finished fiber) · **Status:** FIXED (2026-11-24) · **Location:** `orbit/orbiter/vm.cpp:2004` (`SYNC_ENTER`)
**Found:** 2026-11-19 · orbit 5b0e4f4 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-020

**Fix verified (confirmed live).** `SYNC_ENTER` parks a fiber that finds the
monitor held as `SUSPENDED_RETRY`, as a blocked channel operation does: the
scheduler drops it, and the handoff in `Monitor::Release` is its only way back,
after which it finds the monitor handed to it and enters. The fiber is queued
once, on the monitor only. The PoC passes 10 runs of 10, where it failed 10 of
10; fibers waiting on held monitors for about a second use 0.01 s of CPU.
Two defects of their own showed up under contention and were filed apart:
VM-025 (the handoff could let a second fiber in) and VM-026 (the crash in
`FiberQueue::Steal`, which also happened without `sync`).

<details><summary>Original report</summary>

```orbit
func holder(obj) {
    sync obj { chrono.sleep(100) }
}
spawn holder(obj)
chrono.sleep(20)
spawn enter(obj)     # waits: runs again and again instead of sleeping
```

When the monitor is held, `Monitor::Acquire` puts the fiber on the monitor's queue
and `SYNC_ENTER` returns with the state `YIELDED`, the state of a preempted fiber.
The scheduler takes it as one: it runs it again as soon as nothing else is
runnable (`FindExecutable` returns `last`), or puts it back on a run queue;
`SYNC_ENTER` runs again and queues the fiber on the monitor once more, 68,900 times
in 100 ms in one trace. A fiber has one queue link (`fiber->queue`), shared by the
run queues and the monitor's queue, so every round relinks it. Seen live: a crash
in `FiberQueue::Steal` (EXC_BAD_ACCESS, from `Orbiter::StealWork`), hangs, the debug
assertion `count_ == 0` in `~FiberQueue` at exit, a fiber entering a block another
fiber is still inside, and, after the holder hands the monitor over, the waiter's
own release handing it to a stale entry of itself, finished: nobody enters again.

**PoC:** [`poc/vm/vm-022-sync-contended-handoff.orb`](poc/vm/vm-022-sync-contended-handoff.orb)
*(confirmed live: 0 of 10 runs pass; a crash in the scheduler, a timeout, or failed
checks)*.

**Fix (direction, not tried):** park the waiting fiber with a state the scheduler
drops, as it does for `SUSPENDED_IO` and `SUSPENDED_RETRY`, so that the
`PushFiber` in `Monitor::Release` is its only way back; it then runs `SYNC_ENTER`
once more and finds the monitor handed to it.

</details>

---

## VM-021: `sync` on a value that is not an object crashes instead of raising
**Severity:** High (crash; on an object whose acquire fails, a release of a monitor it does not hold) · **Status:** FIXED (2026-11-16) · **Location:** `orbit/liftoff/codegen.cpp:501` (the cleanup entry's `m_start`)
**Found:** 2026-11-10 · orbit 052aac9 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-017

**Fix verified (confirmed live).** A block's cleanup range starts after its
`SYNC_ENTER`, so a `SYNC_ENTER` that fails leaves nothing to release. The PoC
passes 3 runs of 3, including a `sync` in a hook refused on a monitor another
fiber holds, which leaves that monitor intact; an uncaught `sync 5` or
`sync nil` reports "TypeError: ... cannot be used as a sync target" and exits 1.
The example below has an empty block, which the compiler drops altogether, so
it never crashed; the PoC's blocks have a body.

<details><summary>Original report</summary>

```orbit
func on(value) {
    sync value { }
}
trap on(5)       # EXC_BAD_ACCESS in MonitorRelease, exit 139
trap on(nil)     # same
```

`SYNC_ENTER` refuses a value that is not an object with a TypeError, as it should.
The unwind then runs the block's cleanup: the entry's range starts at the
`SYNC_ENTER` instruction itself (`m_start = start->instr_offset * 4`), and IP is
still on it, so `MonitorRelease` is called on the value that was never acquired
(`5` as a pointer: address `0x25`). The same happens whenever `SYNC_ENTER` fails on
an object (allocation failure, or a contended monitor inside a synchronous call):
the cleanup releases a monitor the fiber does not hold, possibly another fiber's.

**PoC:** [`poc/vm/vm-021-sync-non-object.orb`](poc/vm/vm-021-sync-non-object.orb) *(confirmed
live: the control passes, then the crash)*.

**Fix (suggested, verified by probe, then reverted):** start the range
after the `SYNC_ENTER`, which only has to be covered once it has succeeded:

```cpp
cursor->m_start = code->m_code + ((entry.start->instr_offset + 1) * 4);
```

</details>

---

## VM-020: A monitor stays held when a panic from a callee leaves its `sync` block
**Severity:** High (any other fiber syncing on the object blocks forever) · **Status:** FIXED (2026-11-19) · **Location:** `orbit/orbiter/vm.cpp:255` (`UnwindStack`), `orbit/orbiter/vm.cpp:510` (`ExecuteCleanupForPC`)
**Found:** 2026-11-10 · orbit 705c2f1 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-015

**Fix verified (confirmed live).** The `sync` cleanup now searches the right
frame's table: `UnwindStack` runs it on the panicking frame and then on each
caller, with the IP its call saved, once per frame. It leaves alone the blocks
that hold the handler of the frame's own exception context, which runs inside
them. The PoC passes 15 of 15, 5 runs of 5: a panic from a callee, two frames
down, from nested blocks, in a recursion with a `defer`, caught inside the
block or outside it, in a spawned fiber; a block left by a panic caught in a
caller (24 caller layouts) or by a `return` under a caller's `try` or `trap`
(24 layouts) is released; and no monitor is released while unheld in 81
programs. The same change closed VM-023 and VM-018. A `return` out of a block
inside a `try` was VM-024, a separate defect in the compiler.

<details><summary>Original report</summary>

```orbit
func fail() { panic Error(@Deep, "x") }
func from_callee() {
    sync obj {
        fail()
    }
}
trap from_callee()
# obj's monitor is still held: another fiber's `sync obj` never enters
```

`ExecuteCleanupForPC` finds the `sync` block to release by IP, in the current
code's cleanup table. A panic raised in the block's own frame finds it. One from
a callee does not: when `UnwindStack` moves to the caller it sets IP to the
caller's `m_end`, outside every range, and `fiber->context` still holds the
callee's code, so the wrong table is searched as well.

**PoC:** [`poc/vm/vm-020-sync-released-on-panic.orb`](poc/vm/vm-020-sync-released-on-panic.orb)
*(confirmed live: the same-frame control passes, the callee check fails)*.

**Fix (suggested, not tried):** when moving to the caller, restore its
`FiberContext` and run its cleanup against the IP saved by the call, before
moving IP to `m_end`.

</details>

---

## VM-019: A `finally` entered by a panic stops at its first native call
**Severity:** High (cleanup silently skipped) · **Status:** FIXED (2026-11-25) · **Location:** `orbit/orbiter/vm.cpp:2153` (`ERROR`, the `finally` branch), `orbit/orbiter/vm.cpp:2052` (`TEND`), `orbit/orbiter/vm.cpp:566` (`ReleaseExceptionContext`), `orbit/orbiter/vm.cpp:79` (`ExecDefer`), `orbit/orbiter/excstack.h:22` (the context's error bit), `orbit/liftoff/ir/irbuilder.cpp:1672` (`visitTrap`)
**Found:** 2026-11-10 · orbit 705c2f1 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-015

**Fix verified (confirmed live).** While a `finally` entered by a panic runs,
the panic is hidden, so the block's calls and loads run as in a block entered
normally; the context remembers it with a bit of its own. The `TEND` of that
context, and only that one, shows the panic again and goes on unwinding; a
`try` nested in the block leaves it hidden. A context left another way (a
second panic escaping the block, a `return` or a `break`) shows the hidden
panic when it is released, so nothing stays pending and a `return` does not
swallow the panic. Deferred native calls and `trap` were adapted to the same
rule. The PoC, grown to 38 checks, passes 5 runs of 5, where 13 of its first 25
failed; each piece of the fix reverted alone makes it fail again.

<details><summary>Original report</summary>

```orbit
try {
    panic Error(@Own, "own")
} finally {
    log.append("first")     # the pending panic reads as a failure of this call
    count += 1              # never runs
}
```

The panic is still pending while the block runs, so the check after a native call
takes it for a failure of that call and the rest of the block is skipped. A call
to an Orbit function in the block is lost too, depending on its argument count:
`panic->frame` is still the callee's BP, so a frame landing exactly on it is taken
for the panicking one at `BEGIN`, and one below it sees the panic as its own. This
is VM-015's first cause, in a `finally`: setting the panic aside for the block
needs a state of its own, because the block runs in the frame the panic belongs to.

**PoC:** [`poc/vm/vm-019-finally-native-during-panic.orb`](poc/vm/vm-019-finally-native-during-panic.orb)
*(confirmed live: six of eight checks fail)*.

**Fix (suggested, not tried):** a flag on the panic, set on entering the `finally`
and cleared by its `TEND`, which `IsPanicking` honors. `TEND` has to recognize its
own context (a nested `try` in the block ends with a `TEND` too), and returning
into the frame from a call in the block must not resume the unwind at `BEGIN`.

</details>

---

## VM-018: After a panic from a callee, a `try` without a live catch resumes after the call
**Severity:** High (statements run that the panic should have skipped) · **Status:** FIXED (2026-11-19) · **Location:** `orbit/orbiter/vm.cpp:255` (`UnwindStack`), `orbit/orbiter/vm.cpp:510` (`ExecuteCleanupForPC`), `orbit/orbiter/vm.cpp:2124` (`ERROR`)
**Found:** 2026-11-10 · orbit 705c2f1 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-015

**Fix verified (confirmed live).** Resolved by VM-020's fix: `UnwindStack`
moves each caller it reaches to the end of its code, and sets IP to a handler
only for a live catch, so a context with a `finally` alone, or with its
handlers spent, falls into `ERROR`, which runs the `finally` or releases the
spent context and goes on unwinding. The PoC, grown to 32 checks, passes 5
runs of 5 (a `finally` one and two frames down, with a `defer`, a catch whose
callee panics again, nested `try`s with a spent inner catch, and the flow
without a panic).

<details><summary>Original report</summary>

```orbit
try {
    fail()
    rest += 1      # runs
} finally { ... }

try {
    fail()
} catch {
    fail()
    rest += 1      # runs
}
```

`UnwindStack` treats any context of the frame as a handler. It sets IP only when
`catch_off` is live: with a `finally` alone, or with a context whose handlers are
spent, it returns `true` with IP still on the instruction after the call. The
`ERROR:` path handles the same cases, one per offset, and releases an exhausted
context; this branch does not. On a build where the pending panic fails every
native call, the next call hides the defect, so the PoC counts with arithmetic.

**PoC:** [`poc/vm/vm-018-unwind-consumed-context.orb`](poc/vm/vm-018-unwind-consumed-context.orb)
*(confirmed live: two of six checks fail)*.

**Fix (suggested, not tried):** mirror `ERROR:` in that branch: jump to the catch if
live, else to the `finally` (consuming it), else release the context and go on
unwinding, re-reading the next context, which may belong to the same frame.

</details>

---

## VM-017: `sync` crashes: an object's monitor field is never initialized
**Severity:** High (crash on valid source) · **Status:** FIXED (2026-11-10) · **Location:** `orbit/orbiter/datatype/oobject.h:553` (`MakeObject`), `orbit/orbiter/datatype/oobject.cpp:164` (`MakeType`)
**Found:** 2026-11-05 · orbit 705c2f1 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-015

**Fix verified (confirmed live).** Both places that create an object head now
clear its monitor: `MakeObject` for instances and `MakeType` for types. The
PoC passes 5 runs of 5 and 100 runs of 100 with 8 in parallel, including 20
classes made at run time after churning the heap, and `sync` holds on 23 kinds
of object (containers, strings, numbers, functions, modules, channels,
generators, instances, built-in types, classes and traits). `sync` on a value
that is not an object still crashed: that was VM-021.

<details><summary>Original report</summary>

`MakeObject` sets `type_` and the reference count but not `mon_`, so
`MonitorAcquire` reads whatever the allocator left there and, unless that is
zero, calls `Acquire` on a garbage pointer (`this=0x500000000`, `this=0x269`:
EXC_BAD_ACCESS, exit 138 or 139, with the buffered output lost). Nothing else
writes the field, so whether `sync` survives depends on the block the object got:
a list or an empty class often does, an instance with fields does not.

```orbit
class Field {
    pub var v = 0
}
f := new Field()
sync f { }         # crash
```

**PoC:** [`poc/vm/vm-017-sync-instance-with-fields.orb`](poc/vm/vm-017-sync-instance-with-fields.orb)
*(confirmed live: the two controls pass, then the crash)*.

**Fix (suggested, verified by probe, then reverted):** in `MakeObject`:

```cpp
O_GET_MON(ret).store(nullptr, std::memory_order_relaxed);
```

`oobject.cpp:143`
allocates TypeInfos without `MakeObject`; a type used as a `sync` object was not
checked.

</details>

---

## VM-016: A native function reads its arguments from a VM stack that a hook it calls can reallocate
**Severity:** High (use after free: wrong values, wrong types, possible crash) · **Status:** FIXED (2026-12-03) · **Location:** `orbit/orbiter/vm.cpp:351` (`CallNative`), `orbit/orbiter/vmstack.cpp:52` (`VMStack::Grow`), users such as `orbit/orbiter/datatype/list.cpp:526` (`contains`), `:565` (`count`), `:634` (`index`), `orbit/orbiter/datatype/tuple.cpp:395` (`count`)
**Found:** 2026-11-02 · orbit c7c37a6 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-009

**Fix verified (confirmed live).** `CallNative` no longer hands a native a
pointer into the VM stack: it copies the arguments into a buffer of its own (on
the C stack, or on the heap for more than ten) and passes that, so a hook that
grows and reallocates the stack leaves it untouched. The values stay reachable
for the collector through the stack slots until the call returns. The PoC
passes.

<details><summary>Original report</summary>

`CallNative` passes a native function its arguments as `argv`, a pointer
into the VM stack:

```cpp
auto **args = (OObject **) (stack->stack + (regs->SP.reg - offset));

const auto result = func->shared->func(func, args, args[argc], args[argc + 1], argc);
```

A native that compares, hashes or prints an instance calls the instance's
hook (`equal`, `compare`, `hash`, `tostr`, `repr`) through
`Orbiter::EvalSync`, which runs it on the same fiber and the same stack. When
the hook needs more stack, `VMStack::Grow` reallocates the buffer
(`allocator.realloc`) and the old one is freed, but the native still holds
`argv` into it. Every read of `argv` after the first hook is a read of freed
memory:

```orbit
func deep(n) { return n == 0 ? 0 : 1 + deep(n - 1) }

class Key {
    pub var id
    pub init(id) { self.id = id }
    pub func equal(other) {
        deep(20000)                     # grows the stack: argv is left behind
        # ...allocations that reuse the freed block...
        return self.id == other.id
    }
}

[new Key(1), new Key(2), new Key(3)].contains(new Key(3))
# AttributeError: 'Number' object has no property 'id'
```

`list.contains`, `list.count`, `list.index` and `tuple.count` read
`argv[1]` again for every element, after the previous element's `equal`.
`dict.get` reads its default (`argv[2]`) after the lookup, which calls
`hash` and `equal`; it is exposed the same way, though the PoC did not catch
it reading a reused value. Any other native that reads `argv` after calling
a hook is too. Nothing goes wrong until the freed block is reused: without
the allocations in the hook the results are right, which is how it stayed
unnoticed.

**PoC:** [`poc/vm/vm-016-native-args-stack-growth.orb`](poc/vm/vm-016-native-args-stack-growth.orb)
*(confirmed live: the three checks fail 10 runs out of 10 with "'Number'
object has no property 'id'"; all pass when the hook does not grow the
stack, or grows it without reusing the block)*. Each case runs in a spawned
fiber so that it starts with a small stack; spawned fibers come from a pool
that keeps a grown stack, so a fourth case, or a case moved after them, may
not grow its stack at all and pass.

**Fix:** pass the native a copy of its arguments, not a pointer into the VM
stack.

</details>

---

## VM-015: A deferred call is lost when a panic unwinds its frame, and can resume its caller with the wrong code
**Severity:** High (cleanup silently skipped; the VM executes from a wrong address) · **Status:** FIXED (2026-11-08) · **Location:** `orbit/orbiter/vm.cpp:79` (`ExecDefer`), `:255` (`UnwindStack`), `:734` (`BEGIN`), `STRES`; `orbit/orbiter/fiber.h` (`IsPanicking`); `orbit/orbiter/panic.h`, `panic.cpp` (`HidePanic`/`ShowPanic`, `DiscardPanic`); `orbit/orbiter/module/builtin.cpp` (`panicking`)
**Found:** 2026-10-27 · orbit 749dab8 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-014

**Fix verified (confirmed live).** A panic is set aside while a deferred call
runs, and stays visible to the frames it belongs to. `UnwindStack` moves the
panic to the frame being unwound before running that frame's defers, so the
deferred call and everything it calls sit above it: frames at or below the
panic see it (`TEND` re-raises, a failing hook is reported), frames above do
not (a deferred function's calls, natives and property loads run normally). A
native deferred call, which runs in the unwound frame itself, gets the panic
hidden for its duration. A `trap` or `catch` inside a deferred call discards
only its own errors and leaves the outer panic pending, and `panicking()` is
true inside a deferred call. Point 3 no longer runs any code: a deferred call
returning into a frame being unwound goes straight to `ERROR`.

The PoC passes 43 of 43 checks, 300 runs with 8 in parallel, and 47 further
cases written to break it hold: deferred calls that sleep, block on a channel,
get preempted, consume a generator, run the GC, catch errors of their own,
raise a panic of their own; hooks with defers; defers at module level; a stack
overflow running a defer in each of 599,183 frames.

<details><summary>Original report</summary>

A `defer` must run however its frame is left. On a normal return it does;
when a panic unwinds the frame, `UnwindStack` pops the deferred call and
starts it (`ExecDefer`), but the call is lost in three ways, and in a fourth
shape it corrupts the caller:

```orbit
var log = []
func mark(t) { log.append(t) }
func fail() { panic Error(@Deep, "x") }
func f() { defer mark("f"); fail() }
trap f()          // log is still []
```

1. **The pending panic reads as a new failure.** The panic being unwound
   stays in `fiber->panic` while the deferred function runs. The VM detects a
   failed operation by looking for a pending panic (`if
   (fiber->IsPanicking()) goto ERROR` after a call, `panic.current_ !=
   nullptr` after a non-inline property load or store, `TEND`, ...), so the
   first such check in the deferred function jumps to `ERROR:` and its frame
   is unwound as if it had failed. A deferred function that calls a native
   (`log.append`, `io.print`) never gets past that call; one that only does
   arithmetic on a module variable runs (the PoC's control).
2. **The deferred frame is taken for the panicking frame.** `RaisePanic`
   records the panicking frame by its BP (`p->frame`), and `BEGIN` resumes
   unwinding when it enters a frame with that BP. `ExecDefer` places the
   deferred frame at `defer->SP + kStackPrologueOffset`. When the panic came
   from a callee called with no arguments, the callee's frame sat at exactly
   that BP, so the deferred function is sent to `ERROR:` before its first
   instruction.
3. **The caller resumes with the callee's code.** When `UnwindStack` moves to
   the caller it uses `PopStateNoCtxRestore` and copies the caller's
   `FiberContext` only when a handler is found, so `fiber->context` is still
   the callee's when the caller's defers run. `ExecDefer` saves that context
   with `PushState`; when the deferred function returns, `PopState` puts the
   callee's code back under the caller's BP, with IP set to the caller's
   `m_end`. `BEGIN` does not recognise the frame (its BP is not
   `panic->frame`), so the loop executes the callee's code from the caller's
   address: in the debug build it aborts on `assert(false)` for an unknown
   opcode, in a release build it runs whatever words are there. Reached when
   the deferred function survives points 1 and 2 (it makes no call, and the
   callee took arguments, so the BPs differ):

   ```orbit
   var count = 0
   func bump() { count += 1 }
   func fail_with(a, b) { panic Error(@Deep, "x") }
   func f() { defer bump(); fail_with(1, 2) }
   trap f()          // Assertion failed: (false), function eval, file vm.cpp
   ```

A panic not caught anywhere loses its defers the same way, before the
process exits. The behavior is the same with the VM at HEAD (`13f0ccd`);
the VM-014 fix only touches the root frame.

**PoC:** [`poc/vm/vm-015-defer-during-unwind.orb`](poc/vm/vm-015-defer-during-unwind.orb)
*(confirmed live: the two controls pass, six checks fail, and the file aborts at
point 3)*.

**Fix (suggested, not tried):** the three points need one design: an
unwinding that a deferred call can interrupt and resume.

- Resume by frame, not by BP: before `UnwindStack` starts a deferred call,
  set `panic->frame` to the frame being unwound (the one that owns the
  defer). Every frame the deferred call creates sits above that frame's SP,
  so none can have its BP until the deferred call has returned into it.
- Restore the caller's `FiberContext` whenever `UnwindStack` moves to a
  previous frame (`PopState` instead of `PopStateNoCtxRestore`, after the
  generator check that reads the old context), so a deferred call saves and
  restores the right code; the copy made when a handler is found becomes
  redundant.
- Hide the unwound panic while the deferred call runs, so the pending-panic
  checks see only a panic raised by the deferred call itself: for example
  detach the chain from `fiber->panic` into the frame being unwound and put it
  back when `BEGIN` resumes the unwinding there. A panic raised by the
  deferred function then has to be chained onto it (`CreatePanic` links
  `prev`, printed as "while handling"), and the detached chain has to stay
  reachable by the GC.

</details>

---

## VM-014: The end of a module pops a frame state from below the VM stack: intermittent SIGBUS at exit
**Severity:** High (out-of-bounds read; intermittent crash after the program has run) · **Status:** FIXED (2026-10-27) · **Location:** `orbit/orbiter/vm.cpp:255` (`UnwindStack`)
**Found:** 2026-10-27 · orbit 13f0ccd · environment not recorded · **Reproducibility:** always
**Related:** found while checking PARSE-027

**Fix verified (confirmed live).** `UnwindStack` stops at the root frame
before it looks at the barrier, so a frame with no saved state under it is
never popped. A probe log for a pop below the stack base stays silent on every
file under `ortest/` and the PoCs, on every `stdlib` import and on panics at
module level, in a function, in a hook and in a spawned fiber, where the old VM
fired at every module end; the two PoCs that crashed exit 0 in 1,200 runs, 8 in
parallel, against 3 SIGBUS in 600 before.

<details><summary>Original report</summary>

The root frame of a fiber started by the scheduler (`eval(fiber, 0)`,
`runtime.cpp:282`) runs with `BP == 0` and has no saved state under it: no
`PushState` precedes it. `Return` knows this and handles `BP == 0` on its own
(it moves IP to `m_end`). `UnwindStack` does not:

```cpp
while (regs->SP.reg > 0) {
    ...
    if (regs->BP.reg == barrier) {
        fiber->PopState();   // BP == barrier == 0: reads below the stack base

        return false;
    }
```

The dispatch loop falls into `ERROR:` when IP reaches `m_end`, so every
module that ends with `SP > 0` (a module-level `try`, a loop, any reserved
slot; the `io` module itself when imported) takes this branch, as does an
uncaught panic at module level. `PopStateNoCtxRestore` then reads IP, BP and
SP from the three words before `stack.stack`, and `PopState` copies a
`FiberContext` from below them into `fiber->context`. Usually that memory is
mapped and the garbage goes unnoticed, because the fiber is finished; when
the stack buffer starts right after an unmapped page the read faults
(`EXC_BAD_ACCESS code=2`, the address 8 bytes below a page boundary) and the
process dies with SIGBUS (exit 138) after printing all its output.

Backtrace of the faulting (scheduler) thread, caught under lldb:

```
orbiter::Fiber::PopStateNoCtxRestore  fiber.cpp:132
orbiter::Fiber::PopState              fiber.cpp:187
UnwindStack(fiber, barrier=0)         vm.cpp:256
orbiter::eval(fiber, barrier=0)       vm.cpp:2122
orbiter::Orbiter::Scheduler           runtime.cpp:282
```

At that moment the main thread is still in `FutureAwait` (`Orbiter::Eval`)
and the I/O loop thread is idle in `Orbiter::IOLoop`: the crash is not in
the event loop's cleanup.

**PoC:** none: the read only faults depending on where the stack buffer
lands, so a PoC would pass almost every time. Confirmed live with a probe log
in `PopStateNoCtxRestore` (`BP < kStackPrologueOffset`): it fires at the end
of `poc/vm/vm-009-exception-context-module-slot.orb` (`BP=0 SP=48`),
`poc/vm/vm-012-method-receiver-plain-call.orb` (`SP=80`) and
`ortest/operators/01_is.orb` (`SP=56`), and once more in each for the
imported `io` module (`SP=8`).

**Fix (suggested, verified by probe, then reverted):** pop only a
frame that has a saved state, as `Return` does:

```cpp
if (regs->BP.reg == barrier) {
    if (regs->BP.reg > 0)
        fiber->PopState();

    return false;
}
```

</details>

---

## VM-013: `CallNative` reads rest and kwargs above SP and pops only the counted arguments
**Severity:** Low (latent: no native is variadic or takes keyword arguments today) · **Status:** FIXED (2026-12-03) · **Location:** `orbit/orbiter/vm.cpp:351` (`CallNative`), callers `vm.cpp:318` (`Call`) and `vm.cpp:98` (`ExecDefer`)
**Found:** 2026-10-24 · orbit 5db5825 · environment not recorded · **Reproducibility:** not reproduced
**Related:** found while checking VM-011

**Fix verified (confirmed live, with a native declared variadic and taking
kwargs for the probe).** `CallNative` takes the base of the argument region
from its callers instead of recomputing it from SP; it reads the rest list and
the kwargs dict from the slots after the arguments only when the function
declares them, in the order the binder pushes them, and pops the whole region.

<details><summary>Original report</summary>

`CallNative` finds the arguments of a native function from SP and the bound
count alone, and hands the two slots after them to the native as the rest
list and the kwargs dict:

```cpp
const auto offset = argc * sizeof(void *);
auto **args = (OObject **) (stack->stack + (regs->SP.reg - offset));

const auto result = func->shared->func(func, args, args[argc], args[argc + 1], argc);
...
regs->SP.reg -= offset;
```

`ArgumentBinder::Bind` lays out a call as the counted parameters followed by
the rest list and the kwargs dict, which it pushes without counting them in
`StackArgs()` (`FinalizeRestArgs`, `FinalizeKwargs`). The two layouts disagree
whenever either slot is pushed:

- with no rest list and no kwargs dict on the stack (every call today),
  `args[argc]` and `args[argc + 1]` are the two slots **above** SP: stale
  values from earlier calls, or past the end of the stack buffer when the
  stack is full;
- with them pushed (a native declared variadic or taking `*kwargs`), `args`
  starts one or two slots too high, so every argument is read shifted, and
  `SP -= offset` leaves the uncounted slots on the stack, which corrupts the
  caller's frame the way a leaked argument slot does.

Nothing triggers it now: all 215 native functions and methods are declared
with `varargs` and `kwargs` false, so `Bind` never pushes the two slots for a
native (a rest list is consumed into the declared parameters or refused, a
kwargs dict is refused with `NO_KWARGS`), and no native reads its `rest` or
`kwargs` arguments. The first native that declares either would hit it.

**PoC:** none: not triggerable from Orbit while no native is variadic or takes
keyword arguments; verified by inspection (`CallNative`, `FinalizeRestArgs`,
`FinalizeKwargs`, and the `varargs`/`kwargs` flags of every `RUNTIME_FUNCTION`
and `RUNTIME_METHOD`).

**Fix:** take the base of the argument region from the caller and read the
rest list and the kwargs dict only when the function declares them.

</details>

---

## VM-012: A method called without a selector does not check its receiver
**Severity:** High (reads the wrong slots of a foreign object; SIGSEGV with a non-object) · **Status:** FIXED (2026-10-22) · **Location:** `orbit/orbiter/orbcall.cpp:128` (`ArgumentBinder::CheckReceiver`), `orbit/orbiter/orbcall.cpp:204` (`ArgumentBinder::Bind`)
**Found:** 2026-10-20 · orbit 4c03861 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** The receiver check runs in every call mode,
not only for selector calls: `CheckReceiver` finds `self` wherever the call
carries it (bound by currying, pushed by a selector, passed as the first
argument, or the first element of a rest list), and runs before a partial
application binds it, so a curried method's `self` can be trusted afterwards.
A method promoted by a decorator stays exempt, since the method it wraps
checks its own receiver. The error now names the class the method expects
("method call requires 'A' instance as receiver"), as native methods do. The
PoC passes 9 of 9, including the rest list, the pipe and the partial
application; with the check restricted to selector calls again four fail and
the number crashes.

<details><summary>Original report</summary>

A method is an ordinary function whose first parameter is `self`, and it can
be taken out of its class and called without a selector:

```orbit
get := A.get
get(new A())     // 4
```

`Bind` checks the receiver against the method's class only for a call in
`CallMode::METHOD`, the mode of a selector call:

```cpp
if (ENUMBITMASK_ISTRUE(mode, CallMode::METHOD) && !this->NormalizeMethod()) {
```

A call without a selector is not in that mode, so its first positional
argument becomes `self` with no check. The method's code reads `self` with its
own class's slot layout (the inline `self.x` path), so:

- an instance of an unrelated class is read at the wrong offsets:
  `get(new Other())` returns `Other`'s first slot as if it were `A.v`, with no
  error;
- a number as receiver crashes the process: `get(5)` is a SIGSEGV.

The first argument is not the only way in. A rest list (`add([o, 3]...)`) and
a pipe (`o |> add(5)`) deliver the receiver unchecked too, and so does a
partial application: `p := add(new Other())` has too few arguments, so `Bind`
returns a curried function holding the unchecked `self`. From then on that
`self` counts as bound: a selector call checks the bound value only against
the class of the method it calls through, and a decorator that returns such a
function has it installed as it is.

Native methods are not affected: `pcheck.cpp` checks `argv[0]` against the
owner type of every native method, whatever the call mode.

**Found** while weighing how a function promoted to a method by a decorator
should check its receiver: whether it can skip the check depends on the
methods it calls checking theirs, and a plain call of a method does not.

**PoC:** [`poc/vm/vm-012-method-receiver-plain-call.orb`](poc/vm/vm-012-method-receiver-plain-call.orb)
*(confirmed live: the four controls pass (right receiver, subclass, call
through an instance, a curried method with `self` bound), the unrelated
instance is accepted, and the number crashes)*.

**Fix (suggested, not tried):** check the receiver of a method in `Bind`
whatever the call mode, when `self` is not already bound by currying: in
`CallMode::METHOD` it is the receiver slot `NormalizeMethod` already looks at,
otherwise it is the first positional argument, or the first element of the
rest list when there are no positional arguments. The check has to come
before the partial-application branch of `Bind`, so that a `self` is checked
when it is bound; a curried method whose currying is not empty then had its
`self` checked by the call that bound it.

</details>

---

## VM-011: A method called through its type receives the type as its receiver
**Severity:** High (a normal call form is refused; a type object passes as `self` and is read with an instance layout) · **Status:** FIXED (2026-10-22) · **Location:** `orbit/orbiter/orbcall.cpp:228` (`ArgumentBinder::Bind`), `orbit/orbiter/orbcall.cpp:138` (`ArgumentBinder::CheckReceiver`)
**Found:** 2026-10-16 · orbit a03e649 · environment not recorded · **Reproducibility:** always
**Related:** found while checking IR-011

**Fix verified (confirmed live).** Both halves. A type used as selector is
not a receiver: when the pushed slot holds a type object and the callee is not
a method of a metatype, the slot is dropped and the first explicit argument
is checked as in any other call; the test is on the selector, so methods
promoted or curried from another class work through their class too. And a
type object is `self` only for a method of a metatype (none has methods
today). Later a selector call always pushes its base, and the binder alone
decides whether to drop it. The PoC passes 12 of 12 (calls through a class, a
subclass and a builtin type; `D.get(new P())` runs; `P.get()` is a partial
application; `D.who()` no longer returns the class; `get(D)` is refused), and
`ortest/decorators/04_decorator_objects.orb` gained the two decorated methods
called through their class. The work also found OBJ-004.

<details><summary>Original report</summary>

`Type.method(obj, args...)` should run `method` with `obj` as its receiver,
as the same method taken into a variable does (`m := Type.method; m(obj)`,
which works). Instead it is refused, for classes and builtin types alike:

```
P.get(p)            -> TypeError: method call requires 'P' instance as receiver
List.append(l, 3)   -> TypeError: method call requires 'List' instance as receiver
```

A selector call emits `PUSHIF`, which pushes the selector's base as the
receiver whenever the callee is a method. Here the base is the type object, so
the type is pushed and `obj` becomes the first ordinary argument;
`CheckReceiver` then checks the type object against `owner_type` and refuses
it. The explicit receiver never takes the receiver's place.

The maintainer confirmed that this is a defect: calling a method through its
type is meant to work, with the first argument as the receiver.

**Second half: a type object passes as `self`.**
`CheckReceiver` treats a receiver that is not an instance as a type and checks
it through `O_GET_TYPE`, which for a `TypeInfo` is its superclass. So a
subclass is accepted as `self` for every method of its superclass:

```orbit
class P { pub var v = 5; pub func get() { return self.v }; pub func who() { return self } }
class D : P { }

D.who()        // ok<D>: self is the class D
D.get()        // reads self.v out of the type object with P's layout, no error
get := P.get
get(D)         // the same, without a selector
```

No method takes a type as `self` on purpose: `Class` and `Type` have no
methods. Instrumenting the check over every `ortest` suite and PoC showed type
receivers in two files only, both expecting the refusal (this PoC and
`poc/vm/vm-004-trap-bind-error-argpos.orb`, which uses `K.get(42)` to raise a binding
error).

**Decided (maintainer):**

- `P.get()` with no receiver left is a partial application, as
  `get := P.get; get()` is, not an error;
- the receiver is checked against the method's class, not against the type
  used as selector: `D.get(new P())` runs.

**PoC:** [`poc/vm/vm-011-method-through-type.orb`](poc/vm/vm-011-method-through-type.orb)
*(confirmed live: both controls pass, the five calls through a type are
refused, as are `D.get(new P())` and `P.get()`, and `D.who()` and `get(D)`
accept the class as `self`; a receiver of the wrong type is refused, as it must
stay)*.

**Fix (suggested, not tried):** two parts.

1. In `Bind`, not in `PUSHIF`. A selector call always counts a receiver slot
   (`arguments = n + 1`); `PUSHIF` pushes it only for a method, and `Bind`
   infers it was pushed from the same `IsMethod()`. If `PUSHIF` skipped the
   push for a type base, `Bind` could not tell and would read a caller's slot
   as `self`. So `PUSHIF` stays as it is, and in the `CallMode::METHOD` block
   of `Bind`: when the pushed receiver is a type object and the method belongs
   to it or to a supertype (`IsTypeExtends(base, owner)`), drop that slot
   (move the explicit arguments down by one, then decrease SP and
   `stack_args`) before `base_sp` is fixed. `CheckReceiver` then sees the
   first explicit argument, as in any other call. This covers classes,
   subclasses, traits (`T.m(obj)`) and natives (`List.append(l, 3)`).
2. In `CheckReceiver`, drop the `O_GET_TYPE` branch: a type object is not a
   valid receiver, except for a method of `Class` or `Type` (none exists
   today; the rule covers them if they come).

`poc/vm/vm-004-trap-bind-error-argpos.orb` keeps working: `K.get(42)` then has `42`
as its receiver, which is refused.

</details>

---

## VM-010: A curried call drops its named arguments and `*kwargs`
**Severity:** Medium (silent wrong result: the final call runs with the defaults) · **Status:** FIXED (2026-12-12) · **Location:** `orbit/orbiter/orbcall.cpp:45` (`ArgumentBinder::CreateCurrying`), `orbcall.cpp:158` (`ExpandDefaultArgs`), `orbcall.cpp:196` (`FinalizeKwargs`), `orbit/orbiter/datatype/function.cpp:268` (`FunctionNew`, the method clone)
**Found:** 2026-10-16 · orbit a03e649 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** A curried function keeps, next to its
positional arguments, the defaults with the values its calls named and a copy
of its `*kwargs`; a chain of curried calls adds them up, and the completing call
reads them, so the last value given for a name wins. The same refusals as a full
call apply, the callee gets its own copy of the keyword dict, and the clone made
when a decorator's result becomes a method keeps both.

**Precedence (maintainer's decision):** the last value given for a name wins:
`m(b=23)(1, b=24)` on `func m(a, b=5)` binds `b = 24`. Within one call,
`*kwargs` wins over a named argument: `h(1, 2, c=9, *{"c": 7})` binds `c = 7`.

A required parameter given by name on a function with defaults was still
ignored, by the full call as well: filed as VM-029. The PoC passes; feature
suite: `ortest/calls/03_currying_named_kwargs.orb`.

<details><summary>Original report</summary>

When a call has fewer positional arguments than the function's arity, `Bind`
returns a curried function instead of calling it. The curried function is
built from the positional arguments alone:

```cpp
this->fiber->vm.regs.RR.reg = (PtrSize) FunctionNew(this->func, this->ArgsBase(), this->stack_args).get();
```

The named arguments (`r10`, `nargs`) and the keyword dict (`r12`, `kwargs`) of
that call are not saved anywhere, and nothing reports it. When the curried
function is completed, the function sees its defaults again:

| Call | Result | Expected |
|---|---|---|
| `g(1, c=9)(2)` on `func g(a, b, c=5)` | 125 | 129 |
| `g(c=9)(1, 2)` | 125 | 129 |
| `kw(1, *{"x": 1})(2)` on `func kw(a, b, *rest)` | `rest` is `{}` | `{"x": 1}` |

The same full calls, with every positional argument given, are right.

**Why it matters now.** Decorators lean on currying for the case of a
decorator configured once and applied many times: with the decorated function
as the first parameter (`func times(f, n=2)`), `by7 := times(n=7)` should be a
decorator waiting for the function, and `@[by7]` should apply `times(f, n=7)`.
Today `@[by7]` applies `times(f)` with the default `n=2`.

Related, to be decided along with the fix: only a parameter with a default can
be named (by design, see `ortest/calls/01_argument_passing.orb`), but naming a
**required** one is not refused. `g(1, b=2)` on `func g(a, b)` takes the same
currying path, drops `b=2`, and returns a curried function where an error
(or a bound `b`) would be expected. A name the function does not have at all
is refused (`'g' does not accept named arguments`).

Found while discussing pre-configured decorators with the maintainer.

**PoC:** [`poc/vm/vm-010-curry-named-args.orb`](poc/vm/vm-010-curry-named-args.orb)
*(confirmed live: the three controls pass, the five curried checks fail)*.

**Fix (suggested):** keep the call's `nargs` and `kwargs` in the curried
function next to the positional arguments, and merge them into the completing
call, the last value given for a name winning. The required-parameter case needs its own rule:
either refuse the name, or let a named required parameter count towards the
arity.

</details>

---

## VM-009: An exception context dangles once the VM stack is reallocated
**Severity:** High (use after free; crash, or silent reads of freed memory) · **Status:** FIXED (2026-10-16) · **Location:** `orbit/orbiter/vm.cpp:1962` (`TARGET_OP(TBGIN)`), `orbit/orbiter/vmstack.cpp:36` (`VMStack::Grow`), `orbit/orbiter/excstack.h` (`ExPtrContainer`)
**Found:** 2026-10-15 · orbit 568069f · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-004

**Fix verified (confirmed live).** `CP` and the link to the previous context
are offsets from the stack base, like `SP` and `BP`, and become pointers only
where a context is read or written. The offset is biased by one, because a
context can really sit at offset 0 (the module frame's first slot) and 0 must
still mean "no context"; each detail of the encoding has a check that fails
without it. The stack-move PoC passes 8 of 8, with checks for two contexts in
one frame across a growth and for a pending `return` replaced by a `break`
after a growth, and two new PoCs cover a context in the module's slot 0 and a
panic with no handler. An audit of other absolute stack addresses found the
frame prologue safe; a native's argument pointer held across a callback that
grows the stack was later filed as VM-016.

<details><summary>Original report</summary>

`TBGIN` builds a `try` or `trap` context inside the stack buffer and keeps its
**absolute** address:

```cpp
const auto location = stack->stack + (regs->BP.reg + slot);
const auto ctx = new(location)ExceptionContext((ExceptionContext *) regs->CP.reg, ...);
regs->CP.reg = (PtrSize) ctx;
```

That address lives on in `CP` and in the `prev` link of every context opened
after it. Growing the stack is a `realloc`, which may move the buffer, and it
does: under lldb the first growth, from 16 KB to 21 KB, moved it from
`0x7548c0c010` to `0x7549060010`. `SP` and `BP` are offsets into the buffer and
follow it; `CP` and `prev` are pointers and keep pointing into the freed block.

- **A context in every frame crashes.** A recursion that opens a `trap` in each
  frame dies with `SIGSEGV` in `TEND` (`ExPtrContainer::action` on a null
  context) at a depth between 500 and 1,000, the first growth of the stack.
- **A single context above a deep recursion only seems to work.** `trap deep(0)`
  over 50,000 frames returns the right value, but at its `TEND` under lldb
  `CP` was 8 MB below the live buffer: it reads the freed block, which happens
  to be intact.

Not a regression from the VM-007 fix: the crash reproduces identically with the
old `Grow`, since the stack has always grown by `realloc`.

**PoC:** [`poc/vm/vm-009-exception-context-stack-move.orb`](poc/vm/vm-009-exception-context-stack-move.orb)
*(confirmed live: SIGSEGV at the third check; the same file at a depth of 300,
where the stack never grows, prints `ALL TESTS PASSED`)*.

**Fix (suggested, not tried):** keep `CP` and the `prev` links as offsets from
the stack base, as `SP` and `BP` already are, and turn them into pointers only
where a context is read or written. Rebasing every live context inside `Grow`
would also work, but it has to find all of them, saved frames included, and
anything else that stores an absolute stack address would still be wrong.
Worth auditing at the same time for other absolute pointers into the stack
held across a call (the frame prologue saves `Context | SP | BP | IP`).

</details>

---

## VM-008: `PUSHIF` reads a type object as a Function
**Severity:** High (undefined read; confirmed live as a corrupted call) · **Status:** FIXED (2026-10-15) · **Location:** `orbit/orbiter/vm.cpp:1417` (`TARGET_OP(PUSHIF)`)
**Found:** 2026-10-14 · orbit 9d17e10 · environment not recorded · **Reproducibility:** always
**Related:** found while checking VM-004

**Fix verified (confirmed live).** `PUSHIF` asks the callable that
`ResolveCallable` returns, not the original target. The other half of the
question holds: the five builtin types with a constructor (`Bytes`, `Set`,
`Error`, `Chan`, `Context`) build it as a plain function, never as a method,
and an Orbit class has no constructor to be called through, so no receiver is
pushed and the binder agrees. The new PoC calls each of those types through a
selector and compares the result with a direct call. The defect is now
confirmed live, not only by inspection: with the old `PUSHIF` the bytes near
the name `Error` read as a method flag, and a refused call handed the callee
the wrong object in place of its first argument.

<details><summary>Original report</summary>

A method-style call (`obj.attr(...)`) first runs `PUSHIF METHOD`, which pushes
the receiver only when the target is a method:

```cpp
if (ResolveCallable(fiber->isolate, (Function *) target) == nullptr)
    goto ERROR;

if (!((Function *) target)->shared->IsMethod()) {
    DISPATCH;
}
```

`ResolveCallable` accepts two kinds of target: a Function, and a type object
with a constructor, which it resolves to that constructor. The test that
follows ignores the resolution and casts the original target. For a type object
`((Function *) target)->shared` is `TypeInfo::name`, a `const char *`, so
`IsMethod()` reads the `kind` flags of a `FuncShared` that is really the bytes
around the type's name, and pushes the receiver or not according to them.

**PoC:** none. The one shape checked, a builtin type reached through a selector
(`h.t(len=4)` with `h.t = Bytes`), happens to read a clear bit and behaves; the
outcome depends on the bytes near each name, so a reproducer would test the
memory layout, not the defect. Found *by inspection* while verifying VM-004.

**Fix (suggested, not tried):** test the resolved callable,
`auto *callee = ResolveCallable(...); ... if (!callee->shared->IsMethod())`.
Then check that a constructor reached through a selector binds its receiver the
way `Bind`'s `NormalizeMethod` expects.

</details>

---

## VM-007: Past about 510,000 frames, every call reallocates the whole stack
**Severity:** High (a bottomless recursion hangs for minutes instead of raising a stack overflow) · **Status:** FIXED (2026-10-15) · **Location:** `orbit/orbiter/vmstack.cpp:36` (`VMStack::Grow`)
**Found:** 2026-10-14 · orbit 9d17e10 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** When the 30% step would cross the limit,
the stack takes everything that is left in one step, and refuses only when even
that is not enough for the request. Every depth across the old cliff now
answers in about 0.2 s, and the deepest recursion that fits is unchanged (the
whole 32 MB is still usable). The PoC passes in 1.2 s.

<details><summary>Original report</summary>

```cpp
auto increment = std::max(size, (this->capacity * kStackGrowthFactor) / kStackGrowthScalingFactor);

if (this->capacity + increment >= this->limit) {
    increment = size;
    ...
}
```

The stack grows by 30% a step until that step would cross `kMaxStackSize`
(32 MB). From then on each growth is exactly the bytes asked for, so every new
frame in the last stretch before the limit reallocates, and may copy, a stack
of about 31 MB. A recursion through that stretch is quadratic:

| depth (one-argument function) | time |
|---|---|
| 400,000 | 0.19 s |
| 510,000 | 0.19 s |
| 520,000 | > 15 s (CPU-bound) |
| bottomless | minutes before the stack overflow error |

The limit itself is right, and so is the error at the end of it; only the way
there is wrong. The hang in the original VM-004 report was this stretch,
reached by leaked argument slots instead of by frames.

**PoC:** [`poc/vm/vm-007-stack-growth-near-limit.orb`](poc/vm/vm-007-stack-growth-near-limit.orb)
*(confirmed live: times out after 30 s)*.

**Fix (verified by probe, then reverted):** when the 30% step would cross the
limit, grow to just below the limit in one step:
`increment = std::max(size, this->limit - this->capacity - 1)`.

</details>

---

## VM-006: `!x` disagrees with `if x`: integers always negate to true, falsy objects to false
**Severity:** High (silent wrong boolean, and wrong branch in `if !x`) · **Status:** FIXED (2026-10-14) · **Location:** `orbit/orbiter/vm.cpp:980` (`TARGET_OP(NOT)`)
**Found:** 2026-10-14 · orbit d2df83f · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** `NOT` asks the same question as the
conditional jumps and the ternary (`IsTrue`): `!3` is false and `if !n` with
`n = 3` skips its branch, while `!""`, `![]`, `!{}`, `!b""` and `!` of an error
Result are true. The rest of the path was checked as the report asked: `!=` and
`!==`, lowered to `NOT(EQ)`, are unchanged since `EQ` yields a boolean; the
optimizer folds nothing involving `!`; and every `!` in the stdlib applies to a
boolean, so no stdlib code relied on the defect. The PoC passes 13 of 13.

<details><summary>Original report</summary>

The `NOT` opcode decides truth on its own instead of asking `IsTrue`, which is
what the conditional jumps (`JF`, `JT`) and the ternary use:

```cpp
ACCESS_REG_DST(instr) = ((MSize) value == kOddBallTRUE || O_IS_OBJECT(value))
                            ? kOddBallFALSE
                            : kOddBallTRUE;
```

Only `true` and heap objects count as true here. `IsTrue` (`oops.cpp:467`)
treats an SMI as true when it is not zero and lets a heap object answer through
its type's `to_bool`. The two disagree in both directions:

```orb
n := 3
if !n { ... }          // taken: !3 is true
!1                     // true
!""  ![]  !{}  !b""    // false, though each is false to a conditional
!(trap boom())         // false, though an error Result is false to a conditional
```

Every other case checked agrees: `nil`, `false`, `true`, `0`, non-empty
containers, an ok Result.

**Found** while writing the IPV6ONLY checks of `ortest/net/`: a check written
as `check_true(name, !!r)` on an error Result passed for the wrong reason. The
suites use `r ? true : false` instead.

**PoC:** [`poc/vm/vm-006-not-truthiness.orb`](poc/vm/vm-006-not-truthiness.orb) *(confirmed
live: 6 of 13 checks fail)*. Each check compares `!x` with
`x ? false : true`.

**Fix (suggested, not tried):** `ACCESS_REG_DST(instr) = BOOL_TO_OBOOL(!IsTrue(value))`.
Then check whether the compiler folds or rewrites `!` anywhere else (constant
folding in `optimizer.cpp`, `if !x` lowered to a jump), and audit the stdlib
for code written around the current behaviour.

</details>

---

## VM-005: Integer literals of 2^32 and more load as their value shifted right by 32
**Severity:** High (silent wrong value for a whole range of integer literals) · **Status:** FIXED (2026-10-14) · **Location:** `orbit/orbiter/vm.cpp:1267` (`TARGET_OP(LDIMM)`)
**Found:** 2026-10-14 · orbit d2df83f · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** The `LDIMM` chunk is widened to 64 bits
before it is shifted into place. The PoC builds every expected value at run
time, so it compares the two paths rather than two copies of the same literal;
checked by hand as well against the edges of the range `LDIMM` serves (`2^32`,
`2^48`, the last SMI `2^61 - 1`, the first value past it, their negatives and
hexadecimal spellings). The PoC passes 7 of 7.

<details><summary>Original report</summary>

An integer literal small enough to be an SMI but at least 2^32 loads as the
wrong number, with no diagnostic:

```orb
io.print(4294967295)        // 4294967295   correct
io.print(4294967296)        // 1            expected 4294967296
io.print(1099511627776)     // 256          expected 2^40
io.print(281479271677953)   // 65537        expected 2^48 + 2^32 + 1
io.print(0x100000001)       // 1
io.print(-4294967297)       // -1
```

The same values computed at run time (`65536 * 65536`) are correct, and so are
literals beyond the SMI range (`0x7FFFFFFFFFFFFFFF`), which go through the
constant pool. Only `LDIMM` is involved.

`Builder::LoadImmediate` splits a literal wider than 16 bits into 16-bit
chunks, each an `LDIMM` carrying its chunk and a shift count, and the VM ORs
them together:

```cpp
const auto imm = FETCH_IMM(instr);           // (instr) & 0xFFFFu: a 32-bit unsigned int
...
REG_N(dst) = shift == 0 ? O_TO_SMI(imm) : O_TO_SMI(O_FROM_SMI(REG_N(dst)) | (imm << (16 * shift)));
```

`imm << (16 * shift)` is computed in 32 bits. For the chunk of bits 32-47 the
shift is 32, which is undefined behaviour in C++; for bits 48-63 it is 48. On
ARM64 the hardware takes the count modulo 32, so the third chunk lands on bits
0-15 and the fourth on bits 16-31, which is every observed value above. Other
targets may produce something else again. The encoding and the compiler are
right; the decoder is not.

**Found** while testing the bind flags of `::orbit::net`: a check meant to pass
`0x100000001` (2^32 + 1) received `1`, which is `REUSEADDR`, and the bind
succeeded.

**PoC:** [`poc/vm/vm-005-ldimm-wide-literal.orb`](poc/vm/vm-005-ldimm-wide-literal.orb)
*(confirmed live: 6 of 7 checks fail)*.

**Fix (verified by probe, then reverted):** widen before shifting,
`((MSize) imm << (16 * shift))`.

</details>

---

## VM-004: A call that fails while binding its arguments leaves them on the stack
**Severity:** High (silent wrong arguments in the enclosing call; unbounded stack growth that ends in a hang) · **Status:** FIXED (2026-10-14) · **Location:** `orbit/orbiter/orbcall.cpp:166` (`ArgumentBinder::Bind`)
**Found:** 2026-10-14 · orbit d2df83f · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** `Bind` leaves the stack as it found it on
every way out that refuses the call: the shared failure path restores SP to
the base of the call's arguments, and the two refusals that come before that
base exists (a callee that is not callable, a receiver of the wrong type) pop
what the caller pushed themselves. `SPWN`, `DEFER` and `EvalSync` bind through
the same function, so they get the restore too. The PoC, rewritten to cover
every refusal reachable from Orbit code, passes 20 of 20 in 1.1 s: fourteen
shapes in argument position (too many arguments, not callable, wrong
receiver, a spread, named and keyword arguments refused, a native callee, a
`spawn`) and 150,000 refusals in a loop for each way out. The hang in the
report was this leak meeting VM-007. Writing the PoC also found VM-008 and
IR-010.

<details><summary>Original report</summary>

When `ArgumentBinder::Bind` refuses a call, too many positional arguments
being the case reproduced, the arguments already pushed for that call stay on
the stack. Nothing restores SP to `ArgsBaseSP()`. Every other exit path does,
since VM-002, because it leaves through a frame whose prologue records that SP;
a binding failure leaves **before any frame exists**, so that mechanism never
runs. Under `trap` the catch edge resumes in the caller with SP still above the
dead arguments, and two things follow.

**Wrong arguments.** Used as an argument, the trapped call's result is pushed on
top of the leftovers, and the enclosing callee reads its parameters from the
top of the stack:

```orb
func one(a) { return a }
func show(a, b, c) { io.print(a, "|", b, "|", c) }

show("A", "B", trap one(1, 2))      // 1 | 2 | error      expected A | B | error
show("A", trap one(1, 2), "C")      // 2 | error | C      expected A | error | C
```

The corruption reaches further out than the call that holds the `trap`: in the
PoC, the label argument of the `check(...)` wrapping that call is overwritten
too. A native callee fails the same way
(`trap net.parse("1.2.3.4", 1, @INET, 9)`). A failure inside the callee's body
(`trap boom(1)`) and a `trap` in assignment position both read correctly.

**Stack growth.** Assignment position reads correctly but still leaks the slots
on every failure. A loop running `r := trap one(1, 2, 3, 4, 5, 6, 7, 8)` reaches
400,000 iterations in 0.7 s, then **hangs** before 600,000. The same loop with
`trap boom(1)` or `trap one(1)` runs 1,000,000 iterations in under 1 s. That
the process hangs, rather than reporting a stack overflow, may be a defect of
its own and is worth checking once the leak is gone.

**Found** while writing `ortest/net/05_udp_datagrams.orb`:
`io.print("label", trap h.send(b"x", addr))` printed the address where the label
should have been (`to` is keyword-only, so the call fails in the binder).

**PoC:** [`poc/vm/vm-004-trap-bind-error-argpos.orb`](poc/vm/vm-004-trap-bind-error-argpos.orb)
*(confirmed live: 4 of 6 checks fail; the two controls pass)*.

**Fix (suggested, not tried):** on `CallResult::ERROR` from `Bind`, restore SP
to `binder.ArgsBaseSP()` before `goto ERROR`, so that a refused call leaves the
stack as it found it, which is what a call that returns already does. Check the
other callers of `Bind` (`SPWN`, `DEFER`, `runtime.cpp:536`) for the same
pattern, and whether the callee slot and any receiver below `ArgsBaseSP()` need
popping too.

</details>

---

## VM-003: `break` out of a `try` block is silently ignored
**Severity:** High (silent wrong control flow, no diagnostic) · **Status:** FIXED (2026-10-05) · **Location:** `orbit/liftoff/ir/jblock.cpp:94` (`FindLabeledBlock`), `orbit/orbiter/vm.cpp` (`TARGET_OP(TEND)`)
**Found:** 2026-10-01 · orbit 848b39e · environment not recorded · **Reproducibility:** always
**Related:** same root cause as IR-008

**Fix verified (confirmed live with the PoC and the new
`ortest/exceptions/01_abrupt_exit.orb`).** The cause was in the compiler, not
in the VM: an unlabelled jump target resolved to the innermost jump block,
which inside a `try` is the `try` itself, so the `break` left the `try` and the
loop went on, and no pending action was ever emitted. It now resolves only to
a loop, as the labelled case already did. Two VM defects surfaced once the
jumps reached the VM and were fixed in the same pass: `TEND` re-entered its
own `finally` when propagating an action, and a new pending action was OR-ed
with the old one instead of replacing it. The semantics, pinned by the suite:
an abrupt completion inside a `finally` replaces the pending one, as in Java.
IR-008 was the `continue` spelling of the same cause and closed with it.

<details><summary>Original report</summary>

A `break` whose loop is outside the enclosing `try` does not leave the loop. It
raises nothing and prints nothing: the loop simply runs to completion.

```orb
var n = 0
for var i in [1, 2, 3, 4, 5] {
    try {
        if i == 3 { break }
        n += 1
    } catch e {
        n += 100
    }
}
// n == 4, expected 2
```

The machinery is in place and only the last step misses. `irbuilder` emits a
`TSPA` with `PendingAction::BREAK` and packs the target block's offset into the
operand (`GetJBlockEnd`), `TEND` reads the pending action and does
`JMP_TO(target)` with `target = ctx->ret_pops`. That jump lands somewhere that
resumes the loop instead of leaving it.

**Not a regression** from the `ExceptionContext::SP` work: verified by building
both revisions and running the reproducer above, which prints `n = 4` on each.
Note, however, that the writes to `ret_pops` are now commented out (see the
**Dead field** note under VM-002),
so whoever fixes this has to restore a way to carry the target offset first: the
value `TEND` reads today is whatever the stack slot last held.

**PoC:** none filed; the ten lines above reproduce it directly *(confirmed
live)*. A PoC belongs here once the fix lands, together with the `continue`
half tracked as IR-008.

**Fix:** carry the `TSPA` operand through to `TEND` again (a field of its own
rather than the overloaded `ret_pops`), and confirm the offset it jumps to is
the loop's exit block. See also IR-008: the `continue` spelling of the same
construct does not even compile.

</details>

---

## VM-002: A deferred control transfer in argument position overwrites the enclosing call's arguments
**Severity:** High (silent wrong arguments; writes below the argument region when the inner call has more arguments than the outer has pushed) · **Status:** FIXED (2026-10-01) · **Location:** `orbit/orbiter/fiber.cpp` (`PushState`, `PopStateNoCtxRestore`)
**Found:** 2026-09-30 · orbit 0a5bf65 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** Both halves went away at once, and neither
was fixed where it was reported: the stack pointer is no longer derived on the
way out of a frame but recorded on the way in. The call frame prologue saves
the bottom of the call's argument region next to BP and IP, and returning from
a frame restores it on every exit path, the catch edge of a trapped panic and
a `return` through a `finally` included. The saved value is fixed by the
binder before it pushes anything itself, not derived from the argument count,
since the binder pushes slots it does not count. The return-path counts left
dead by the change were removed. The PoC passes.

<details><summary>Original report</summary>

When a `trap` expression is passed **as an argument to a call** and the trapped
expression **panics**, the panicking call's own arguments end up in the slots
the enclosing call has already pushed. The outer callee runs with values it was
never passed.

```orb
func boom2(x, y) { panic Error(@X, "no") }
func show(a, b, c, d) { io.print(a, b, c, d) }

show("A", "B", trap boom2(10, 20), "D")    // a=10  b=20  c=error  d="D"
```

The damage scales with the arity of the trapped call, and is positional rather
than a clean overwrite (`seen4` prints `a|b|d`):

| trapped call | expected | observed |
|---|---|---|
| `trap boom1(11)` | `A\|B\|D` | `B\|11\|D` |
| `trap boom2(10, 20)` | `A\|B\|D` | `10\|20\|D` |
| `trap boom3(1, 2, 3)` | `A\|B\|D` | `2\|3\|D` |

The last row is the reason for the severity: two arguments had been pushed and
three were written over them, so one write landed **below** the enclosing call's
argument region, into whatever the frame keeps there. The PoC survives it, which
is luck, not safety.

Three controls narrow it down, and all three are green:

- the identical shape with a call that **returns normally** (`trap sum2(10, 20)`)
  binds every argument correctly, so this is the catch edge and not the
  argument-push sequence by itself;
- `trap` over a non-call, and a plain nested call in the same position, are both
  correct;
- `trap` in **assignment** position (`r = trap boom2(10, 20)`, the form every
  existing suite uses) is correct, which is why `ortest/calls/01_argument_passing.orb`
  has never caught it: it only ever traps into a variable.

**Hypothesis** (not confirmed against the bytecode): on the catch edge SP is not
restored to the enclosing call's argument cursor, so the inner call's pushes are
laid down from the wrong base. Same family as VM-001, which was the previous
SP-restoration defect on this path; the fix there deliberately stopped touching
SP at all, and an argument cursor belonging to a call that is still being built
is a case that fix does not cover.

**PoC:** [`poc/vm/vm-002-trap-argpos-clobber.orb`](poc/vm/vm-002-trap-argpos-clobber.orb)
*(confirmed live: 3 of 8 checks fail)*. Found while writing `ortest/net/`, where every refusal
check had the shape `check_error(name, trap sock.recv(-1), kind, substr)` and
the failing test printed a corrupted label; all 41 sites there were rewritten to
hoist the `trap` into a variable first.

**Fix:** restore SP on the catch edge to the cursor of the call currently being
assembled, not to the frame's base, so the arguments already pushed for it stay
reserved. Then drop the hoisting workaround in `ortest/net/` and let those
suites use `trap` inline again.

</details>

---

## VM-001: Spill slots clobbered after a trapped panic (SP rewound to end of exception block)
**Severity:** High (silent wrong-value reads after any `trap` that actually catches) · **Status:** FIXED (2026-07-08) · **Location:** `orbit/orbiter/vm.cpp` (`UnwindStack`, catch branch)
**Found:** 2026-07-08 · orbit a158c55 · environment not recorded · **Reproducibility:** always

**Fix verified (confirmed live).** On catch, `UnwindStack` no longer rewinds
SP to the end of the exception block, a leftover of the old trap system that
assumed the block was the top of the frame: spill slots are allocated above
it, so the first push after the catch overwrote one. SP is left where the
frame-pop loop put it, with the whole prologue still reserved. The allocator
needed no change. The PoC passes.

<details><summary>Original report</summary>

**Reproducer (minimal):**

```orb
import "io"

func boom() { panic Error(@X, "no") }

e := trap boom()

io.print("first")     # ok
io.print("second")    # AttributeError: 'Bytes' object has no property 'print'
```

After a panic is **caught** by `trap`, the *second* global access that follows
reads a stale value: `io` resolves to a leftover `Bytes` (plausibly
`io.print`'s own argument-conversion buffer from the first call). Variants:

```orb
# any callable global after the trap:
func hello() { return "hello" }
e := trap boom()
io.print(hello())   # TypeError: invalid call to a non-callable object('String')
```

- A single global access after the trap is fine; it's from the second one on
  that values are wrong.
- `trap` over a call that does **not** panic is fine (baseline passes).
- The panicking function needs no arguments; any trapped panic triggers it.
- First observed as `regex.Pattern.replace` tests failing *after* an earlier
  `trap p.replace(...)` TypeError test in the same script.
- A spurious extra newline is printed by the first `io.print` after the trap:
  corruption is already present at that point, it just doesn't crash yet.

**Root cause:** on catch, `UnwindStack` rewinds SP to the **end of the
ExceptionContext block**:

```cpp
regs->SP.reg = ((unsigned char *) (regs->CP.reg + sizeof(ExceptionContext))) - stack->stack;
```

LinearScan spill slots are allocated in the prologue *above* the exception
block, so the first SP-relative `PUSH` after the catch writes its argument into
a BP-relative spill slot, and the next `SKLDR` reloads the pushed value (a
String or Bytes) instead of the spilled one.

**PoC:** [`poc/vm/vm-001-trap-unwind-sp.orb`](poc/vm/vm-001-trap-unwind-sp.orb).

**Fix:** do not touch SP on catch: the frame-pop loop already leaves it at the
caller's value, with the whole prologue still reserved.

</details>

---
