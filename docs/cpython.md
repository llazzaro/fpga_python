# Direct CPython bytecode on Atlys

This path exports and executes actual **CPython 3.14.4** function bytecode. The
host uses `compile()` to obtain a code object and copies `co_code` unchanged.
It never calls the function or computes its result. This path does not lower
the Python AST into the earlier custom instruction set.

## Open architectural problem: native extensions

[The native-extension gap](native-extension-gap.md) tracks the missing native
execution path and Python runtime interface needed by packages such as
Pydantic. It remains unresolved. [Python-to-Python `CALL` and call frames](cpython-calls.md)
are a separate small bytecode milestone; they provide no support for compiled
extensions or Pydantic.

## First function and commands

```python
def add(a, b):
    return a + b
```

Use CPython 3.14.4 exactly, with the editable project installed. Export and
inspect the code, then exercise the native RTL simulation:

```sh
.venv/bin/fpga-python cpython-compile examples/add.py -o build/add.cp14
.venv/bin/fpga-python cpython-disassemble build/add.cp14
.venv/bin/python -m sim.run_cpython examples/add.py --a 20 --b 22
.venv/bin/python -m sim.run_cpython examples/add.py --a -7 --b 12
```

The exact native byte sequence for this function is:

```text
80 00 57 01 2c 00 00 00 00 00 00 00 00 00 00 00 23 00
```

| Byte offset | Actual CPython operation |
| ---: | --- |
| 0 | `RESUME 0` |
| 2 | `LOAD_FAST_BORROW_LOAD_FAST_BORROW 1` (locals 0 and 1) |
| 4 | `BINARY_OP 0` (addition) |
| 6 through 14 | Five inline `CACHE` code units |
| 16 | `RETURN_VALUE` |

