# Legacy Python subset and custom bytecode version 1

New direct CPython execution uses unchanged native bytecode described in
[cpython.md](cpython.md). This file records the original FPVM format.

This contract defines the compiler, software VM, and hardware VM behavior. It implements the restricted source language in MVP_PLAN.md, not CPython bytecode.

## Source language

Use Python 3.14 `ast.parse` on module level code. Allow single-name assignments, integer literals in signed 32 bit range, negative integer literals, name reads, addition, and a single less-than comparison. Allow `while` with a single less-than condition and no `else`, and expression statements consisting solely of `print(expression)` with one positional integer expression. Comparisons produce integer 0 or 1. Reject every other construct, including booleans, chained comparisons, imports, functions, strings, keyword arguments, and assignment to the reserved name `print`.

Names must be definitely initialized before each read. Evaluate an assignment RHS before marking its target initialized. Loop body analysis starts with names known at loop entry and may use earlier assignments within the body; names first assigned within the loop are not definitely initialized after the loop. Allocate at most 16 slots in first-assignment traversal order. Reject invalid source with filename, line, and column. The compiler bounds operand depth to 32 and program length to 256 instructions, including appended HALT. Literals outside signed 32 bit range are compile errors; addition overflow is a runtime fault. No silent integer wraparound.

## Binary program image

All fields use little endian byte order. The 12 byte header is `struct.pack('<4sII', b'FPVM', 1, count)`. Count is 1 through 256. Each instruction is two unsigned 32 bit words: opcode, operand. Exact image size is `12 + 8 * count`; reject extra or missing bytes, unknown version, and invalid magic/count. PUSH interprets the operand bits as a signed two's-complement integer. Other operands are unsigned. The image decoder checks structure; the execution engine checks instruction semantics, so malformed opcodes can be used as fault fixtures.

| Opcode | Name | Stack effect and operand |
| --- | --- | --- |
| 0 | HALT | No stack change; operand must be zero |
| 1 | PUSH | Push signed operand |
| 2 | LOAD | Push initialized variable at operand slot |
| 3 | STORE | Pop value into operand slot and mark initialized |
| 4 | ADD | Pop right then left; checked signed addition; push result; operand zero |
| 5 | LT | Pop right then left; push signed left < right as 0 or 1; operand zero |
| 6 | JUMP | Jump to operand instruction index |
| 7 | JUMP_IF_FALSE | Pop condition; jump when zero, otherwise advance |
| 8 | PRINT_INT | Pop value and emit integer event; operand zero |

Branch operands must reference an existing instruction even when a conditional branch is not taken. Slots must be 0 through 15. Falling off the image is an invalid address, not an implicit HALT. Source compilation always appends HALT.

## Status and fault precedence

| Value | Status | Meaning |
| --- | --- | --- |
| 0 | HALTED | Explicit successful HALT |
| 1 | OVERFLOW | ADD result outside signed 32 bit range |
| 2 | INVALID_OPCODE | Unknown opcode or nonzero reserved operand |
| 3 | INVALID_ADDRESS | Invalid fetch, branch target, or variable slot |
| 4 | STACK_UNDERFLOW | Insufficient operands |
| 5 | STACK_OVERFLOW | Push would exceed 32 entries |
| 6 | UNINITIALIZED | LOAD from a slot not yet assigned |
| 7 | TIMEOUT | Instruction budget exhausted before next instruction |
| 8 | INVALID_IMAGE | Structurally invalid image or invalid run configuration supplied to hardware |

Software rejects an invalid instruction budget with ValueError. Budget is an unsigned 32 bit integer, including zero. Before starting, check image size/structure; before each instruction, check budget then fetch address. Count an attempted instruction after a valid fetch, including HALT and instructions that fault. A budget/fetch failure does not increment the count. Within an instruction validate opcode/reserved operand, address/slot, required stack inputs, stack capacity, initialized state, and arithmetic in that order as applicable. On a fault, stop and preserve outputs already emitted. Program counter identifies the HALT/fault instruction or the next attempted address for a budget/fetch failure. Do not depend on stack contents after a fault.

Every run clears stack, initialized-slot flags, output events, counters, and program counter; it retains the loaded program. Starting after reset requires loading or marking a valid image according to the transport contract. Core reset does not need to clear the instruction memory array.

## Output and timing

RTL output uses valid/ready. Once PRINT_INT offers a value, hold valid and data stable until one clock edge sees valid and ready. Retire the instruction once, on acceptance; do not fetch another instruction during the stall. Instruction count is incremented once when the instruction is attempted, not every stalled cycle. HALT and faults hold completion status until reset or next start. The elapsed cycle counter includes execution and output stalls; document its exact start/stop edges with the implemented RTL. Software instruction count is comparable to RTL instruction count; software runtime is not a hardware cycle estimate. The serial host imposes a wall-clock timeout because an instruction budget alone cannot terminate output backpressure.

## Example disassembly

Slots: total=0, i=1. The source in examples/sum_to_ten.py compiles without precomputing its answer:

```text
000 PUSH 0
001 STORE 0
002 PUSH 1
003 STORE 1
004 LOAD 1
005 PUSH 11
006 LT 0
007 JUMP_IF_FALSE 17
008 LOAD 0
009 LOAD 1
010 ADD 0
011 STORE 0
012 LOAD 1
013 PUSH 1
014 ADD 0
015 STORE 1
016 JUMP 4
017 LOAD 0
018 PRINT_INT 0
019 HALT 0
```

The output is 55. Replacing PUSH 11 at index 5 with PUSH 6 produces 15. The same VM executes both images without changing its hardware.
