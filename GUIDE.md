# issuelog: issue tracking guide for agents and humans

This guide defines how a project finds, records, verifies and reports its bugs.
It is written to be read by AI agents before they file or change anything, and
it works just as well for people. Follow it exactly so the reports stay
consistent and machine-mergeable, whether one person writes them or many
agents work in parallel.

> **In short:** test before you claim, reproduce before you file. One Markdown
> file per component, one stable ID per finding, a status that only moves
> forward, a runnable PoC per finding, and an index that matches
> reality. Report what you saw, how you saw it, and what you did not check.

---

## 0. Getting started

issuelog is a template: copy it into your project, look at the guided
example, remove it, fill in the profile.

1. **Copy** this directory into your repository, usually as `issues/`
   (*embedded* layout), or into a repository of its own (*standalone*
   layout, §1.1). That directory is `TRACKER_DIR` below.
2. **Read the guided example**: `wordcount.md`, its code in
   `example_project/` and its PoCs in `poc/wordcount/`. It shows an open, a
   fixed and a wontfixed finding, the README entries they produce, and a PoC
   that passes next to one that fails. Run `python tools/il.py run` and
   `python tools/il.py check` to see the tools at work on it, then
   `python tools/il.py site` and open `site/index.html` to see the status page.
3. **Remove the example for good** before tracking real issues:
   `python tools/il.py init --name "<your project>"`. It deletes the files
   listed in `example-manifest.txt`, removes the example's README entries and
   puts the project name in `README.md` and `issuelog.ini`. Run from a
   terminal, it also asks for the layout (or pass `--layout`) and, for a
   standalone tracker, where the target is. `check` warns while the example
   is still there.
4. **Fill in `issuelog.ini`** (§1): how to build, how to run a PoC, which
   paths are protected, whether agents may commit.
5. **Point your agents here**: add to the project's `AGENTS.md` (or
   equivalent) a line such as "Bugs are tracked in `issues/`: read
   `issues/GUIDE.md` before filing or changing one."

The tools need only Python 3.8 or later, with no packages to install, and run
the same on Windows, macOS and Linux. Every command is
`python tools/il.py <command>`; on systems where `python` is Python 2, use
`python3`. §16 lists the commands.

---

## 1. Project profile (`issuelog.ini`)

Every project-specific value lives in `issuelog.ini`, next to this guide. The
tools read it, and this guide refers to its keys by name. Leave the rest of
the guide unchanged unless you really need to.

| Section and key | Meaning |
|---|---|
| `[project] name` | The project's name, set by `init --name`. |
| `[project] layout` | `embedded` or `standalone`: where the tracker lives (§1.1). |
| `[project] root` | Embedded layout only: the target's root, relative to the tracker (`..` when the tracker is `issues/`). PoCs run from there. |
| `[project] build`, `suites` | How to build the artifact under test, and the existing test suites with their commands. Read by agents, not run by the tools. |
| `[project] protected` | Paths agents must not modify unless explicitly asked (vendored code, sibling repositories). |
| `[project] commits` | Whether agents may commit tracker changes, and in which style. Empty means no. |
| `[coordination] mode` | `locks` or `orchestrator` (§13). |
| `[coordination] stale_after_hours` | Age after which `check` reports a claim as stale. |
| `[build] env`, `candidates`, `marker` | How the runner finds the build for the `{build}` placeholder: an overriding environment variable, then the first candidate directory that holds the marker file. |
| `[poc] timeout` | Seconds before a PoC run is killed and counted as a hang. |
| `[poc.<ext>] kind`, `comment`, `command` | One section per PoC file extension: `source` or `probe` (§11), the line-comment marker before `EXPECT:`, and the command that runs one file. |
| `[site] output` | Directory, relative to the tracker, for the status site (§17). |
| `[badge] output`, `label` | The status badge file (empty: no badge) and its left-hand text (empty: "<name> issues"), §17. |
| `[run.env]` | Extra environment variables for every PoC run. |
| `[env]` | Extra facts for the **Found:** line, as `label = command`. |

Command templates take the placeholders `{file}`, `{python}`, `{root}`,
`{tracker}` and `{build}`. Write paths in them with forward slashes, also on
Windows.

### 1.1 Layout: where the tracker lives

The **target** is the repository whose code is under test: PoCs run from its
root (the `{root}` placeholder), and the **Found:** line records its revision.

