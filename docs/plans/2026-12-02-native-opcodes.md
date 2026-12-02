# Native opcode issues implementation plan

Goal: implement GitHub issues #1, #2 and #3 sequentially on main.

Spec: the scope and acceptance criteria in https://github.com/llazzaro/fpga_python/issues/1,
https://github.com/llazzaro/fpga_python/issues/2 and
https://github.com/llazzaro/fpga_python/issues/3.

Architecture: extend CPythonImage.validate's abstract tagged stack and the native
RTL DECODE/EXECUTE cases. Preserve CP14/CF14, exact co_code and inline caches,
two integer locals, existing frame limits and registered fault/write boundary.
Tech stack: CPython 3.14.4, Python unittest, Verilog-2001, Verilator, Icarus.

For each issue: add regressions, observe failure, implement host and RTL,
run the full suite and strict board lint, review the diff, update contracts,
commit with Fixes #N and push main before moving to the next issue.

## Task 1: LOAD_SMALL_INT (#1)

- [x] Verify pinned compiler/runtime domain (single-byte operands 0..255).
- [x] Test exact compiler bytes, constants at boundaries, repeated calls,
  nested calls, full stack, arithmetic overflow and reset/re-upload recovery.
- [x] Add host INTEGER push and registered RTL immediate push with capacity check.
- [x] Update README, docs/cpython.md and docs/bytecode-checklist.md; verify and push.


Validation: 111/111 tests; 9 board/UART checks repeated after preserving FPGA
startup initialization in an explicit initial block for Verilator 5.054 lint.
Strict full-top lint passed. No vendor synthesis or physical test performed.

## Task 2: local stores (#2)

- [x] Test compiled assignments and native fused operands, aliases, duplicate
  destinations, invalid slots/tags, underflow, caller locals and rerun/reset.
- [x] Add host stack/tag validation and RTL stores with store-before-load
  forwarding and second-store priority for duplicate destinations.
- [x] Update the same contracts; verify and push.


Validation: 118/118 tests and strict full-top lint passed. Direct RTL fault
checks confirm stores do not change locals or stack data/tags on invalid
slots, depth or value types. UART-pin execution uses Verilog-2001 elaboration.

## Task 3: COPY/SWAP (#3)

- [x] Test compiled chained assignment, top/deepest depth, invalid depths,
  capacity, FUNCTION/NULL/INTEGER preservation and frame isolation.
- [x] Add host tagged stack operations and RTL indexed stack reads into
  DECODE registers; validate before EXECUTE writes both value and tag.
- [x] Update the same contracts; verify and push.

## Review focus

- Invalid indexes must fault before any local or stack write.
- Packed stores must use CPython ordering even when destinations alias.
- Tagged stack operations cannot turn NULL or FUNCTION into integers.
- Stack indexes must never cross the current frame.
- Fault/reset and repeated runs must reinitialize argument locals and stack.

Physical synthesis/timing and hardware checks require the vendor toolchain and
board; simulation/lint/elaboration provide no new physical timing guarantee.

Validation: 126/126 tests and strict full-top Verilator 5.054 lint passed.
Verilog-2001 UART-pin tests execute chained assignments and tagged calls.
Direct RTL checks cover fault atomicity and reset cancellation at both
DECODE and EXECUTE. Independent final review found no actionable issues
across all three opcode changes, including pinned CPython semantics,
store aliases, tag handling, frame isolation and test observability.
CI passed for the first two issue commits before the third was pushed.