`BINARY_OP` advances over its five cache entries, as defined by CPython; those
entries are neither removed nor counted as executable instructions. Four
instructions execute for each successful call of this function. Opcode values
and cache layout come from CPython's pinned
[opcode definitions](https://github.com/python/cpython/blob/v3.14.4/Include/opcode_ids.h)
and [instruction semantics](https://github.com/python/cpython/blob/v3.14.4/Python/bytecodes.c).
CPython [does not promise bytecode compatibility between releases](https://docs.python.org/3.14/library/dis.html).

## Runtime contract

The initial domain is two positional signed 32-bit integer arguments, two local
slots and a four-entry integer stack for single-function CP14 images. Function
bundles add up to four functions/active frames and eight tagged operand entries
per frame; see [the call contract](cpython-calls.md). The host rejects non-integer arguments,
booleans and out-of-range values. Arithmetic overflow returns `OVERFLOW`, without
wrapping. This is an explicitly bounded integer execution subset, not CPython's
arbitrary-precision object runtime.

Supported native instructions are `RESUME 0`, `NOP`, `LOAD_FAST`,
`LOAD_FAST_BORROW`, the two fused local-load variants, `LOAD_SMALL_INT`,
`STORE_FAST`, `STORE_FAST_LOAD_FAST`, `STORE_FAST_STORE_FAST`, `COPY`, `SWAP`, `BINARY_OP 0` (addition),
`BINARY_OP 5` (multiplication), `BINARY_OP 10` (subtraction), `UNARY_NEGATIVE`
and `RETURN_VALUE`.
Bundles additionally support statically resolved `LOAD_GLOBAL`,
positional `CALL 2`, unary intrinsic `CALL_INTRINSIC_1 5`
(`INTRINSIC_UNARY_POSITIVE`, identity on one integer operand) and binary
intrinsic dispatch `CALL_INTRINSIC_2`, which rejects every selector because
none works within the bounded integer subset (exception-group and
type-parameter metadata require objects the integer runtime does not provide).
Export rejects unsupported operations, local slots, closures,
generators/coroutines, malformed cache layout and invalid stack use. The FPGA
independently checks opcode, local index, stack bounds, code bounds, arithmetic
overflow and instruction budget. General Python objects, constant pools, imports,
native/keyword calls, loops, heap allocation and FastAPI are future work.

`cpython_vm.v` is an FPGA bytecode processor; no MicroBlaze or CPU running the
CPython C interpreter is involved. The host validates and packages bytecode,
uploads it and displays the FPGA's returned integer.

## Tagged stack copies and swaps

Each operand-stack entry pairs a 32-bit value with a value tag. The tag
domain is INTEGER (arguments, small constants, loaded locals, arithmetic
results), FUNCTION (a `LOAD_GLOBAL` function reference), NULL_VALUE (the
`LOAD_GLOBAL` call-NULL sentinel), BOOL (`True`/`False`) and NONE (the
`None` singleton). `COPY` (59) duplicates the entry at one-based depth
`oparg` (1 is TOS). `SWAP` (117) exchanges TOS with the indexed entry and
requires depth at least 2, matching the pinned runtime. Both move the value
and its tag atomically, so INTEGER, FUNCTION, NULL_VALUE, BOOL and NONE all
retain their distinct identity. A copied or swapped non-INTEGER tag cannot be
stored to an integer local or used as an arithmetic operand; integer
arithmetic (`BINARY_OP`, `UNARY_NEGATIVE`, `CALL_INTRINSIC_1`, `CALL_INTRINSIC_2`,
`RETURN_VALUE`, stores) requires INTEGER tags and faults `INVALID_OPCODE`
otherwise. General Python object ownership is out of scope, and no opcode in
this task produces BOOL or NONE values.

The host and FPGA check the minimum depth, accessible current-frame depth
and COPY capacity before writing. Hardware reports `INVALID_ADDRESS` for
zero depth (also depth 1 for SWAP), `STACK_UNDERFLOW` for a depth beyond SP,
and `STACK_OVERFLOW` for COPY on a full frame, in that priority order.
Unknown internal tags (above NONE) fault as `INVALID_OPCODE`. Indexed slot
arithmetic cannot cross a frame boundary; faults leave stack values, tags and
locals unchanged. Reset cancels pending stack writes in DECODE or EXECUTE.
`def add(a,b): a=b=a+b; return a+b` now runs its unchanged COPY and fused
store instructions. Bundled calls also preserve copied function/NULL pairs.

Each operation advances two bytes and consumes one instruction, with no
extra cycles. The indexed read and tag selection end at DECODE registers;
EXECUTE writes registered values and tags. This adds a stack selection
path; lint, Verilog-2001 elaboration and simulation do not establish its
physical synthesis cost or timing, which remain unmeasured.

## Updating argument locals

`STORE_FAST` (112) pops an INTEGER into local 0 or 1. Packed operands for
`STORE_FAST_LOAD_FAST` (113) and `STORE_FAST_STORE_FAST` (114) use the high
nibble for the first local and the low nibble for the second; each must be
0 or 1. The fused store/load first stores TOS and then replaces it with the
selected local's value, forwarding the newly stored value when slots alias.
The fused double store assigns TOS to the first local, then TOS1 to the
second and pops both. The second store wins when both destinations match.
For example, `def add(a,b): a=a+b; return a` runs without rewriting code.

All store operands, required depth and INTEGER tags are checked before any
local or stack write. Hardware faults are `INVALID_ADDRESS` for unsupported
slots, `STACK_UNDERFLOW` for missing values and `INVALID_OPCODE` for
FUNCTION/NULL tags, in that priority order. Locals remain integer-only.
Calls save the current, potentially modified locals and restore them on
return. Each run reloads both locals from its new arguments. The signature
still requires exactly two argument locals; no local-count metadata is added.
Store/load forwarding is registered in DECODE and writes in EXECUTE; there
are no extra execution cycles or new arithmetic paths. Physical timing of
the added selection paths has not been measured.

## Small integer constants

`LOAD_SMALL_INT` (94) pushes its unsigned one-byte operand (0..255) as an
INTEGER, advances two bytes and consumes one instruction. CPython 3.14.4's
[compiler](https://github.com/python/cpython/blob/v3.14.4/Python/flowgraph.c)
selects this opcode only for exact integers in that range; its
[runtime](https://github.com/python/cpython/blob/v3.14.4/Python/bytecodes.c)
indexes the immortal small-integer table. Every one-byte operand is valid;
`EXTENDED_ARG` remains unsupported. A literal 256 or a negative literal uses
`LOAD_CONST`, covered below. No constants table is added to CF14 bundles.
For example, `def add(a,b): return a+1` runs unchanged, including its caches.

The host and FPGA check stack capacity before a push; the FPGA reports
`STACK_OVERFLOW` without changing the stack on a full frame. `INT_MAX + 1`
reports the existing arithmetic `OVERFLOW`. The immediate is registered at
DECODE before EXECUTE writes the stack, with no new arithmetic datapath or
extra execution cycles. New physical synthesis/timing measurements are not
part of this change.

## Signed integer constants

`LOAD_CONST` (82) pushes the constant its plain co_consts-index operand
names, advancing two bytes with zero inline cache units, and consumes one
instruction. The constant travels separately through the transactional
`UPLOAD_CONSTANTS` table (issue #157): the host `function_constants` helper
builds a typed envelope from exactly the constants a function's `LOAD_CONST`
instructions reference, keeping each co_consts position as the device extent,
and the image bytes stay the exact pinned compiler output. For example,
`def add(a,b): return -1` compiles to `LOAD_CONST 1` with co_consts
`(1, -1)`; the unreferenced artifact `1` does not travel.

Only signed 32-bit integers are admitted. The host rejects None, bool, float,
string, aggregate, and out-of-int32 constants at compile time; the device
faults `INVALID_ADDRESS` when the table is unpublished, the extent was never
uploaded, or a shorter replacement dropped it — a stale entry is never served
silently, because the core's per-extent validity bits are dropped whenever an
idle `UPLOAD_CONSTANTS` frame is recognized and on RESET. The table is
device-global state: it persists across runs, is invalidated by RESET, and is
not frame-local. CF14 bundles share one device table across functions, so
per-function co_consts extents would collide; `LOAD_CONST` stays rejected in
bundle validation until per-function tables exist. Stack capacity is checked
at DECODE like every push. The constant is registered at DECODE (a
synchronous table read) before EXECUTE writes the INTEGER-tagged stack entry;
DECODE/EXECUTE boundaries are unchanged. Physical timing of the added table
read port has not been measured.

## Integer multiplication

The native core executes `BINARY_OP 5` (`NB_MULTIPLY`) on signed 32-bit integers:

```python
def multiply(a, b):
    return a * b
```

```sh
.venv/bin/fpga-python cpython-compile examples/multiply.py --function multiply -o build/multiply.cp14
.venv/bin/python -m sim.run_cpython examples/multiply.py --function multiply --a -7 --b 12
```

The simulation returns `-84`. Multiplication preserves the five inline cache
entries and consumes one instruction from the budget. A 32-step shift/add
operation adds **32 core cycles** to the normal instruction path. It retains a
64-bit product, including the signed multiplier's negative-weight top bit,
and checks that the final result is the sign extension of a signed 32-bit
integer before changing the operand stack. Overflow returns `OVERFLOW`
without output or a partial stack result. In particular, `65536 * 65536`
overflows even though its low 32 bits are zero; `INT_MIN * 1` succeeds and
`INT_MIN * (-1)` overflows.

Operand validation remains registered in DECODE. EXECUTE counts the instruction
once and initializes the multiplier; the core stays busy during all 32 steps.
Budget checks resume at the next instruction boundary. Reset aborts an active
multiply and discards its partial state. Completed results retain the existing
output-backpressure behavior.

The implementation uses a 64-bit accumulator, shifted multiplicand, multiplier
register and an add/subtract path rather than a combinational `*` operator.
It does not require a full 32-by-32 multiplication in one cycle. Actual resource
mapping and timing still need vendor synthesis and routing; no new DSP/LUT
counts or achievable clock period are claimed. Regressions cover signed
boundaries, all multiplier bit positions, random inputs, nested/mixed arithmetic,
instruction budgets, malformed input, UART-pin simulation, and resets before,
during and just before completion. New physical-board verification remains
pending; rebuild the native bitstream before using this instruction on hardware.
In-place multiplication, sequence repetition and arbitrary-precision values
remain unsupported.

## Integer subtraction

The native core executes `BINARY_OP 10` (`NB_SUBTRACT`) on two signed 32-bit
integers in left-minus-right order:

```python
def subtract(a, b):
    return a - b
```

```sh
.venv/bin/fpga-python cpython-compile examples/subtract.py --function subtract -o build/subtract.cp14
.venv/bin/python -m sim.run_cpython examples/subtract.py --function subtract --a 20 --b 22
```

The simulation returns `-2`. Subtraction consumes two operands and pushes one
integer result. Like addition, it advances over five unchanged inline cache
entries and counts as one instruction. Both paths register a signed 33-bit
result and its overflow decision in DECODE before the EXECUTE stack write.
Out-of-range differences return `OVERFLOW` without wrapping, including
`0 - INT_MIN`, `INT_MIN - 1`, and `INT_MAX - (-1)`.

Only `BINARY_OP` arguments 0, 5 and 10 are accepted. In-place subtraction,
arbitrary-precision results, overloaded operators and other numeric types are
not supported. Host validation requires the same zero-filled cache layout for
both arithmetic modes; the device independently checks modes, tags, stack
depth and code bounds. Regression coverage includes exact compiler-byte
preservation, boundaries, operand order, randomized differential calls, nested
calls, fault/reset recovery and UART-pin simulation. Subtraction has simulation
and lint verification; new routed timing and physical-board verification remain
pending. Rebuild the native bitstream to use subtraction on hardware.

## Integer negation

The native core also executes `UNARY_NEGATIVE 0` on integer operands:

```python
def negate(a, b):
    return -a
```

```sh
.venv/bin/fpga-python cpython-compile examples/negate.py --function negate -o build/negate.cp14
.venv/bin/python -m sim.run_cpython examples/negate.py --function negate --a -7 --b 0
```

The simulation returns `7`. Negation preserves operand-stack depth and consumes
one instruction. Both the host and RTL require a zero operand, a nonempty
stack and an integer value. Negating `-2147483648` returns `OVERFLOW`; even
double negation faults on its first step for that input. General objects and
overloaded `__neg__` are outside this bounded subset.

The RTL computes a signed 33-bit intermediate and registers the result and
overflow decision in DECODE before writing in EXECUTE, preserving the existing
pipeline boundary. Regressions cover both argument slots, nested calls,
repeated calls, bounds, faults, output backpressure/reset and UART-pin execution.
The existing physical timing and execution records below predate negation;
this instruction has simulation and lint verification, not a new routed-timing
or physical-board result. Rebuild the native bitstream before using it on hardware.

## Transport and hardware

The existing framed UART/CRC protocol is reused, with a separate native
bitstream. Its UPLOAD payload is a transport envelope:

```text
<4sII little endian>: "CP14", 0x00030e04, length of co_code in bytes
exact co_code bytes
zero alignment padding to an eight-byte boundary
```

The envelope contains no replacement opcodes or precomputed answer. Raw native
code is limited to 256 bytes. The loader validates the envelope and CRC, stages
the bytes in block RAM, and commits only a complete upload. `program_length`
means native code bytes for this bitstream. RUN carries `<Iii`: instruction
budget, argument `a`, argument `b`. Arguments are captured independently on
every call, so `CPythonSession.upload()` once followed by multiple `.call()`
operations uses the same code. OUTPUT carries the returned integer; DONE carries
the existing status/instruction/cycle fields. RESET invalidates the uploaded
image. Failed recognized uploads also invalidate stale code.

Build with the [ISE setup](atlys.md), checking the physical part selection:

```sh
ATLYS_PART=xc6slx45-2-csg324 bash boards/atlys/build.sh cpython
djtgcfg init -d Atlys
djtgcfg prog -d Atlys -i 0 -f build/atlys/cpython/atlys_cpython.bit
```

Connect J17 UART after programming. Keep external power on if moving a single
USB cable from Adept to J17. The native bitstream uses the same clock, UART pins
and LED meanings as the earlier VM design. Invoke:

```sh
.venv/bin/fpga-python cpython-hardware examples/add.py --a 20 --b 22 --port /dev/ttyUSB0 --json
.venv/bin/fpga-python cpython-hardware examples/add.py --a -7 --b 12 --port /dev/ttyUSB0 --json
```

Expected outputs are `42` and `5`. The earlier `hardware` command and FPVM image
format belong to the legacy custom VM bitstream and are rejected by this native
bitstream. The CP14 format is not a Python `.pyc` file.

## Regression coverage

```sh
.venv/bin/python -m unittest discover -s tests -v
```

The native tests compare exported bytes with a freshly compiled CPython code
object, include the inline caches and prove export never executes module code.
RTL tests use 37 argument pairs with a single unchanged upload; separate
functions return `a`, `b`, `a+a`, `b+b` and `(a+b)+a` to detect an implementation
that only hardwires an adder. They cover signed boundaries, overflow, budget
exhaustion, malformed native code, wrong image/run formats, corrupt/partial
upload invalidation, reset under output backpressure and maximum-length code
replacement. A Verilog-2001 UART-pin test exercises three runtime calls. Existing
custom-VM regressions remain part of the suite because the loader and transport
are shared. CI pins its Python image to 3.14.4.

Initial validation on 22 October 2026 passed all 78 tests and strict full-top
Verilator lint. ISE 14.7 generated the native bitstream for
`xc6slx45-2-csg324`: 3066 LUTs (11%), 1612 registers (2%), four RAMB8BWERs,
zero timing errors, and a 9.624 ns minimum period against the 10 ns constraint.
Bitgen reported no DRC errors and the RAMB8 initialization warning already
discussed in the Atlys guide; code and staging data are written before use.
Physical native-bytecode execution also passed: one unchanged upload handled
37 argument pairs, including `20 + 22 = 42`, `-7 + 12 = 5`, signed boundaries
and deterministic random inputs. Overflow/budget faults, separately compiled
local-load variants, corrupt-upload invalidation and reset/re-upload recovery
passed. The [physical evidence record](hardware/2026-10-22-cpython/README.md)
retains per-call transcripts, the verification harness, exact native bytes,
bitstream identity and complete timing/resource reports. Remote software and RTL
CI passed for the tested implementation.
