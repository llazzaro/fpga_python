# LOAD_CONST execution implementation plan (#79 first milestone)

Goal: implement GitHub issue #79's first testable milestone ("Support native
LOAD_CONST for signed-int32 constants", opcode 82) on top of issue #157's
transactional UPLOAD_CONSTANTS table. Parent epic: #150.

Deliverable: a freshly compiled `return -1` or `return 256` runs unchanged
through the native loader — exact compiler co_code/operand (zero inline cache
units) plus the function's referenced constants uploaded as a typed envelope.

## Scope

In scope:
- `rtl/cpython_vm.v`: `LOAD_CONST` (82) at the registered DECODE/EXECUTE
  boundary. DECODE validates the extent against a new per-index validity map
  gated on the loader's published bit (faults INVALID_ADDRESS for an
  unpublished table or missing extent, STACK_OVERFLOW on a full frame) and
  registers the addressed table entry; EXECUTE pushes it with the INTEGER tag.
- `rtl/serial_loader.v`: re-export `constants_valid` and add a one-cycle
  `constant_map_clear` pulse on idle UPLOAD_CONSTANTS recognition, so the
  core drops stale extent bits before a replacement stages records.
- `rtl/cpython_system.v` wiring; `rtl/fpga_system.v` tie-offs (legacy tops
  unchanged).
- Host codec (`_cpython_instructions.py`, `cpython.py`): `LOAD_CONST`
  validation with a tri-state constants context — the compiler's co_consts at
  compile time (rejects None/bool/float/string/aggregate/out-of-int32
  constants), unchecked-but-structural for bare images (the device faults the
  extent at execution), and forbidden in CF14 bundles, whose members share
  one device table. New `function_constants(code)` builds the envelope from
  exactly the referenced co_consts entries, keeping positions as extents.
- Contract docs: `docs/cpython.md`, `docs/bytecode-checklist.md` (LOAD_CONST
  stays Partial), `docs/serial_protocol.md`.

Out of scope (per the narrowed #79):
- None/bool/float/string/aggregate constants, bigint values, other opcodes.
- Per-function constant tables for CF14 bundles.
- A device-observable record count; unchanged from #157.

## Verification

- Concrete example through the framed service bench (Verilated
  cpython_system): `return -1`, `return 256`, `return 300`, `return a+300`
  and the int32 bounds, expected values from pinned CPython 3.14.4 execution;
  upload-order independence; repeated runs; RESET invalidation and re-upload.
- Missing/partial extents fault INVALID_ADDRESS without ever serving a stale
  entry from a shorter replacement; stack capacity faults STACK_OVERFLOW from
  a raw image; host rejects the same depth first.
- End-to-end UART-pins board test (atlys_cpython) and a host session test
  (image, envelope, arguments through FakePort).
- Full suite (169 tests), strict full-top Verilator lint, Verilog-2001 board
  elaboration, project-health. Physical verification recorded separately when
  hardware is available.
