# Constant table device loading implementation plan (#157)

Goal: implement GitHub issue #157 ("Load signed-int32 constant tables
transactionally on device"), a bounded child of epic #150 (Epic: transport
constants and complete code-object metadata). Depends on #156 (versioned
typed-constant envelope), which is already merged.

Deliverable: load signed-int32 constant tables transactionally on the FPGA
device. Records are validated as they arrive; the table is published only
after a complete valid upload.

## Scope

In scope:
- Transport command `UPLOAD_CONSTANTS = 5` carrying a #156 `ConstantEnvelope`.
- Host side (`transport.py`): `CPythonSession.upload_constants` serializes and
  validates the envelope before any byte reaches the port, and refuses
  envelopes larger than one frame (227 records).
- RTL side (`serial_loader.v`): recognize an idle UPLOAD_CONSTANTS header the
  same way UPLOAD is recognized; validate each 9-byte record (index < 256,
  kind == KIND_INT32, no duplicate extent via a per-frame extent map); write
  validated records directly into the core's constant table through a new
  `constant_load_we/addr/value` port; publish (`constants_valid`) only when
  the whole envelope validates at IDLE (magic, version, count, exact length,
  all records valid, staged count match). Recognition clears the published
  bit first; RESET and hardware reset clear it; a shorter replacement
  republishes with its own extents.
- RTL side (`cpython_vm.v`): a 256-entry signed int32 `constant_table` written
  by the loader while the device is idle. No opcode reads it yet.
- `cpython_system.v` wires the loader's constant port to the core;
  `fpga_system.v` ties the new loader outputs off, and the custom-operand core
  keeps command 5 unknown (BAD_COMMAND) so legacy behavior is unchanged.
- STATUS (GET_STATUS) flags byte: bit 1 reports the published constant table.
- Transport status `INVALID_CONSTANTS = 0A` for envelope rejections.
- Contract docs: `docs/serial_protocol.md` (command 05, statuses, flags),
  `docs/bytecode-checklist.md` (admitted domain and exclusions).

Out of scope (per issue #157):
- `LOAD_CONST` execution; no opcode consumes the constant table.
- Heap constants, arbitrary-precision integers, general code metadata.
- A device-observable record count; entries beyond a shorter replacement's
  extent keep stale values that nothing can observe yet.
- Multi-frame envelope splitting; version 1 carries at most 227 records.
- No co_code/inline cache changes; legacy CP14/CF14 behavior preserved.

## Tech stack

CPython 3.14.4, Python unittest, Verilog-2001, Verilator, Icarus Verilog.

## Changes

- `src/fpga_python/transport.py`: `UPLOAD_CONSTANTS = 5` and
  `CPythonSession.upload_constants`.
- `rtl/serial_loader.v`: record accumulation/validation during reception,
  direct-to-core write port, publish bit owned by the command FSM, STATUS
  flags bit, RESET invalidation.
- `rtl/cpython_vm.v`: `constant_table` RAM plus the three constant-load
  input ports (appended at the end of the port list).
- `rtl/cpython_system.v`, `rtl/fpga_system.v`: wiring/tie-offs.
- `tests/test_cpython.py`: host session test (validate-before-the-wire),
  `NativeConstantTableSystemTests` (Verilated service bench: concrete
  example, rejections, capacity boundary, reset/shorter replacement, busy),
  `NativeConstantTableBoardTests` (iverilog service bench reading the
  committed table entries, rejection, reset, replacement).
- `tests/test_system.py`: legacy BAD_COMMAND preservation test.
- Contract docs and this plan.

## Verification

- Full software/RTL unittest suite passes (159 tests).
- Strict full-top Verilator lint (`-Wall`) on both `cpython_system` and
  `fpga_system`, and Verilog-2001 elaboration of the Atlys board tops.
- `project-health` check passes; full suite via the pre-commit hook.
- Physical verification recorded separately when hardware is available.
