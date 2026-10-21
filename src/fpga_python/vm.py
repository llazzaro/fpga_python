"""Instruction-accurate software reference for the FPGA stack machine."""

from dataclasses import dataclass

from .bytecode import (
    INT_MAX, INT_MIN, MAX_INSTRUCTIONS, MAX_STACK, MAX_VARIABLES,
    Op, Program, Status,
)


@dataclass(frozen=True)
class Result:
    outputs: tuple[int, ...]
    status: Status
    instructions: int
    pc: int


def run(program: Program, instruction_budget: int = 100_000) -> Result:
    """Execute with fresh state; count attempted instructions, including faults.

    ``pc`` identifies the stopping instruction (or the invalid next fetch).
    A timeout occurs before fetching when the instruction budget is exhausted.
    """
    if type(instruction_budget) is not int or not 0 <= instruction_budget <= 0xFFFFFFFF:
        raise ValueError("instruction_budget must be an integer from 0 to 4294967295")
    code = program.instructions
    stack: list[int] = []
    slots: list[int | None] = [None] * MAX_VARIABLES
    outputs: list[int] = []
    count = 0
    pc = 0

    def result(status: Status) -> Result:
        return Result(tuple(outputs), status, count, pc)

    if not 1 <= len(code) <= MAX_INSTRUCTIONS:
        return result(Status.INVALID_IMAGE)

    while True:
        if count >= instruction_budget:
            return result(Status.TIMEOUT)
        if not 0 <= pc < len(code):
            return result(Status.INVALID_ADDRESS)
        instruction = code[pc]
        count += 1
        try:
            op = Op(instruction.opcode)
        except (ValueError, TypeError):
            return result(Status.INVALID_OPCODE)
        operand = instruction.operand
        if type(operand) is not int:
            return result(Status.INVALID_IMAGE)
        if op in (Op.HALT, Op.ADD, Op.LT, Op.PRINT_INT) and operand != 0:
            return result(Status.INVALID_OPCODE)
        if op in (Op.LOAD, Op.STORE) and not 0 <= operand < MAX_VARIABLES:
            return result(Status.INVALID_ADDRESS)
        if op in (Op.JUMP, Op.JUMP_IF_FALSE) and not 0 <= operand < len(code):
            return result(Status.INVALID_ADDRESS)
        if op == Op.PUSH and not INT_MIN <= operand <= INT_MAX:
            return result(Status.INVALID_IMAGE)

        needed = 2 if op in (Op.ADD, Op.LT) else 1 if op in (
            Op.STORE, Op.JUMP_IF_FALSE, Op.PRINT_INT
        ) else 0
        if len(stack) < needed:
            return result(Status.STACK_UNDERFLOW)
        if op in (Op.PUSH, Op.LOAD) and len(stack) == MAX_STACK:
            return result(Status.STACK_OVERFLOW)

        next_pc = pc + 1
        if op == Op.HALT:
            return result(Status.HALTED)
        if op == Op.PUSH:
            stack.append(operand)
        elif op == Op.LOAD:
            value = slots[operand]
            if value is None:
                return result(Status.UNINITIALIZED)
            stack.append(value)
        elif op == Op.STORE:
            slots[operand] = stack.pop()
        elif op in (Op.ADD, Op.LT):
            right = stack.pop()
            left = stack.pop()
            value = left + right if op == Op.ADD else int(left < right)
            if not INT_MIN <= value <= INT_MAX:
                return result(Status.OVERFLOW)
            stack.append(value)
        elif op == Op.JUMP:
            next_pc = operand
        elif op == Op.JUMP_IF_FALSE:
            if stack.pop() == 0:
                next_pc = operand
        elif op == Op.PRINT_INT:
            outputs.append(stack.pop())
        pc = next_pc
