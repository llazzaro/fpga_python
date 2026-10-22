# Native CPython integer function: physical Atlys results

The Atlys executed the unchanged CPython 3.14.4 bytecode of `add(a, b)` on
22 October 2026. Source implementation: commit
`0b02095c48b6567506b0dbd8a45cceae9a48835a`. The host exported the function's
`co_code`, uploaded it once and supplied different arguments in subsequent RUN
commands. Arithmetic and instruction execution occurred in FPGA logic.

## Exact code and observable results

```python
def add(a, b):
    return a + b
```

The uploaded native bytes were:

```text
800057012c00000000000000000000002300
```

They encode `RESUME`, `LOAD_FAST_BORROW_LOAD_FAST_BORROW`, `BINARY_OP (+)`,
five inline cache entries, and `RETURN_VALUE`. All 18 bytes match CPython's
compiler output, without opcode translation. The CP14 upload header and zero
alignment padding are transport metadata, not replacement instructions.

Commands run against the physical board:

```sh
.venv/bin/fpga-python cpython-hardware examples/add.py --a 20 --b 22 --port /dev/ttyUSB0 --json
.venv/bin/fpga-python cpython-hardware examples/add.py --a -7 --b 12 --port /dev/ttyUSB0 --json
```

Both returned `HALTED`, four executed instructions and 112863 elapsed core
cycles, with returned values `42` and `5`, respectively. A subsequent test
uploaded the same code once and verified **37 argument pairs** without another
upload or FPGA configuration change, including negative values, zero, both
signed 32-bit limits, escaped UART bytes and 30 deterministic random pairs.

[results.json](results.json) retains each input/result, native bytes and checks.
[verify_hardware.py](verify_hardware.py) retains the actual verification harness;
run it from the repository root with the native bitstream configured and serial
support installed. Expected results are calculated only in this test harness
for comparison; the production CLI obtains its result solely from UART.

Additional physical checks passed:

- Positive and negative result overflow return `OVERFLOW`, without an output.
- Budgets zero and three return `TIMEOUT`, without an output.
- Separately compiled `return a`, `return b`, `a+a`, `b+b`, and `(a+b)+a`
  produce the correct distinct results, exercising the native instruction
  decoder beyond a fixed adder.
- A bad-CRC upload returns status 5 and disables the stale image; RUN then
  returns status 7 (`NO_IMAGE`). RESET and re-upload recover to `42`.
- Every received frame decoded successfully.

## Build and regression evidence

[metadata.json](metadata.json) records the tested part, software versions and
bitstream hash. [timing.twr](timing.twr) and [routed.par](routed.par) retain the
complete reports: 3066 LUTs (11%), 1612 registers (2%), four RAMB8BWERs,
9.624 ns minimum period, zero timing errors against the 10 ns constraint.
Programming succeeded through Adept JTAG and remained volatile; no flash writes.
The board stayed externally powered while the USB cable moved to J17.

All **78 tests** passed locally and in
[GitLab CI](https://gitlab.com/llazzaro/fpga_python/-/pipelines/2977849556),
including original VM regressions, byte-for-byte CPython export checks, native
instruction/fault tests, repeated runtime arguments and full UART-pin simulation.

The 112863-cycle hardware count includes waiting for UART return-value acceptance
while the RUN acknowledgment is serialized. At the constrained design clock of
100 MHz it represents 1.12863 ms; that clock was not independently instrumented.
Host call timings in `results.json` include buffering and a 20 ms read timeout
and exclude the earlier upload. They are not isolated arithmetic latency or a
CPU speedup measurement.

This milestone supports a bounded signed 32-bit integer domain, not general
CPython objects or arbitrary-precision arithmetic. The PCB revision and physical
speed grade remain unrecorded; the user identified `XC6SLX45 CSG324C`, and the
tested build uses the conservative `-2` target. See [the native contract](../../cpython.md).
