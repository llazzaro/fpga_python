# Local initialization state implementation plan (#158)

Goal: implement GitHub issue #158 ("Local initialization state"), a bounded child of
epic #151 (Epic: generalize frames, locals, namespaces and argument binding).

Deliverable: track initialized and unbound state for existing local slots (0 and 1)
on the native CPython core.

## Scope

In scope:
- Add per-frame initialized bits (`local_init`) for the two argument locals,
  one bit per slot, tracked in RTL.
- Initialize arguments (and their initialized bits) on every run start edge.
- Save/restore initialized bits across CALL/RETURN frame boundaries, mirroring
  the existing saved local values.
- Distinguish unbound (initialized bit clear) from call-NULL (a stack tag,
  `NULL_VALUE`) at the local-state level.
- Cover reset: all initialized bits cleared.
- Add RTL board tests probing `dut.local_init` directly (start, store, fault,
  call/return frame isolation, reset).
- Update `docs/bytecode-checklist.md` runtime contract with the admitted domain
  and exclusions.

Out of scope (per issue #158):
- Additional local slots beyond the existing two.
- DELETE_FAST / LOAD_FAST_CHECK decoder work (no opcode faults on uninitialized
  load in this task; bits are tracked but not yet consumed by a check).
- Python exception objects.
- No co_code/inline cache changes; legacy CP14/CF14 behavior preserved.

## Tech stack

CPython 3.14.4, Python unittest, Verilog-2001, Verilator, Icarus Verilog.

## Changes

- `rtl/cpython_vm.v`: add `local_init` (2-bit per-frame initialized bits) and
  `saved_local_init [0:2]` (per-frame saved bits). Set bits on start (args
  initialized), on each STORE_FAST/STORE_FAST_LOAD_FAST/STORE_FAST_STORE_FAST
  write, save on CALL, restore on RETURN_VALUE, clear on reset.
- `tests/test_cpython.py`: RTL board test `test_local_init_state` covering
  start initialization, per-slot store marking, fault atomicity, frame
  isolation across CALL/RETURN, and reset clearing.
- `docs/bytecode-checklist.md`: document local initialized/unbound state.
- `docs/plans/2026-12-02-local-init.md`: this plan.

## Verification

- Full software/RTL unittest suite passes.
- Strict full-top Verilator lint (`-Wall`) and Verilog-2001 elaboration pass.
- `project-health` check passes; full test suite via the pre-commit hook.
- Physical verification recorded separately when hardware is available.
