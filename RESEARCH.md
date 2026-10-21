# A Python interpreter implemented on an FPGA

Research date: 21 October 2026.

Yes, it is feasible, and working prototypes already exist. A restricted Python processor is a credible engineering project. A complete replacement for CPython, with broad library compatibility and better performance on ordinary applications, is a much harder proposition.

My assessment: the strongest opportunities are predictable response times, direct interaction with hardware, and acceleration of selected computations. General Python performance does not improve automatically just because the interpreter is implemented in FPGA logic.

## What exactly would run on the FPGA?

There are four approaches worth distinguishing:

| Approach | What runs in FPGA logic | Likely value |
| --- | --- | --- |
| Run MicroPython on a soft CPU | A conventional processor, such as RISC-V, which executes a software interpreter | A practical embedded Python environment; no inherent interpreter speed advantage |
| Build a Python bytecode processor | Instruction decoding, stack operations, arithmetic, and some runtime behavior implemented as hardware | Closest to the proposed idea; promising for a carefully chosen language subset |
| Compile Python into application circuits | Hardware specialized for a function or algorithm | Can expose parallelism and pipelines, with language restrictions and a hardware compilation step |
| Use Python to control FPGA accelerators | Selected computations run in logic; Python runs on a host CPU | A practical way to accelerate an existing Python application |

