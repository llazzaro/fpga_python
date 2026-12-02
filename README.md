# FPGA Python

**Run Python bytecode in hardware.**

[![Tests](https://github.com/llazzaro/fpga_python/actions/workflows/tests.yml/badge.svg)](https://github.com/llazzaro/fpga_python/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![CPython 3.14.4](https://img.shields.io/badge/CPython-3.14.4-3776AB.svg)](docs/cpython.md)

FPGA Python is an experimental bytecode processor that executes a small subset
of Python directly in FPGA logic. Its native core runs **unchanged CPython
3.14.4 function bytecode**, including inline caches, with integer arguments
supplied at runtime.

```python
def add(a, b):
    return a + b


def entry(a, b):
    return add(a, b)
```

Compile it, upload it once, and call it repeatedly with different arguments.
The FPGA executes the instructions and returns the result. The exporter
preserves each function's `co_code`; it never runs the function to compute an
answer.

## What works today

- **Native CPython bytecode:** integer addition, subtraction, multiplication and negation,
  small nonnegative integer constants, argument loads, returns, and calls between statically defined Python functions.
- **Bounded call frames:** nested calls, up to four functions and four active
  frames, with explicit faults when limits are exceeded.
- **A separate custom VM:** integer variables, addition, comparisons, `while`
  loops, and integer output, with a software reference interpreter.
- **End-to-end execution:** bytecode export, disassembly, RTL simulation,
  framed UART uploads, and physical FPGA verification.
- **Checked failure paths:** arithmetic overflow, instruction budgets, invalid
  images, stack bounds, CRC errors, and reset/re-upload recovery.

This is a bounded integer runtime. General Python objects, arbitrary-precision
integers, imports, native extensions, Pydantic, and FastAPI are not supported.
The [native-extension design gap](docs/native-extension-gap.md) explains the
remaining architectural work.

## Quick start

Use **CPython 3.14.4 exactly** for the native bytecode path. Bytecode and inline
cache layouts depend on the interpreter version.

```sh
git clone https://github.com/llazzaro/fpga_python.git
cd fpga_python
python3.14 -m venv .venv
.venv/bin/python -m pip install -e .
mkdir -p build
```

### Run the software demo

The custom VM needs no FPGA or RTL simulator:

```sh
.venv/bin/fpga-python run examples/sum_to_ten.py
# 55

.venv/bin/fpga-python run examples/sum_to_five.py
# 15
```

### Export real CPython bytecode

```sh
.venv/bin/fpga-python cpython-compile examples/add.py -o build/add.cp14
.venv/bin/fpga-python cpython-disassemble build/add.cp14
```

### Execute it in RTL simulation

Install Verilator, Icarus Verilog, Make, and a C++ compiler. On Ubuntu:

```sh
sudo apt-get update
sudo apt-get install -y verilator iverilog make g++
```

Run a single function or a function call chain:

```sh
.venv/bin/python -m sim.run_cpython examples/add.py --a 20 --b 22
.venv/bin/python -m sim.run_cpython examples/function_call.py --function entry --a 20 --b 22
```

Both commands report `"outputs": [42]` and `"status": "HALTED"`, along with
instruction and cycle counts. The first invocation builds the simulator.

## Supported operations

See the [complete CPython bytecode checklist](docs/bytecode-checklist.md) for
implemented instructions, missing operations, and the runtime work needed for
full Python compatibility.

The native CPython core and the custom VM use separate instruction sets and
image formats. Features in one path do not imply support in the other.

### Native CPython core

| Operation | Supported instructions | Current scope |
| --- | --- | --- |
| Function entry | `RESUME 0` | Initial instruction only |
| No operation | `NOP 0` | Advances to the next instruction |
| Load an argument | `LOAD_FAST`, `LOAD_FAST_BORROW` | Local slots 0 and 1 |
| Load two arguments | `LOAD_FAST_LOAD_FAST`, `LOAD_FAST_BORROW_LOAD_FAST_BORROW` | Fused loads of local slots 0 and 1, including repeated slots |
| Rearrange the operand stack | `COPY`, `SWAP` | One-based depths; preserves INTEGER, FUNCTION and NULL tags within the current frame |
| Update argument locals | `STORE_FAST`, `STORE_FAST_LOAD_FAST`, `STORE_FAST_STORE_FAST` | Integer locals 0 and 1; fused aliases follow store order |
| Small integer constants | `LOAD_SMALL_INT` | Immediate values 0 through 255 |
| Integer addition | `BINARY_OP 0` | Signed 32-bit `+`; overflow produces a fault |
| Integer subtraction | `BINARY_OP 10` | Signed 32-bit `-`; overflow produces a fault |
| Integer multiplication | `BINARY_OP 5` | Signed 32-bit `*`; full 64-bit product checked for overflow; 32 extra core cycles |
| Integer negation | `UNARY_NEGATIVE` | Signed 32-bit unary `-`; negating `INT_MIN` produces an overflow fault |
| Resolve a function | `LOAD_GLOBAL` | Static references to functions in the same bundle, with the NULL call sentinel |
| Call a function | `CALL 2` | Exactly two positional integer arguments |
| Run a unary intrinsic | `CALL_INTRINSIC_1 5` | `INTRINSIC_UNARY_POSITIVE` on one integer operand; identity result |
| Run a binary intrinsic | `CALL_INTRINSIC_2` | Dispatch rejects every selector; none works in the bounded integer subset |
| Return an integer | `RETURN_VALUE` | Returns to the caller or sends the outermost result to the host |
| Inline cache layout | `CACHE` entries | Preserved and skipped according to the owning instruction; not executed independently |

Each function has two argument locals and at most 256 code bytes. A single
function image has four operand-stack entries; bundled functions have eight
entries per frame, with at most four functions and four active frames.
Recursion is bounded by that frame limit. Comparisons, loops, general constant pools,
additional local variables, keyword calls, builtin calls, and native calls are
not supported by this path.

See the [native bytecode guide](docs/cpython.md) and
[function-call contract](docs/cpython-calls.md) for validation rules and formats.

### Custom VM

| Operation | Python source or behavior | VM instructions |
| --- | --- | --- |
| Integer literals | Signed 32-bit literals, including negative values | `PUSH` |
| Variables | Assign and read integer variables | `STORE`, `LOAD` |
| Addition | `a + b` | `ADD` |
| Less-than comparison | `a < b`; yields integer `0` or `1` | `LT` |
| Loops | `while a < b:` | `JUMP_IF_FALSE`, `JUMP` |
| Integer output | `print(expression)` | `PRINT_INT` |
| Completion | Stop after the last statement | `HALT` |

The custom VM supports up to 256 instructions, 16 variables, and 32 stack
entries. Overflow faults instead of wrapping. Functions, imports, strings,
floats, containers, and general Python syntax are outside its source subset.

For example, [`sum_to_ten.py`](examples/sum_to_ten.py) executes this loop and
returns `55`:

```python
total = 0
i = 1
while i < 11:
    total = total + i
    i = i + 1
print(total)
```

See the [language and bytecode contract](docs/bytecode.md) for exact semantics.

## Run on an FPGA

The RTL includes board wrappers, pin constraints, and a tested hardware build
flow. Follow the [board setup guide](docs/atlys.md) and
[native hardware instructions](docs/cpython.md#transport-and-hardware) to build
and program the matching bitstream. Support for another board requires adapting
the wrapper, clock, pin constraints, and toolchain.

Install serial support, then call an uploaded function through the UART loader:

```sh
.venv/bin/python -m pip install -e '.[serial]'
.venv/bin/fpga-python cpython-hardware examples/add.py --a 20 --b 22 --port /dev/ttyUSB0 --json
```

Use the actual serial device for your board. The native core and custom VM
require their respective bitstreams and image formats.

Physical checks verified native addition across **37 argument pairs from one
upload**, plus function calls across **26 argument pairs**, nested calls, four
active frames, and fault recovery. The custom VM also executed the two example
loops and returned `55` and `15`.

Full transcripts, timing reports, and reproduction scripts are preserved in the
[native addition record](docs/hardware/2026-10-22-cpython/README.md),
[function-call record](docs/hardware/2026-10-22-calls/README.md), and
[custom VM record](docs/hardware/2026-10-22/README.md).
These are functional verification results; no performance advantage over a CPU
is claimed.

## Tests and GitHub Actions

Run the complete suite locally:

```sh
.venv/bin/python -m unittest discover -s tests -v
```

The [GitHub Actions workflow](.github/workflows/tests.yml) runs on pushes to
`main`, pull requests, and manual dispatch, using CPython 3.14.4:

| Job | Checks |
| --- | --- |
| Software | Compiler, bytecode formats, reference VM, CLI, transport, and native export; uploads generated fixtures as an artifact |
| RTL | Native and custom cores, framed loader, UART, board elaboration, and UART-pin simulations |

The suite currently contains **127 tests**. Simulator-dependent tests skip when
their tools are missing locally; CI installs those tools. Physical-board checks
require hardware and the separate vendor toolchain and are run outside CI.

## Explore the project

| Location | Contents |
| --- | --- |
| [`src/fpga_python/`](src/fpga_python/) | Compiler, exporter, image formats, CLI, transport, and software VM |
| [`rtl/`](rtl/) | Bytecode processors, system integration, loader, and UART |
| [`sim/`](sim/) | RTL runners and simulation harnesses |
| [`examples/`](examples/) | Small programs and functions to try |
| [`tests/`](tests/) | Software and RTL regressions |
| [`docs/`](docs/) | Runtime contracts, hardware setup, and verification evidence |

The [MVP plan](MVP_PLAN.md) tracks the implementation direction, and
[research notes](RESEARCH.md) explain the compatibility goals and limits.

## Contributing

Bug reports, reproducible examples, documentation improvements, and focused
pull requests are welcome through [GitHub Issues](https://github.com/llazzaro/fpga_python/issues)
and pull requests. Include relevant tests when changing instructions, runtime
behavior, or the serial protocol, and update the corresponding contract docs.

Enable the tracked pre-commit hook in each clone, with `project-health` available
on your Git process's `PATH` and the CPython 3.14.4 `.venv` from Quick start:

```sh
git config --local core.hooksPath .githooks
```

The hook first runs `project-health check --staged --fail-on-new --format console`
on the staged snapshot against HEAD. It then runs the full test suite with
`.venv/bin/python -m unittest discover -s tests -v` against the working tree.
The health scan excludes unstaged edits; the tests include them. New or worsened
health findings, configured gate failures, analysis errors, failing tests, or
missing required tools block the commit. Simulator-dependent tests follow the
suite's existing skip behavior when their tools are unavailable. Git hook
configuration is local to each clone; repeat the setup command after cloning.

## License

[MIT](LICENSE) © 2026 Leonardo Lazzaro.
External tools, including Xilinx/AMD ISE, are obtained separately under their
respective licenses.
