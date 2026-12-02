# Value tags implementation plan (#155)

Goal: implement GitHub issue #155 ("Value tags"), a bounded child of epic
#148 (Epic: implement object representation, types and identity).

Deliverable: distinguish INTEGER, BOOL, None and call-NULL values on the
native operand-stack value-tag domain.

## Scope

In scope:
- Define host/RTL tag constants and validation for the five-tag domain:
  INTEGER, FUNCTION, NULL_VALUE (call-NULL), BOOL, NONE.
- Preserve existing CP14/CF14 values and behavior; no co_code/cache changes.
- COPY/SWAP move the value and its tag atomically, keeping BOOL/NONE
  distinct from INTEGER/1/None/call-NULL.
- Integer arithmetic, stores and returns require INTEGER tags and fault
  `INVALID_OPCODE` on BOOL/NONE/FUNCTION/NULL_VALUE operands.
- Cover invalid tags (above NONE) and reset in RTL regression benches.
- Update `docs/cpython.md` and `docs/bytecode-checklist.md` with the admitted
  domain and exclusions.

Out of scope (per issue #155):
- Heap allocation, generic types, truth-conversion opcodes, a new object-return
  UART format.
- No opcode in this task produces BOOL or NONE values; they are defined in the
  tag domain so future instructions (for example COMPARE_OP / LOAD_CONST) can
  use them without changing the encoding.
- This task does not complete epic #148 or imply generic Python semantics.

## Tech stack

CPython 3.14.4, Python unittest, Verilog-2001, Verilator, Icarus Verilog.

## Changes

- `rtl/cpython_vm.v`: widen `stack_type` and related tag registers from
  `[1:0]` to `[2:0]`; add tag values 3 (BOOL) and 4 (NONE); accept tags 0..NONE
  in COPY/SWAP validity checks; reject tags above NONE as `INVALID_OPCODE`.
- `src/fpga_python/_cpython_instructions.py`: define `TAG_INT`, `TAG_BOOL`,
  `TAG_NONE`, `TAG_FUNCTION`, `TAG_NULL` and use them in the abstract tagged
  stack validation; arithmetic rejects non-`TAG_INT`.
- `tests/test_cpython.py`: RTL bench showing COPY/SWAP preserve BOOL/NONE tags
  and invalid tags still fault; host test showing BOOL/NONE tags are preserved
  by stack ops and rejected by integer arithmetic.
- `docs/cpython.md`, `docs/bytecode-checklist.md`: document the value-tag
  domain and exclusions.

## Verification

- Full software/RTL unittest suite passes.
- Strict full-top Verilator lint (`-Wall`) and Verilog-2001 elaboration pass.
- `project-health` check passes; full test suite via the pre-commit hook.
- Physical verification recorded separately when hardware is available.