- **embedded** (the default): the tracker is a directory of the target, such
  as `issues/`. The target is `[project] root`, relative to the tracker, the
  same on every machine.
- **standalone**: the tracker is a repository of its own, so findings, PoCs
  and history stay out of the target (a third-party project, a codebase you
  may not commit to, or several people testing their own clones). Where the
  target is cloned differs from machine to machine, so it is not in
  `issuelog.ini`. Each machine says it once:

  ```
  python tools/il.py target PATH       # saved in issuelog.local.ini
  python tools/il.py target            # shows the target, and where it came from
  ```

  `issuelog.local.ini` is per machine and is in `.gitignore`: never commit
  it. If nothing is set, the first command run from a terminal asks for the
  path and saves it. Agents and scripts are never asked: they assume `..`,
  that is, the tracker cloned inside the target's directory, and `check`
  warns until the target is set on purpose. (A tracker cloned inside the
  target is untracked there; add its directory to the target's own
  `.git/info/exclude` to keep it out of the target's status.)

In both layouts the `ISSUELOG_TARGET` environment variable, then
`issuelog.local.ini`, take precedence: useful to point one run at another
clone. `run`, `flaky`, `env` and `site --run` stop with a clear error when the
target does not exist, and `check` reports it.

---

## 2. How agents behave

These rules come before everything else in this guide.

1. **Verify, don't assume.** Read the code before you describe what it does.
   Run the build before you say it works. Documentation, comments and old
   tests can be stale; the shipping code is the truth (see §8).
2. **Reproduce before you file.** A finding needs a trigger you ran, or an
   explicit `(by inspection)` label when no trigger is possible (§8).
3. **Report faithfully.** If something fails, say so and show the output. Never
   claim a result you did not observe. State what you could not verify.
4. **Check the tracker first.** Search the existing findings, open and closed,
   before filing. A known defect gets a note on its finding, not a new ID.
5. **Finding is not fixing.** An audit records defects; it does not change the
   code under test. You may try a fix in a separate build to confirm a root
   cause (a *probe fix*, §8), but revert it and say so. Fix only when asked.
6. **Stay in scope.** Do the task you were given. File unrelated defects you
   meet along the way, rather than fixing them inline.
7. **Respect the `protected` paths** and the `commits` policy of the profile.
   With no policy stated, do not commit or push.
8. **Confirm before destructive or hard-to-reverse actions**: deletes, history
   rewrites, anything outward-facing.
9. **Leave the environment clean.** Remove scratch builds, stray processes and
   temporary files you created; keep durable artifacts (PoCs, stress scripts)
   where §11 says they belong. Release your claims (§13).
10. **Leave the tracker consistent.** Run `python tools/il.py check` before
    you finish: it must report no errors.

---

## 3. Directory layout

```
TRACKER_DIR/
  README.md             # index: components, top priorities, review log (§10)
  GUIDE.md              # this file
  issuelog.ini          # project profile (§1)
  <component>.md        # one report file per component
  poc/
    <component>/
      <id>.<ext>        # one PoC per finding (§11)
  tools/
    il.py               # entry point of the tools (§16)
    issuelog/           # their code
  claims/               # live claims and locks (§13); created on demand, never committed
  state/                # last PoC results, read by the site; never committed
  site/                 # the generated status site (§17); not committed by default
  badge.svg             # the status badge (§17); generated, meant to be committed
  issuelog.local.ini    # per-machine settings, such as the target (§1.1); never committed
  .gitignore            # keeps claims/, state/, site/ and bytecode out of version control
```

The guided example adds `wordcount.md`, `example_project/`,
`poc/wordcount/` and `example-manifest.txt`, all removed by `init` (§0).

- **One file per component.** A component is a coherent unit: a source file, a
  small cluster of related files, or a subsystem.
- File names are lowercase `kebab-case` ending in `.md`, named after the code
  unit, not the bug (`parser.md`, not `parser-bugs.md`).
- Findings live as sections inside their component file. Never create one file
  per finding.

---

## 4. Finding identifiers

Every finding gets a **stable ID** of the form `PREFIX-NNN`.

- **PREFIX** is a short uppercase tag for the component, unique across the
  tracker (`PARSE`, `GC`, `HTTP`). Record it in the README table when you
  create the component.
- **NNN** is a zero-padded sequence number within that prefix, starting at
  `001`.
- IDs are **append-only and immutable**: never renumber, never reuse a number
  (even after a finding is closed), never change a prefix. Commits, other
  reports and notes refer to these IDs and must keep working.
- IDs are local to their component file, so allocating one never needs global
  coordination (§13).

---

## 5. Anatomy of a finding

Each finding is a `##` section. Findings are ordered **newest first**: a new
one goes right after the file header (§15), so IDs read in descending order. A
finding keeps its place when its status changes. Sections are separated by a
`---` rule.

Template for an **open** finding:

````markdown
## PREFIX-NNN: Short noun phrase naming the defect
**Severity:** <level> · **Status:** OPEN · **Location:** `path/to/file.ext:line` (`Function`)
**Found:** YYYY-MM-DD · <revision> · <environment> · **Reproducibility:** <always | N of M runs | not reproduced>
**Related:** found while checking PREFIX-NNN · root cause of PREFIX-NNN   (optional)

What the code does, why it is wrong, and what the user sees. Quote the
offending code when it helps.

```
minimal offending snippet (optional but encouraged)
```

**PoC:** the smallest input that triggers it, with a link to its file in
`poc/` and the observed result, marked `(confirmed live)` when you ran it.

**Fix:** a concrete remedy. If you tried it in a probe build, say so and what
it changed (`Verified by probe, reverted: ...`).
````

Rules:

- **Title:** names the defect, not the fix, under about 80 characters so it
  fits the README priority list.
- **Location:** `file:line` plus the function, since line numbers drift.
  Re-anchor whenever you touch the finding. List every place involved when
  the defect spans several (a writer and a reader, two halves of a protocol).
- **Found:** the date, the revision you tested (commit hash or version) and
  the environment that matters (OS, architecture, compiler, build type,
  sanitizer). A finding that only appears on one platform must say so.
- **Reproducibility:** `always`, a measured rate (`1 of 40 runs`), or
  `not reproduced` for a defect shown only by inspection or by a tool report.
  Never round a flaky result up to "always".
- `python tools/il.py new-finding` inserts this skeleton with the next free ID
  and a filled **Found:** line; `check` refuses the finding until every
  `<placeholder>` is replaced.
- **Related** (optional): typed links to other findings, separated by ` · `,
  each a short relation followed by an ID: `found while checking VM-030`,
  `root cause of IR-012`, `same pattern as GC-003`, `duplicate of ...`. Use it
  whenever one finding led to another: the status site draws these links as
  arrows (§17), so the path of an investigation stays visible. `check` refuses
  a Related ID that is not a finding.
- Keep findings self-contained. Besides the Related line, name related
  findings by ID in the prose ("root cause of PARSE-007"); the site shows those
  mentions as lighter links. Never merge findings.

---

## 6. Severity levels

| Level | Meaning |
|---|---|
| **Critical** | Exploitable memory corruption, data loss or corruption that spreads, a failure that takes down every user or the whole process with no workaround. Drop everything else. |
| **High** | Memory unsafety, crashes, hangs, silent wrong output, anything that could become exploitable. Fix first. |
| **Medium** | Wrong behavior in a normal path, nondeterministic failures, portability or performance cliffs. |
| **Low** | Edge-case correctness, poor diagnostics, benign but wrong behavior. |
| **Info** | Latent hazards, contract or style smells, things safe today by luck. |

Add a qualifier in parentheses when it helps: `High (hang)`,
`Medium (portability)`, `High (latent, no callers yet)`. Judge severity by the
consequence, not by how hard the bug was to find.

---

## 7. Status lifecycle

Allowed values: **OPEN**, **PARTIAL**, **FIXED**, **WONTFIX**.

```
OPEN ──► FIXED               (fully resolved and verified)
OPEN ──► PARTIAL ──► FIXED   (part resolved, a real remainder left)
OPEN ──► WONTFIX             (intended behavior or out of scope, with rationale)
```

- **Never delete a finding.** Move its status instead; the history is the
  value. A finding that turns out to be mistaken becomes `WONTFIX` with the
  reason.
- **Status only moves toward resolution.** If a fixed bug comes back because of
  a new change, file a new ID and link the old one. If the original fix was
  simply wrong, set it back to `PARTIAL` or `OPEN` with a dated note.
- **Stamp every transition with an absolute date:**
  `**Status:** FIXED (2026-06-13)`. Never write relative dates.

### Closing a finding (to FIXED)

Rewrite the body so the current state reads first, and keep the original text
in a collapsible block:

```markdown
## PREFIX-NNN: Title
**Severity:** <level> · **Status:** FIXED (YYYY-MM-DD) · **Location:** `file:line`
**Found:** ...   (kept as it was: the timeline needs the date)
**Related:** ...   (kept, if there was one)

**Fix verified (<evidence level>).** What changed, in prose, and why it is
correct now, with the observed result (the PoC passes, what was checked).

<details><summary>Original report</summary>

...the original OPEN text: the description, the PoC and the suggested fix...

</details>
```

- **No implemented code in the fix.** Say what the fix does, not how it is
  written: the code is in the repository, and a copy here only goes stale.
  Name functions and files when it helps; do not paste the changed lines.
- **The original report stays as it was filed**, with its suggested fix and
  any snippet in it. Leave out the intermediate history: attempts that were
  reviewed and dropped, probe logs, notes on half-done states. If a step taught
  something that still matters (a design decision, a constraint on the fix),
  say it in one sentence in the fix paragraph.

### PARTIAL

Use when a fix resolves part of a finding and leaves a real remainder. It
stays open in the counts. Spell out what is fixed and what is not, with a
PoC for the remainder. A remainder with no observable effect is a note
under FIXED instead.

### WONTFIX

Record the rationale, ideally in the maintainer's own words, and keep the
original report collapsed.

---

## 8. Verification and evidence

Every claim of a finding, and every fix, states how it was verified. Prefer
the strongest level available:

1. **Confirmed live:** the real build run on a minimal input, behavior
   observed. The default bar for filing and for closing.
2. **Probe:** a small harness that links the built code and prints or checks
   what the normal entry point cannot show (exact bytes, internal state). Also
   used for a *probe fix*: a candidate fix in a separate build that confirms
   the root cause, then reverted.
3. **Tool report:** a sanitizer, race detector or static analyzer flags it,
   with no visible failure yet. Quote the report's key line.
4. **By inspection:** reading the code, for paths no available tooling can
   reach (error branches on allocation failure, platform-only code). Say so
   explicitly.

Rules that apply everywhere:

- **Rebuild before you test.** A stale binary lies. Confirm the unit you
  changed was actually recompiled.
- **Do not trust stale specs.** When docs, grammars or old tests conflict with
  the code everyone relies on, the code wins, unless a maintainer says
  otherwise. When the code and its own documented contract disagree, the
  contract is the expected behavior and the code is the bug.
- **Measure nondeterminism.** Run a flaky PoC many times and report the rate
  (`python tools/il.py flaky <poc> -n 40`). A single pass proves nothing; say
  how many runs you did.
- **Separate the platform from the defect.** A test that fails because it
  assumes another OS, locale, toolchain or terminal is a portability finding
  (or a test bug), not a logic bug. Say which.
- **Check exit codes directly.** Pipelines and wrappers hide them; a crash
  behind `| tail` can look like success.

---

## 9. How to test

An audit or stress session follows these steps in order.

### 9.1 Baseline

1. Build as `[project] build` says, from a clean revision. Record the
   revision (`python tools/il.py env` prints it).
2. Run every suite of `[project] suites` as-is and record the numbers (`pass/total`).
3. Classify every failure before looking for anything new:
   - **known:** matches an existing finding (cite its ID);
   - **environment:** caused by the platform or the setup (say exactly how,
     and whether a workaround makes it pass);
   - **new:** none of the above. It becomes a candidate finding.

The baseline tells the reader which failures were already there, so a later
run can show what changed.

### 9.2 Looking for new defects

- **Read before you poke.** Find the invariants a component relies on
  (ownership, locking, bounds, state machines), then write inputs that break
  them.
- **Push the edges:** empty, huge, deeply nested, cyclic, concurrent,
  interrupted, closed, reentered, at the size limits of every type.
- **Stress concurrency:** many workers, shared objects, operations racing with
  shutdown, collection or cancellation. Repeat runs; one run is not a result.
- **Use the tools the stack offers:** memory and undefined-behavior sanitizers,
  a race detector, allocator poisoning (fresh memory filled with a pattern), a
  debugger attached to a hung process for its stacks, system-call tracing. Note
  each tool's blind spots (custom allocators hide overflows from address
  sanitizers, for example) and say when a finding sits in one.