These are established approaches. [MicroPython on LiteX](https://enjoy-digital.github.io/posts/micropython-on-litex/) demonstrates the soft CPU route. [Polyphony](https://github.com/polyphony-dev/polyphony) compiles a Python subset into synthesizable Verilog. [PYNQ](https://pynq.readthedocs.io/en/v3.1/pynq_overlays.html) lets Python running on the processor control FPGA hardware libraries.

A hardware bytecode processor can load different programs into instruction memory without rebuilding its FPGA configuration. Compiling each application into its own circuit is a different workflow.

## Who has tried it?

### pyCPU: an early hardware Python processor

The original [pyCPU project](https://pycpu.wordpress.com/) implements a processor in MyHDL that executes a very restricted instruction set resembling Python bytecode. Its author reports that most supported instructions execute in one clock cycle and describes instantiating multiple independent cores. A [GitHub mirror](https://github.com/deepakkarki/pycpu) contains the implementation.

This is useful prior art for a small prototype. It is not evidence of complete Python compatibility or a general performance advantage.

### RunPyXL: a working Python-oriented processor

[RunPyXL](https://www.runpyxl.com/gpio) compiles Python source through CPython bytecode into a custom instruction set. Its processor runs at 100 MHz on a Zynq-7000 FPGA, using an Arty-Z7-20 board. The ARM processor handles application setup and memory preparation.

The author reports GPIO round-trip latency of **480 ns**, compared with **14,741 ns** on a MicroPython PyBoard: approximately **31 times lower latency** in that test. The demonstration uses compiler intrinsics for GPIO access and predictable low-latency memory.

This demonstrates a useful embedded capability, but the comparison involves different boards and hardware APIs. It does not establish that general Python code runs 31 times faster. The project's [FAQ](https://www.runpyxl.com/faq) explicitly says broader benchmarking is needed, describes missing features, and states that the project is not currently open source.

### A 2026 IEEE paper: direct execution of CPython bytecode

Gustavo C. G. Melo and colleagues published *A Hardware Architecture for Native Execution of Python Bytecode on FPGA: A Proof-of-Concept* in IEEE Access on 10 June 2026. It implements a synthesizable Verilog VM on a Basys 3 Artix-7 board. [Publication](https://doi.org/10.1109/ACCESS.2026.3701603); [author manuscript and full text](https://www.researchgate.net/publication/406900015_A_Hardware_Architecture_for_Native_Execution_of_Python_Bytecode_on_FPGA_A_Proof-of-Concept).

The important limits are fixed-width integer values, a restricted opcode subset, and simplified built-in calls. Control-flow instructions, general function execution, exceptions, and comprehensive memory management remain outside the prototype's scope. The authors did not include a direct CPython performance comparison because the execution models were not equivalent.

For a simple ten-instruction sequence, they report 310 ns of active execution at 100 MHz, averaging 3.1 cycles per instruction. Host-observed latency for their ten-instruction experiment was approximately 259 ms, dominated by the instruction-delivery and communication path. These measure different parts of the system; the core timing is not application throughput.

This establishes feasibility for a small bytecode engine, while leaving substantial language implementation work.

### PyJIT2FPGA: related evidence for accelerating loops

The March 2026 ACM paper *Practical Python FPGA Acceleration with Fast Just-In-Time Compilation and Configuration* presents PyJIT2FPGA. It compiles selected Python loops onto a reconfigurable hardware overlay rather than implementing a complete Python interpreter. [Paper](https://doi.org/10.1145/3797265).

Its evaluation reports large improvements over interpreted Python and selected results up to 4.2 times faster than optimized C. However, the comparison platform matters: optimized C on the tested 16-core x86 system outperformed cached FPGA kernels by 7.6 times on average. The experiments use a 300 MHz overlay and large input arrays.

This supports investigating particular workloads. It also shows why a large speedup over interpreted Python is insufficient to establish an advantage over other ways of running the same computation.

## Would it actually be faster or better?

The following conclusions are engineering assessments informed by the examples above, not measured predictions for a new design.

### Removing instruction dispatch helps, but Python does more than dispatch

Implementing instruction decoding in logic can reduce the overhead of a software interpreter. But an operation such as `a + b` can mean integer arithmetic, string concatenation, or a call to a user-defined method. Supporting general Python also requires object storage, allocation and reclamation, dictionary and attribute access, exceptions, and arbitrary-precision integers. These behaviors follow from Python's [data model](https://docs.python.org/3/reference/datamodel.html).

A fixed-width integer adder solves only one case. A compatible implementation needs additional hardware, runtime software, or a fallback path for the others. CPython already specializes operations based on observed types and values; its [specializing interpreter design](https://peps.python.org/pep-0659/) illustrates how much performance work concerns lookup and call behavior as well as dispatch.

### Parallel hardware needs work that can run in parallel

A sequential bytecode engine still follows a program's dependencies. Placing it on an FPGA does not automatically execute an ordinary Python loop in parallel.

An illustrative calculation: a hypothetical engine completing one bytecode per cycle at 100 MHz delivers 100 million bytecodes per second. A hypothetical 3 GHz CPU spending 30 cycles per bytecode reaches the same rate. Actual results depend on the operations, memory behavior, and runtime. Counting instructions alone cannot establish a speedup.

An FPGA becomes more attractive when it can process independent streams, overlap stages in a pipeline, run several independent engines, or combine frequently used operations into specialized hardware.

### Latency and predictability may be more valuable than throughput

The best initial applications are likely sensor response, protocol handling, instrumentation, and control tasks where direct access to pins and bounded execution time matter. Those are plausible targets for a programmable Python subset.

Predictable timing still requires control over memory access, allocation, interrupts, and execution bounds. A hardware interpreter with an unrestricted heap and shared external memory is not automatically a real-time system.

Power efficiency is another possible advantage, but it needs measurement on comparable workloads. FPGA power estimates and CPU measurements taken over different system boundaries do not establish an application-level energy benefit.

### Compatibility is a major part of the project

Executing CPython bytecode is not the same as providing the complete CPython runtime or supporting existing native extension modules. A replacement would need a deliberate strategy for libraries, operating-system services, and CPU-native code.

Bytecode also changes between Python releases. Python's [disassembler documentation](https://docs.python.org/3/library/dis.html) explicitly makes no cross-release guarantee. A practical design should pin a supported Python version or translate its bytecode into a stable internal instruction set.

## A prototype worth building

I would begin with an embedded Python bytecode processor and a specific timing-sensitive workload. Keep the first experiment small enough to compare fairly with software.

1. **Define the supported language.** Start with integers, booleans, local variables, arithmetic, comparisons, branches, loops, and bounded buffers. Reject unsupported features explicitly. For integers outside the hardware range, either reject them or provide a correct fallback; silent wraparound changes Python semantics.
2. **Build a software reference model.** Translate one pinned Python version into a small internal instruction set. Compare supported programs with CPython, including negative division, modulo, overflow boundaries, and error cases.
3. **Implement the engine in simulation.** Use an instruction decoder, operand stack, local-variable storage, arithmetic unit, and on-chip instruction/data memory. A simulator such as Verilator can validate behavior before board integration.
4. **Load programs locally and measure useful work.** Upload the program once, then execute it from FPGA memory. Avoid delivering each instruction over a serial connection during a timed run.
5. **Benchmark against credible alternatives.** Use current CPython, MicroPython on a relevant embedded platform, optimized C, and a CPU JIT where applicable. [Numba](https://numba.readthedocs.io/en/stable/user/5minguide.html) is a useful baseline for supported numerical loops because it compiles them to native machine code.

The benchmark set should include a GPIO response task, an integer loop with branches, a buffer-processing task, and a small state machine. Check equivalent results and report both core execution time and complete application latency, including transfers. Record timing variation, FPGA resources, and energy per completed task where measurable. Separate first-run preparation from repeated execution.

The first decision should be whether this engine offers a useful latency, programmability, or energy advantage for that workload. A convincing result there would justify expanding the runtime. A general claim that an FPGA makes Python faster would require much broader evidence.

For a project focused primarily on numerical throughput, I would first investigate Python-controlled accelerators or compilation of selected kernels. For a project focused on Python-controlled hardware with predictable response times, a small hardware interpreter is a credible direction, with pyCPU and RunPyXL as particularly relevant precedents.
