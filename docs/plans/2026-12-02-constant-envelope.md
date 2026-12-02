# Constant-envelope implementation plan (#156)

Goal: implement GitHub issue #156 ("Constant-envelope format"), a bounded child of
epic #150 (Epic: transport constants and complete code-object metadata).

Deliverable: define and round-trip a versioned typed-constant envelope on the
host. An int32 constant record survives host encode/decode with unchanged co_code.

## Scope

In scope:
- New host module `src/fpga_python/constants.py` defining a versioned
  typed-constant envelope (`ConstantEnvelope` / `ConstantRecord`).
- Format: `<4sII>` header (magic "CPCT", version, count) followed by count
  `<IBi>` records (index extent, kind tag, signed int32 value).
- Bounds: record count and index within [0, MAX_CONSTANTS), value within signed
  int32, kind restricted to KIND_INT32.
- Validation: reject unknown versions, bad magic, truncated records, extra
  trailing bytes, out-of-range indexes/values/kinds, and duplicate extents
  (indexes).
- Round-trip: `to_bytes()` then `from_bytes()` returns an equal envelope with
  unchanged values and indexes; co_code is untouched (the envelope is separate
  from code bytes).
- Tests in `tests/test_constants.py` covering round-trip, boundaries, and every
  malformed/metadata/capacity rejection.
- Runtime contract documentation in `docs/bytecode-checklist.md` plus a plan doc.

Out of scope (per issue #156):
- RTL loading, LOAD_CONST execution, non-int32 constant kinds.
- Any change to CP14/CF14 images, co_code, inline caches, or the native decoder.
- This task does not complete epic #150 or imply generic constant transport.

## Tech stack

CPython 3.14.4, Python unittest. No Verilog/RTL changes.

## Verification

- Full software/RTL unittest suite passes (no RTL change, but no regressions).
- `project-health` check passes; full test suite via the pre-commit hook.
- Strict Python style consistent with the existing host modules.