- **Keep stress scripts durable** and outside the code under test, so another
  session can rerun them (§11).

### 9.3 From symptom to finding

1. **Minimize:** shrink the input to the smallest one that still fails (a
   reducer script helps). The PoC of the finding is that minimum.
2. **Find the root cause** in the code; cite the lines. A symptom without a
   cause is filed as such, with what you ruled out.
3. **Confirm the cause** when you can, with a probe fix (§8), then revert it.
4. **Decide known or new** (§2 rule 4), then file (§14).

---

## 10. The README index

`README.md` is the dashboard and the shared coordination surface: the first
file anyone reads, and the one that must always match the component files.
The template ships it empty but ready, with three sections in this order and
under these exact headings, which the tools look for:

1. **`## Index`**: one row per component file,
   `| [file.md](file.md) | <Component value> (prefix `PREFIX`) | open/total |`.
   The count is **open/total**, where open means OPEN or PARTIAL; it ends with
   `(+N WONTFIX)` when some are wontfixed. **The table is generated:**
   `python tools/il.py index` rebuilds it from the component files, and the
   commands that add components or findings run it for you. Never edit it by
   hand. Rows keep the order in which components were created.
2. **`## Top priorities`**: the current shortlist of Critical and High findings
   and quick wins, one line each: `- **ID**: one-line summary`. When an item
   closes, strike it through and tag it with the date,
   `- ~~**ID**: summary~~ *(FIXED YYYY-MM-DD, how)*`, so the list doubles as a
   progress log. Never remove a struck item. Choosing what goes in is a
   judgement; writing it is a command: `il.py priority add <ID> ["summary"]`,
   `il.py priority close <ID> ["how"]` (refused while the finding is still
   open; the status and date come from the finding) and `il.py priority list`.
