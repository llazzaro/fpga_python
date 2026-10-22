# FPGA Python MVP plan

Native milestone achieved: execute the genuine CPython 3.14.4 bytecode of
`add(a, b)` on the FPGA, with runtime integer arguments. Physical tests passed
37 argument pairs from one unchanged upload. This replaces the custom instruction
format as the direction for new Python compatibility work. The existing custom
VM remains a regression reference. See [the native bytecode plan and contract](docs/cpython.md).

Open architecture work: [native Python extensions](docs/native-extension-gap.md)
are not supported. Pydantic's Rust extension and its Python object/runtime needs
must be addressed before claiming Pydantic or FastAPI compatibility entirely on
Atlys. The independent bytecode milestone is now physically verified: genuine
CPython `CALL` between Python functions, with bounded call frames, arguments,
return values and regression tests. See the [CALL hardware evidence](docs/hardware/2026-10-22-calls/README.md).
This milestone does not close the native-extension problem.

Build a small processor that executes a restricted Python program from instruction memory on the available Digilent Atlys board. The first demonstration runs a loop, computes the sum of 1 through 10, and prints `55`. Start with a software reference model and RTL simulation, then run the same program on the Atlys.

This follows the hardware interpreter direction in [the research](RESEARCH.md). Success means correct execution and loading a second program without rebuilding the FPGA bitstream. Performance optimization comes after this works.

Implementation status: the compiler, software VM, RTL core, framed loader, host runner, and Atlys wrapper are implemented. Software, RTL simulation, and physical Atlys execution demonstrate `55` and `15`. ISE builds meet 100 MHz timing; heartbeat, UART echo, repeated execution, and malformed-upload/reset recovery have passed on hardware. [The evidence record](docs/hardware/2026-10-22/README.md) retains measurements and reports. PCB revision and speed grade remain unrecorded. See [README.md](README.md) for runnable commands.

## First Python example

Use [examples/sum_to_ten.py](examples/sum_to_ten.py):

```python
total = 0
i = 1
while i < 11:
    total = total + i
    i = i + 1
print(total)
```

Expected output:

```text
55
```

Run it with `python3 examples/sum_to_ten.py` using host Python, or follow the README to compile it and run the software or RTL VM. Both examples have also run on the physical board without changing the FPGA bitstream.

On the FPGA, the processor will execute every loop iteration and addition. The host will compile and upload the program, then display the integer produced by the hardware. Changing the loop bound from `11` to `6` must produce `15` using the same bitstream.

## Execution architecture

```text
Python source
    -> host compiler using Python ast
    -> small custom bytecode
    -> software VM / simulated RTL VM / FPGA VM
    -> integer output events
    -> host terminal
```

Use Python 3.14 for the initial host tools and record the exact tested version in project setup. Parse source with `ast.parse`, validate an explicit subset, and translate it into a stable instruction set. This is a deliberate simplification of the research proposal to translate CPython bytecode: an AST frontend avoids coupling the hardware to CPython instruction changes.

Use synthesizable Verilog-2001 for the processor and Verilator for simulation. Keep synthesis sources compatible with the Atlys ISE flow. Keep the core independent of the board. A simulation harness loads instruction memory and captures output; the board wrapper later provides the same interfaces over UART. Confirm simulator availability and supported versions during setup.

The FPGA runs a VM for the supported subset. The host compiler does not execute the source to precompute its answer. General CPython compatibility is outside this MVP.

## Atlys hardware target

