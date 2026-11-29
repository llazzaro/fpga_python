# CPython Python-to-Python calls

This milestone executes CPython 3.14.4's actual `LOAD_GLOBAL` and `CALL`
instructions between statically defined Python functions. Every function's
`co_code`, including inline caches, is preserved. No call is inlined by our
exporter, translated to custom opcodes or executed by the host.

## Example and commands

[`examples/function_call.py`](../examples/function_call.py) defines:

```python
def add(a, b):
    return a + b


def entry(a, b):
    return add(a, b)
```

The entry function contains `RESUME`, `LOAD_GLOBAL 1`, the fused argument load,
`CALL 2` and `RETURN_VALUE`. `LOAD_GLOBAL` owns four following cache units;
`CALL` owns three. The FPGA advances over those cache bytes without executing
them, enters `add`, and restores the caller after the callee returns. A
successful call chain executes nine instructions: five in `entry`, four in
`add`. Only the outermost return is sent over UART.

```sh
.venv/bin/fpga-python cpython-compile examples/function_call.py --function entry -o build/call.cf14
.venv/bin/fpga-python cpython-disassemble build/call.cf14
.venv/bin/python -m sim.run_cpython examples/function_call.py --function entry --a 20 --b 22
.venv/bin/python -m sim.run_cpython build/call.cf14 --image --a -7 --b 12
```

With the updated native `atlys_cpython.bit` programmed, use:

```sh
.venv/bin/fpga-python cpython-hardware examples/function_call.py --function entry --a 20 --b 22 --port /dev/ttyUSB0 --json
```

Expected returned values are `42` and `5`. Export selects a function bundle
automatically when the selected entry contains a `CALL`; the earlier single
function `CP14` images remain accepted by the same native bitstream.

After programming, run the repeatable physical regression harness:

```sh
.venv/bin/python tools/verify_cpython_calls.py --port /dev/ttyUSB0
```

It checks one unchanged bundle with 26 argument pairs, nested argument
evaluation, four active frames, recursion/frame limits, callee overflow,
replacement between CP14/CF14 images, invalid function extents, corrupt-upload
invalidation and reset/re-upload recovery. It saves a successful transcript to
`build/hardware/calls-results.json` only after all assertions pass. The harness
compares device responses with expected values; it does not program the FPGA.
Physical Atlys checks passed on 22 October 2026, including all 26 argument
pairs from one upload and the nested-call, fault and recovery checks above.
See the [hardware evidence](hardware/2026-10-22-calls/README.md).

## Bounded runtime

- At most four module-level Python functions, each with two positional signed
  32-bit integer arguments, two local slots and at most 256 code bytes.
- Up to four active call frames, including the entry frame. Recursion is
  allowed to reach this bound and then returns `STACK_OVERFLOW` explicitly.
- Eight operand entries per bundled function frame. Each entry is tagged as
  an integer, included function reference or NULL sentinel.
- `LOAD_GLOBAL` resolves a `co_names` index through the current function's
  directory map and pushes the function reference followed by NULL. `CALL 2`
  requires that pair and two integer arguments, matching CPython 3.14.4's
  direct positional-call stack convention.
- A call saves the caller's continuation PC, locals, function identity and
  remaining operand depth. The callee gets its own operand stack and argument
  locals. A return places the integer into the restored caller's operand stack.
- The instruction budget and count span the entire call chain. Reset aborts
  execution and invalidates the image. Addition/negation overflow, invalid metadata,
  unsupported call forms and stack/frame exhaustion produce explicit faults.

Supported globals are static references to the bundled functions. Export
validates that the module contains only undecorated function definitions
without defaults, plus optional docstrings. It rejects rebinding, imports,
methods, closures, keywords, variable argument counts and native/builtin calls.
This validation does not rewrite bytecode. It establishes the global bindings
without executing the module. All supported returns are small integers;
functions and NULL cannot be returned or added as if they were integers.

## CF14 transport envelope

The existing UART framing, CRC and RUN payload (`<Iii`: budget, `a`, `b`) remain
unchanged. UPLOAD accepts a new bundle envelope alongside `CP14`:

```text
12-byte header <4sII>: "CF14", CPython version 0x00030e04, payload 8-byte chunk count
payload chunk 0 <BBBBI>: function count, entry ID, argument count=2, stack limit=8, reserved=0
payload chunks 1..4 <HH4B>: code byte offset, code byte length, four global-function IDs
function co_code bytes in directory order, each zero-padded to an 8-byte boundary
```

Offsets are relative to the payload. The fixed directory occupies 40 bytes;
unused directory entries are zero. Global mappings use `255` for unused names.
The exporter maps each function's `co_names` to module function IDs without
changing the operands encoded in `co_code`. The container is metadata, not a
replacement instruction set or a `.pyc` file. The loader stages the complete
CRC-validated payload before committing. The FPGA checks function extents against
the committed image size before entering a frame, preventing stale memory from
being treated as a function body after a shorter upload.

## Regression scope and architectural boundary

Tests compare every bundled function's bytes to CPython compiler output and
exercise repeated calls from one upload, nested argument evaluation, argument
order, preservation of caller operands and locals, four active frames, bounded
recursion, arithmetic/budget faults, invalid directories and replacement between
single-function and bundled images. UART-pin tests execute the actual call
example at the board wrapper.

The [native-extension architectural problem](native-extension-gap.md) remains
open. These are Python-to-Python calls; they provide no C/Rust execution path,
CPython extension ABI, object heap, Pydantic or FastAPI support.

Initial validation on 22 October 2026 passed all 88 tests and strict full-top
Verilator lint. The updated native bitstream builds for `xc6slx45-2-csg324`
with 6591 LUTs (24%), 2996 registers (5%), four RAMB8BWERs, zero timing errors,
and a 9.669 ns minimum period against the 10 ns constraint. Directory/operand
validation is registered in DECODE before stack writes, and upload validation
is separate from its copy-counter setup. These pipeline boundaries preserve
native instructions, instruction counts and program results.