3. **`## Review log`**: append-only, oldest first, one entry per audit or
   batch of changes: `- YYYY-MM-DD: <scope> (<tools, revision>): <what was
   filed, closed or found clean>`. Append with
   `python tools/il.py log "<entry without the date>"`, which dates it and is
   safe when several agents write at once.

The instructions inside HTML comments (`<!-- ... -->`) are invisible when the
file is rendered; leave them for the next reader.

**Creating it.** Nothing to do by hand: `init` (§0) sets the project name and
leaves the three sections empty, and the first `new-component` adds the first
row.

**Using it.**
- **Before starting** any audit or fix, read `## Review log` for what was
  already covered and `python tools/il.py claims` for what is in progress.
- **When a finding is filed or changes status,** run `python tools/il.py index`
  (automatic after `new-finding`). Add a new Critical or High finding to the priorities
  with `priority add`; close a listed one with `priority close`.
- **At the end of a session,** add one review-log entry with `il.py log`.
- **Before finishing,** run `python tools/il.py check`: it reports a row whose
  count disagrees with its file, a missing row, and a priority that names an
  unknown finding or is struck while still open.

A README that disagrees with the component files is a bug in the tracker: the
files are right, rebuild the index from them.

---

## 11. Proofs of concept (`poc/`)

Every finding with a runnable trigger gets a PoC, so the whole set runs as a
fast regression suite.

