# Python on the Atlys FPGA

A bytecode processor targeting the Digilent Atlys Spartan-6 board. The native
path executes **unchanged CPython 3.14.4 instructions** for small integer
functions. Physical FPGA tests verified `add(20, 22) = 42`, `add(-7, 12) = 5`
and 35 further argument pairs with one upload. The [native hardware record](docs/hardware/2026-10-22-cpython/README.md)
includes exact bytecode, transcripts, regression results and timing reports.

The earlier custom-VM prototype computed `55` and `15` on the board using the
same configuration; [its evidence](docs/hardware/2026-10-22/README.md) remains
available as a working reference. Those loops execute in the legacy VM; their
results are not precomputed by the compiler.

## Direct CPython bytecode

The native implementation executes **real CPython 3.14.4 instructions** for
[`add(a, b)`](examples/add.py). The host copies `co_code` unchanged, including
inline caches; it supplies integer arguments at runtime and displays the
FPGA's returned value. It does not translate this function into custom opcodes.

```sh
.venv/bin/fpga-python cpython-compile examples/add.py -o build/add.cp14
.venv/bin/fpga-python cpython-disassemble build/add.cp14
.venv/bin/python -m sim.run_cpython examples/add.py --a 20 --b 22
.venv/bin/python -m sim.run_cpython examples/function_call.py --function entry --a 20 --b 22
```

See [the native CPython guide](docs/cpython.md) for the separate bitstream,
hardware commands, supported integer domain and regression coverage. The
earlier custom VM below remains a tested reference and uses different images.

The [function-call milestone](docs/cpython-calls.md) adds genuine `LOAD_GLOBAL`
and `CALL` instructions, runtime arguments, bounded call frames and nested
returns. The selected function's bytecode is not inlined or rewritten.
[Physical Atlys checks](docs/hardware/2026-10-22-calls/README.md) passed for
26 argument pairs from one upload, nested calls, four active frames and fault recovery.

The [native-extension architectural problem](docs/native-extension-gap.md)
remains open: compiled packages such as `pydantic-core` need a native execution
path and Python runtime interfaces. Small bytecode features such as
Python-to-Python calls can proceed independently. Pydantic and FastAPI are not
currently supported.

## Run the legacy software demo

Use Python 3.14. The tested local version is 3.14.4. From the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/fpga-python run examples/sum_to_ten.py
.venv/bin/fpga-python run examples/sum_to_five.py
.venv/bin/python tools/generate_fixtures.py
.venv/bin/fpga-python disassemble build/fixtures/sum_to_ten.fpvm
.venv/bin/fpga-python run build/fixtures/sum_to_ten.fpvm --image --json
```

Expected example outputs are `55` and `15`. The JSON software result includes status, stopping program counter, and executed instruction count. The generated fixtures include binary images, disassembly, and expected results for all shared scenarios.

## Run the legacy RTL demo

Install Verilator, a C++ compiler, and Make. Icarus Verilog is also required for the UART tests. Local verification uses Verilator 5.032 and Icarus Verilog 12.0.

```sh
.venv/bin/python sim/run_vm.py build/fixtures/sum_to_ten.fpvm
.venv/bin/python sim/run_vm.py build/fixtures/sum_to_five.fpvm
.venv/bin/python sim/run_vm.py build/fixtures/sum_to_ten.fpvm --stall-cycles 7 --repeat 2
.venv/bin/python -m unittest discover -s tests -v
```

The first simulation invocation builds the Verilated processor under `build/vm/`. It loads the same binary format used by the software VM and checks completion within a bounded run. Differential tests compare outputs, fault status, instruction counts, and stopping program counters; they also exercise output backpressure and reset/rerun behavior. Missing simulator tools cause the corresponding tests to skip locally; the GitHub Actions RTL job installs the required tools explicitly.

The system tests also compile Python, frame its binary image using the host protocol, pass the bytes through the RTL loader, and decode the resulting output/completion frames. They upload the two examples into the same simulated processor and verify `55` followed by `15`. A board wrapper smoke test repeats both compiled examples through the actual UART RX/TX pins in simulation. Dedicated UART tests exercise every byte value and framing-error recovery.

With no output backpressure at the core interface, the current simulation reports 141 attempted instructions and 424 core cycles for the first example, and 76 instructions and 229 cycles for the second. These are RTL simulation counts, excluding upload and UART serialization. At the constrained 100 MHz design clock they correspond to 4.24 and 2.29 microseconds of unstalled core time. The physical UART runs each reported 112,866 core cycles including output backpressure while the RUN acknowledgment is serialized. Measured host reset/upload/run totals were about 60 ms with a 20 ms serial read timeout. These boundaries differ; no speedup claim is made. See the [measurement record](docs/hardware/2026-10-22/README.md).

## Supported source

The subset provides signed 32 bit integer literals, variables, addition, less-than comparisons, assignment, `while` with a less-than condition, and `print` with one integer expression. Comparison values are represented and printed as integers 0 or 1. Arithmetic overflow stops with an explicit fault. Unsupported source is rejected with a source location.

Imports, strings, floats, arbitrary precision integers, functions, containers, and other Python features are outside this MVP. See the [language and bytecode contract](docs/bytecode.md) and [RTL interface](docs/rtl.md) for exact semantics and limits.

## Atlys preparation

Follow the [Atlys setup guide](docs/atlys.md) to verify board revision, FPGA marking, pin constraints, ISE 14.7, LED heartbeat, and UART echo before integrating the VM. ISE builds, heartbeat, binary UART echo, and both Python programs have been verified on the physical board. The reported chip marking confirms XC6SLX45 / CSG324; speed grade and PCB revision remain unrecorded. The tested build targets `xc6slx45-2-csg324` conservatively. Keep initial programming volatile so it does not overwrite an existing flash configuration.

The [serial protocol](docs/serial_protocol.md) defines program upload and execution. The host client is available with optional serial support:

```sh
.venv/bin/python -m pip install -e '.[serial]'
.venv/bin/fpga-python hardware examples/sum_to_ten.py --port /dev/ttyUSB0 --json
.venv/bin/fpga-python hardware examples/sum_to_five.py --port /dev/ttyUSB0 --json
```

Use the actual USB-UART device for your board. This command requires the matching VM/loader FPGA configuration, rather than the UART echo design. It resets the loader, uploads the complete program, starts execution, and displays returned values; it fails on protocol errors, VM faults, or a wall-clock timeout.

The [MVP plan](MVP_PLAN.md) describes remaining hardware acceptance work. Report bugs and propose improvements through [GitHub Issues](https://github.com/llazzaro/fpga_python/issues). The [research](RESEARCH.md) explains the design direction and compatibility limits.

## Contributing

Contributions are welcome through GitHub issues and pull requests. Use Python
3.14.4 exactly for the native CPython bytecode path. Install Verilator, Icarus
Verilog, Make and a C++ compiler to run the complete simulation suite:

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m unittest discover -s tests -v
```

GitHub Actions runs the software and RTL checks on pushes to `main` and pull
requests. Physical-board checks require an Atlys and the separate ISE toolchain;
they are not run in CI. Include relevant tests and update documentation when
changing supported instructions, the wire protocol or board behavior.

## License

This project's source code is available under the [MIT License](LICENSE).
Xilinx/AMD ISE and other external tools are not included; obtain them separately
under their respective licenses.