The board has a Spartan-6 LX45 with speed grade -3, a 324 pin package, a 100 MHz oscillator, and a USB-UART bridge. Program the FPGA through the Adept USB interface; use the separate USB-UART interface for application traffic. The [Digilent reference manual](https://digilent.com/reference/_media/atlys:atlys:atlys_rm_v2.pdf) describes these connections and applies to revision C. Confirm the physical board revision and FPGA marking before freezing the part selection and pin constraints.

Use ISE 14.7 for synthesis, implementation, and bitstream generation. AMD documents Spartan-6 support in [ISE Design Suite 14.7](https://docs.amd.com/v/u/en-US/wp368_ISE_Design_Suite). Validate the programming path with Digilent Adept, or iMPACT with the Digilent plugin, on the chosen host before VM integration.

Keep the initial design in one 100 MHz clock domain, with a 10 ns timing constraint. If timing fails, generate a slower clock through the device clocking resources and update the constraints and UART divider. The advertised device clock capability is not a promised clock rate for this processor.

Use on-chip storage for the MVP. With two 32 bit words per instruction, the 256 instruction image occupies 2 KiB; the operand stack and variable slots occupy another 192 bytes before control state and buffers. This is a modest storage target; confirm actual memory inference and resource use after synthesis. DDR2, HDMI, Ethernet, and a MicroBlaze system are unnecessary for this demo.

Use 115200 baud, 8 data bits, no parity, and one stop bit as the initial UART setting. Synchronize the asynchronous UART receive input, synchronize and debounce user buttons, and release reset synchronously. Add LEDs for ready, running, done, and fault states so board debugging does not depend entirely on serial output.

## Supported Python subset

| Feature | MVP behavior |
| --- | --- |
| Values | Signed 32 bit integers; comparisons yield internal values 0 or 1 |
| Variables | Up to 16 module level variables, assigned before being read |
| Expressions | Integer literals, `+`, and `<`; negative integer literals allowed |
| Statements | Assignment, `while`, and `print(integer_expression)` |
| Output | One signed integer per print call, displayed as decimal by the host |
| Arithmetic overflow | Stop with an explicit overflow status; never silently wrap |
| Other syntax | Reject at compile time with a source location and useful message |

Exclude imports, strings, floats, collections, functions, recursion, exceptions, multiplication, division, and general builtins. Reserve `print` so programs cannot reassign it. A condition must be a `<` comparison; chained comparisons and loop `else` clauses are unsupported.

Validate variable initialization conservatively: an assignment inside a loop does not guarantee initialization after the loop. Reject uninitialized reads, including reads from the variable being assigned for the first time. Range check literals and arithmetic results against signed 32 bit bounds.

## Small instruction set

Use a stack machine with a program counter, a 32 entry operand stack, 16 variable slots, and space for 256 instructions. Each instruction has an opcode word and a 32 bit operand word. Freeze opcode numbers, byte order, and the binary file header in milestone 1; use the same format in all three execution backends.

| Instruction | Effect |
| --- | --- |
| `PUSH value` | Push a signed integer literal |
| `LOAD slot` | Push a variable value |
| `STORE slot` | Pop into a variable slot |
| `ADD` | Pop right and left operands; push their sum or report overflow |
| `LT` | Pop right and left operands; push 1 if left is less than right, else 0 |
| `JUMP address` | Set the program counter to an instruction index |
| `JUMP_IF_FALSE address` | Pop the condition; jump when it is zero |
| `PRINT_INT` | Pop a value and emit an output event |
| `HALT` | Finish successfully |

The compiler checks program size, variable count, and maximum stack depth. The VM also traps invalid instructions, invalid addresses, stack faults, and reads from uninitialized slots. Reset clears runtime state before each execution. Set a configurable instruction budget so an infinite loop terminates with a timeout status.

Keep the first RTL implementation simple: a fetch/decode/execute state machine with synchronous instruction memory. Output uses a valid/ready handshake, so the VM pauses until each value is accepted. Count executed instructions separately from elapsed clock cycles, including output stalls.

## Implementation milestones

### 1 Compile and execute in software

Create a Python package containing the subset validator, bytecode compiler, disassembler, and reference VM. Add a CLI that accepts a source file, emits a program image, and runs it in the reference VM. Document the language rules and binary format.

Acceptance: the example prints exactly `55`, the modified example prints `15`, and disassembly contains a backward jump proving the loop remains executable code. Test zero and multiple loop iterations, signed comparison, negative addition, overflow, unsupported syntax, uninitialized variables, and instruction budget exhaustion. Compare supported terminating programs with host Python; check explicit overflow status separately because Python integers do not overflow.

### 2 Execute the same bytecode in RTL simulation

Implement the stack machine and a Verilator harness. Load the exact image produced by milestone 1, collect output events, and expose completion status, cycle count, and instruction count. Use one shared fixture set to compare reference VM results with RTL results.

Acceptance: both example variants produce the same outputs in software and RTL. Exercise backward branches, stack and address faults, overflow, reset followed by rerun, and delayed output acceptance. A timed out or malformed program must finish with an explicit error status.

### 3 Load and run on Atlys

Create `boards/atlys/` with the exact FPGA part selection, UCF pin and timing constraints, a Verilog board wrapper, build scripts, and programming instructions. Obtain pin assignments from the official constraints or schematic matching the physical board revision. Record the tested host OS, ISE installation, programming software, and serial driver. Hardware integration depends on access to the board and its toolchain; the simulated demo can be completed first.

First build and program a small LED heartbeat, then a UART echo design. Verify programming, clock, reset, and bidirectional serial communication before connecting the VM. Use a volatile FPGA configuration for initial development; defer persistent SPI flash configuration until the demo works.

Use a small versioned serial protocol with commands to reset, upload, run, and read status. Uploads include length and checksum validation and must receive an acknowledgment before execution. Transfer the complete program into on-chip memory before starting. Return integer output records followed by completion or fault status and counters. Decimal formatting happens on the host.

Acceptance: upload and run the original example and receive `55`; upload the modified program and receive `15` without resynthesis or reprogramming the FPGA configuration. Repeat runs after reset and verify that malformed uploads fail without running stale code. Capture the terminal transcript and synthesis resource report.

### 4 Package a reproducible demonstration

Document setup, supported tool versions, simulation commands, board programming, and example execution. Add CI checks for the compiler/reference VM and, where the runner supports it, RTL simulation. Report simulated or measured core cycles separately from upload and terminal latency.

Acceptance: a fresh checkout can reproduce the software and simulated results from the instructions. A user with the selected board can follow the hardware instructions and obtain `55`. Present timing as a measurement of this implementation; a speedup claim requires a separate fair benchmark.

## Repository layout

```text
examples/sum_to_ten.py         First program, already runnable in host Python
src/fpga_python/              Validator, compiler, bytecode, VM, and CLI
rtl/                         Board independent Verilog-2001 processor
sim/                         Verilator harness and output capture
boards/atlys/                UART wrapper, UCF constraints, and ISE build scripts
tests/                       Shared program fixtures and behavioral checks
docs/                        Instruction format and serial protocol
```

The next hardware step is to verify the physical board revision and ISE setup, then program the heartbeat, UART echo, and VM designs in order. Defer GPIO, more Python syntax, and optimization until the two program variants execute correctly on the same physical hardware configuration.

## GitLab implementation backlog

Follow progress in the [MVP tracking issue](https://gitlab.com/llazzaro/fpga_python/-/work_items/13). Each implementation issue includes acceptance criteria and prerequisite issue numbers.

| Issue | Milestone | Depends on |
| --- | --- | --- |
| [#1 Freeze the Python subset and bytecode specification](https://gitlab.com/llazzaro/fpga_python/-/work_items/1) | M1 | None |
| [#2 Implement the Python subset validator and compiler](https://gitlab.com/llazzaro/fpga_python/-/work_items/2) | M1 | #1 |
| [#3 Implement the software reference VM](https://gitlab.com/llazzaro/fpga_python/-/work_items/3) | M1 | #1 |
| [#4 Add the CLI and shared example fixtures](https://gitlab.com/llazzaro/fpga_python/-/work_items/4) | M1 | #2, #3 |
| [#5 Set up the Atlys ISE build and LED heartbeat](https://gitlab.com/llazzaro/fpga_python/-/work_items/5) | M3 | None |
| [#6 Implement the synthesizable bytecode processor](https://gitlab.com/llazzaro/fpga_python/-/work_items/6) | M2 | #1, #3 |
| [#7 Verify RTL against the reference VM in Verilator](https://gitlab.com/llazzaro/fpga_python/-/work_items/7) | M2 | #4, #6 |
| [#8 Implement and verify Atlys UART communication](https://gitlab.com/llazzaro/fpga_python/-/work_items/8) | M3 | #5 |
| [#9 Specify the versioned UART loader protocol](https://gitlab.com/llazzaro/fpga_python/-/work_items/9) | M3 | #1 |
| [#10 Implement the serial loader and host runner](https://gitlab.com/llazzaro/fpga_python/-/work_items/10) | M3 | #6, #8, #9 |
| [#11 Integrate and demonstrate the Python VM on Atlys](https://gitlab.com/llazzaro/fpga_python/-/work_items/11) | M3 | #4, #5, #7, #10 |
| [#12 Publish reproducible setup, CI, and demo measurements](https://gitlab.com/llazzaro/fpga_python/-/work_items/12) | M4 | #4, #7, #11 |

Start with #1 to freeze the shared contract and #5 to validate ISE and the physical board. Complete #2 and #3 before the software demo in #4; use those fixtures for RTL verification in #7. The hardware demonstration in #11 requires the verified core, working UART transport, and loader. Finish with the reproducible walkthrough and CI in #12.