**Naming:** the finding ID in lowercase, under its component directory:
`poc/parser/parse-007.<ext>`, optionally followed by a short description
(`parse-007-empty-input.<ext>`). One PoC per ID; mention siblings in a
comment. Regression tests not tied to a single finding use a descriptive
`kebab-case` name that does not start with the prefix.

**Kinds.** Each file extension used in `poc/` needs a `[poc.<ext>]` section in
`issuelog.ini` that says its kind and how to run it. Files with other
extensions (headers, data files) are ignored by the runner.

- **`source`**: the minimal program or input. It opens with a comment line
  `PoC <ID>: <what it checks>`, a short explanation of the defect, then one
  directive line, written after the extension's `comment` marker:
  - `EXPECT: ok`: runs or compiles cleanly (exit 0);
  - `EXPECT: error`: fails (exit code not 0);
  - `EXPECT: error: <substring>`: fails and the output contains `<substring>`;
  - `EXPECT: contains: <substring>`: runs (exit 0) and the output contains
    `<substring>`. Use it for behavioral checks that print a success marker
    such as `ALL TESTS PASSED`, since exit 0 alone proves little.

  Standard output and standard error are matched together.
- **`probe`**: a self-checking program for what the normal entry point cannot
  show (exact bytes, internal state). It prints `PASS`/`FAIL` per case and
  exits 0 only on success. Its `command` may build it first, through a script
  of your own.

