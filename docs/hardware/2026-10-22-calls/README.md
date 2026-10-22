# Native CPython CALL: physical Atlys results

On 22 October 2026, the Atlys executed Python-to-Python function calls using
unchanged CPython 3.14.4 bytecode. Implementation commit:
`117023e35c2088c8fc6116ad36d41859b9f92216`. The host exported and uploaded the
functions; argument handling, call frames, arithmetic and returns ran in FPGA logic.

```python
def add(a, b):
    return a + b


def entry(a, b):
    return add(a, b)
```

The physical CLI command:

```sh
.venv/bin/fpga-python cpython-hardware examples/function_call.py --function entry --a 20 --b 22 --port /dev/ttyUSB0 --json
```

returned `42`, `HALTED`, nine executed instructions and 112863 cycles. The entry
code was `80005c010000000000000000570134020000000000002300`; the callee code was
`800057012c00000000000000000000002300`. Both match the compiler's `co_code`,
including inline caches. The CF14 directory supplies function bindings without
rewriting opcodes or inlining calls.

## Physical regression checks

Run the committed [verification harness](../../../tools/verify_cpython_calls.py)
from the repository root after programming the native bitstream:

```sh
.venv/bin/python tools/verify_cpython_calls.py --port /dev/ttyUSB0
```

[results.json](results.json) retains all results and native code bytes:

- One unchanged bundle passed 26 argument pairs, including negative values,
  zero, signed 32-bit limits and 20 deterministic random pairs. Each call
  executed nine instructions.
- Nested argument evaluation preserved caller operands, locals and argument
  order: `(8, 3)` returned `17`, `(-7, 12)` returned `29`, and `(125, 126)`
  returned `503`, each in 24 instructions.
- Four simultaneously active frames returned `30`, `3` and `627` for those
  same pairs, each in 25 instructions.
- Excessive recursion returned `STACK_OVERFLOW`; a four-instruction shared
  budget returned `TIMEOUT` after exactly four instructions.
- Positive and negative overflow inside the callee returned `OVERFLOW` without
  producing a value.
- Replacing CP14 with CF14 and back preserved correct results and distinct
  four/nine instruction counts.
- An invalid callee extent returned `INVALID_IMAGE`. A corrupt upload disabled
  stale code; RESET and re-upload recovered to `42`. No received-frame decoder
  errors occurred.

The first harness attempt passed the 26 basic pairs, then stopped on indentation
in a host test fixture. That fixture was corrected and the complete harness was
rerun successfully. Expected values are calculated by the verification harness
only; production execution obtains results from the FPGA over UART.

## Build, measurement boundaries and limits

[metadata.json](metadata.json) records versions, target and bitstream SHA-256.
[timing.twr](timing.twr) and [routed.par](routed.par) retain the build reports:
6591 LUTs, 2996 registers, four RAMB8BWERs, minimum period 9.669 ns, and zero
timing errors against the 10 ns constraint. Programming succeeded through
volatile Adept JTAG; external power remained on during the move to J17 UART.
No flash writes were performed.

The implementation passed all 88 software/RTL tests and strict full-top lint
before programming. Its
[CI pipeline](https://gitlab.com/llazzaro/fpga_python/-/pipelines/2977970286)
also passed. The complete local suite was rerun after the harness fixture fix.

Successful-return cycle counts include waiting for UART value acceptance while
the RUN acknowledgment is serialized; 112863 cycles is not isolated computation
latency. At the constrained 100 MHz design clock it represents 1.12863 ms; the
clock was not independently measured. Host timings include serial buffering and
a 20 ms read timeout and exclude upload. Faults with no output have shorter
counts (for example, overflow: 21 cycles).

This is a bounded signed 32-bit integer runtime with at most four functions and
four active frames. Physical PCB revision and speed grade remain unknown; the
user identified `XC6SLX45 CSG324C`, and the build targets `xc6slx45-2-csg324`.
The [native-extension architectural problem](../../native-extension-gap.md)
remains open. CALL support provides no compiled C/Rust execution, CPython
extension ABI, general Python objects, Pydantic or FastAPI support.