**Encode the expected behavior after the fix.** A PoC asserts the correct
behavior: on a FIXED finding, passing means the fix still holds; on an OPEN
finding, it documents the target and fails until the fix lands. A hang fails
through the runner's timeout instead of blocking the suite.

**When a PoC cannot fail reliably,** say so in its header and in the finding:
it needs a sanitizer, allocator poisoning, or it fails 1 run in N.

**No PoC** for findings no available tooling can trigger. They stay
`(by inspection)` or `tool report`, and the finding says how to see them.
Never write a PoC that passes or fails for the wrong reason.

**Running them.** `python tools/il.py run [component]` runs every PoC (or one
component's) from the repository root, with the `[run.env]` variables and the
`[poc] timeout`, prints `PASS`/`FAIL` per file and a `total/pass/fail` line,
and exits 1 if any fail. `-v` shows the output of the failures. Rebuild before
running it (§8): the runner finds the build through `[build]` but cannot tell
whether it is current.

**Stress scripts** that are not PoCs of a single finding, and their logs, live
outside the tracker (for example in a sibling directory). Mention them in the
review log.

---

## 12. Reporting results

At the end of a session, report to whoever asked, in this order:

1. **What ran:** revision, build types, tools, suites.
2. **Baseline numbers** and the classification of failures (§9.1), with the
   causes of environment failures.
3. **New findings:** one line each with ID (or a temporary label if not yet
   filed), title and severity, highest first.
4. **Evidence:** for each finding, the evidence level, and whether a probe fix
   confirmed the cause.
5. **Not verified:** everything you could not reproduce, measure or reach, and
   why. This section is never omitted; write "nothing" if it is empty.
6. **Where things are:** tracker entries, PoCs, stress scripts, logs.
7. **State left behind:** files changed, uncommitted work, builds or
   processes still around.

Plain sentences, no inflated wording. Numbers over adjectives.

At the end of a complete analysis cycle, also regenerate the status site
(`python tools/il.py site --run`, §17; it also refreshes the badge) and give
its path with the report.

---

## 13. Multi-agent operation

The format lets many agents work at once. Two coordination modes exist; the
profile chooses one with `[coordination] mode`.

### Choosing the mode

Ask two questions:

1. **Do all agents work in the same directory on disk?** Claims are files in
   `claims/`, so agents in separate clones, branches, containers or machines
   cannot see each other's. If the answer is no, use **`orchestrator`**.
2. **Is there one agent (or person) that splits the work and sees all of it?**
   A main session that starts sub-agents, a script that dispatches tasks, a
   lead who assigns components. If yes, use **`orchestrator`**: it already
   knows who does what, so nobody needs to race for a lock.

Otherwise, independent agents or people that start on their own and share one
checkout, use **`locks`**. When in doubt, `locks` is the safe default for a
single checkout: a claim that is not needed costs nothing.

### `locks` mode

- **Claim before writing.** `python tools/il.py claim <component> --agent <name>
  --task "<what>"`. The claim is created atomically: if two agents try at
  once, exactly one succeeds and the other gets an error naming the owner.
  Pick another component, or wait.
- **Write only what you own.** `new-finding` refuses a claimed component
  unless `--agent` names its owner. Anyone may read any file.
- **Release when done:** `python tools/il.py release <component> --agent
  <name>`. `check` reports claims older than `stale_after_hours`; taking over
  an abandoned one needs `release --force`, and a word in the review log.
- **README:** the index is generated and the log is appended through
  `il.py log`, both under a short lock, so concurrent agents never overwrite
  each other. Use `priority add` and `priority close` only for your own
  findings; they take the same lock.

### `orchestrator` mode

- **The orchestrator assigns:** `python tools/il.py claim <component> --agent
  <worker> --by <orchestrator>`. `claim` without `--by` is refused, so a
  worker cannot grab a component by itself. Assign each component to one
  worker at a time.
- **Workers write only their assigned components** and report back what they
  filed or changed: IDs, statuses, priorities to add, a log entry.
- **The orchestrator owns `README.md` and the site:** it runs `il.py index`,
  sets the priorities and appends the log from the workers' reports, releases
  the claims, and regenerates the site once the cycle is complete.
- **Separate clones:** each worker gets disjoint components, so its changes
  touch only its own component files and `poc/` directories and merge without
  conflicts; the orchestrator regenerates the index after merging, never
  merges the README table by hand.

### In both modes

- **ID allocation** needs no coordination: IDs are local to a component file
  and only its owner writes there, so the owner takes the next free number
  (`new-finding` does it).
- **A defect in a component you do not own** goes to its owner or the
  orchestrator. Note it in your report ("to be filed in `gc.md` by its
  owner"); never write into a file you do not own.
- **Atomicity:** a finding is the unit of work. Add or move one complete
  finding at a time, never leave half of one.
- **Provenance:** record the date, the evidence level and, in a multi-agent
  run, which agent, on every transition.
- **Hand-off:** when done, make sure `check` reports no errors, release your
  claims and add a review-log entry. The next agent relies on them.

---

## 14. Quick recipes

All commands are `python tools/il.py ...`, run from anywhere.

**Start a new component**
1. `new-component <name> <PREFIX> "<Component value>"`. It creates
   `<name>.md` with the header of §15, `poc/<name>/`, and the index row:

   ```
   python tools/il.py new-component parser PARSE '`src/parser` (parser.c, ast.h)'
   ```

   Single quotes keep the backticks literal in PowerShell and Unix shells; in
   the Windows `cmd.exe` prompt use double quotes instead.

**File a finding**
1. Search the tracker for the same defect (§2 rule 4).
2. `claim <component> --agent <you>` (`locks` mode).
3. Insert the skeleton on top, with the next ID:

   ```
   python tools/il.py new-finding parser "Empty input crashes the parser" -s High -l '`src/parser.c:42` (`parse_expr`)' --agent <you>
   ```
4. Replace every `<placeholder>`; set **Reproducibility** (`flaky` measures it).
5. Add the PoC (§11) and run `run <component>`: it must fail on the current
   build, or say why it cannot.
6. A Critical or High finding, or a quick win: `priority add <ID>`. Then `check`.

**Close a finding**
1. Verify the fix (§8), preferably live, and run the whole `run`.
2. Rewrite the body per §7, archive the original, stamp the date and the new
   `file:line`.
3. `index`; `priority close <ID> "<how>"` if it was listed; `check`.

**PARTIAL or WONTFIX**
- PARTIAL: keep it open, list what is fixed and what remains, with a PoC for
  the remainder.
- WONTFIX: record the rationale, collapse the original; `index` moves it out
  of the open count.

**End a session**
1. `check` with no errors; `log "<scope> (<tools, revision>): <outcome>"`;
   `release` your claims.
2. At the end of a complete cycle: `site --run` (§17), which also rewrites
   `badge.svg`; commit the badge with the tracker, if commits are allowed.
3. Report as §12 says.

---

## 15. Component file header

Every component file starts with this block, then a `---` rule, then the
findings, newest first:

```markdown
# <component>: bug report

**Component:** `path/to/source` (file1, file2, ...) · **ID prefix:** `PREFIX`
**PoCs:** [`poc/<component>/`](poc/<component>/) · **Last reviewed:** YYYY-MM-DD
**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).

---
```

Keep "Last reviewed" current whenever you do a pass.

---

## 16. Tools reference

`python tools/il.py <command> --help` gives every option. Exit codes: 0 on
success, 1 when a check or a PoC fails, 2 on a usage or configuration error.

| Command | What it does |
|---|---|
| `run [component] [-v]` | Run the PoCs and check each against its expectation (§11); the results are kept in `state/` for the site. |
| `flaky <poc> [-n N]` | Run one PoC N times (default 20) and print its failure rate, ready for **Reproducibility**. |
| `check [--errors-only]` | Check the tracker: header and finding format, IDs unique and newest first, statuses and dates, index counts, priorities, PoC names and `EXPECT` lines, stale claims, leftover example. |
| `index` | Rebuild the `## Index` table of the README from the component files. |
| `priority add\|close\|list [ID] ["text"]` | Add a finding to `## Top priorities`, strike it through once closed, or list the entries with their status. |
| `site [--run] [-o DIR]` | Generate the status site and the badge (§17); `--run` reruns every PoC first. |
| `badge [-o FILE]` | Write only the status badge (§17). |
| `target [PATH]` | Show the target and where it came from, or set it for this machine (§1.1). |
| `log "<text>"` | Append a dated entry to `## Review log`. |
| `new-component <name> <PREFIX> "<value>"` | Create a component file, its `poc/` directory and its index row. |
| `new-finding <component> "<title>" [-s] [-l] [--agent]` | Insert a finding skeleton with the next free ID and a filled **Found:** line. |
| `claim <component> --agent <name> [--task] [--by]` | Claim a component, atomically (§13). |
| `release <component> --agent <name> [--force]` | Release a claim. |
| `claims` | List current claims and the coordination mode. |
| `env` | Print revision, system and the `[env]` facts, plus a ready **Found:** line. |
| `init [--name] [--layout] [--yes]` | Remove the guided example, set the project name and the layout (§0, §1.1). |

The tools use only the Python standard library. Their code lives in
`tools/issuelog/`, one module per concern: `config` (profile), `model`
(reading the Markdown), `runner`, `check`, `readme`, `claims`, `scaffold`,
`envinfo`, `example`, `site`, `badge`, `textfile` and `cli`. The site's front end is
in `tools/issuelog/web/` (`index.html`, `style.css`, `app.js`).

---

## 17. The status site

`python tools/il.py site` writes one self-contained page, `site/index.html`
(the directory is `[site] output` in the profile). It needs no server, no
network and no build step: open it from disk, attach it to a report, or
publish the directory as it is. Data, styles and scripts are inside the file.

**When.** Regenerate it at the end of every complete analysis cycle, after
the findings, the README and the PoC runs are up to date: `site --run` reruns
every PoC first, so the page shows fresh results. In `orchestrator` mode the
orchestrator does it once the workers are done.

**What it shows.**

- **Dashboard:** open findings as the lead figure; totals; the status split of
  all findings; findings per component split by status; open findings by
  severity; the README's top priorities in two tables, first the open ones and
  then the fixed ones, each ordered by severity (Critical first) and, within a
  severity, by the README's own order.
- **Statistics:** number of PoCs and their file types; the share of findings
  that have a PoC; the last result of every PoC; the median days from Found to
  Fixed; **Needs attention**, the PoC results that contradict the tracker (a
  FIXED finding whose PoC fails: a regression?; an OPEN finding whose PoC
  passes: fixed already, or a PoC that does not fail for the bug?); a table per
  component; severity by status; reproducibility of open findings; current
  claims.
- **Timeline:** findings found and closed over time, cumulative, and every
  event newest first (found, fixed, won't fix, review-log entries).
- **Graph:** components and findings as an explorable network. Arrows are the
  Related links (§5), thin lines the IDs named in a finding's text. Drag, pan,
  zoom, search by ID or title, and click a finding for its details, links and
  PoCs.

A filter row at the top scopes every view to one component. Every chart has a
"Show table" twin with the exact numbers. Two palettes, `orbit` (deep navy,
blue accent) and `nord`, each in a dark and a light mode: the page starts
with `orbit` in the system's mode and remembers the reader's choice. The
chart colors of each palette and mode were checked for colorblind safety and
contrast (see the comment at the top of `tools/issuelog/web/style.css`). A
status line at the bottom shows the current view, the open count and the
revision.

**Where the data comes from.** The component files, the README (priorities and
review log), `state/last-run.json` (written by `run`) and the current claims.
The timeline places a finding by its **Found** date and closes it by its
status date: findings without a Found line are left out of the chart, and the
page says how many.

### The badge

Next to the site, `site` writes `badge.svg` (`[badge] output`; `il.py badge`
writes it alone). It is a small image in the usual two-part badge shape:

    [ <project name> issues | 107/143 fixed ]

The right half counts FIXED findings over all findings, and its color says
what is still open: green, nothing open; amber, open findings but none Critical or High;
red, at least one open Critical or High finding; gray, no findings yet. The text is
white, with at least 4.5:1 contrast on each color. Change the left half with
`[badge] label`; leave `[badge] output` empty to turn the badge off.

Unlike the site, the badge is meant to be committed: it is one small file
that changes only when the counts do, and the project's own README can show
it with a relative link, which code hosts render as an image. With the
tracker in `issues/`:

```markdown
[![issues](issues/badge.svg)](issues/README.md)
```

The badge is plain SVG: no script, no external font, no network request.
