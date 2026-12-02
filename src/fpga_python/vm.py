"""Instruction-accurate software reference for the FPGA stack machine."""

from dataclasses import dataclass, field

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


@dataclass
class _Machine:
    code: tuple
    stack: list[int] = field(default_factory=list)
    slots: list[int | None] = field(default_factory=lambda: [None] * MAX_VARIABLES)
    outputs: list[int] = field(default_factory=list)
    count: int = 0
    pc: int = 0


class _Stop(Exception):
    def __init__(self, status):
        self.status = status


def _operand_status(op, operand, code_size):
    if op in (Op.HALT, Op.ADD, Op.LT, Op.PRINT_INT) and operand != 0:
        return Status.INVALID_OPCODE
    if op in (Op.LOAD, Op.STORE) and not 0 <= operand < MAX_VARIABLES:
        return Status.INVALID_ADDRESS
    if op in (Op.JUMP, Op.JUMP_IF_FALSE) and not 0 <= operand < code_size:
        return Status.INVALID_ADDRESS
    if op == Op.PUSH and not INT_MIN <= operand <= INT_MAX:
        return Status.INVALID_IMAGE
    return None


def _decode(instruction, code_size):
    try:
        op = Op(instruction.opcode)
    except (ValueError, TypeError):
        raise _Stop(Status.INVALID_OPCODE) from None
    if type(instruction.operand) is not int:
        raise _Stop(Status.INVALID_IMAGE)
    status = _operand_status(op, instruction.operand, code_size)
    if status is not None:
        raise _Stop(status)
    return op, instruction.operand


def _check_stack(op, stack):
    needed = {Op.ADD: 2, Op.LT: 2, Op.STORE: 1, Op.JUMP_IF_FALSE: 1, Op.PRINT_INT: 1}.get(op, 0)
    if len(stack) < needed:
        raise _Stop(Status.STACK_UNDERFLOW)
    if op in (Op.PUSH, Op.LOAD) and len(stack) == MAX_STACK:
        raise _Stop(Status.STACK_OVERFLOW)


def _halt(machine, operand):
    raise _Stop(Status.HALTED)


def _push(machine, operand):
    machine.stack.append(operand)
    return machine.pc + 1


def _load(machine, operand):
    value = machine.slots[operand]
    if value is None:
        raise _Stop(Status.UNINITIALIZED)
    return _push(machine, value)


def _store(machine, operand):
    machine.slots[operand] = machine.stack.pop()
    return machine.pc + 1


def _add(machine, operand):
    right, left = machine.stack.pop(), machine.stack.pop()
    value = left + right
    if not INT_MIN <= value <= INT_MAX:
        raise _Stop(Status.OVERFLOW)
    return _push(machine, value)


def _less_than(machine, operand):
    right, left = machine.stack.pop(), machine.stack.pop()
    return _push(machine, int(left < right))


def _jump(machine, operand):
    return operand


def _jump_if_false(machine, operand):
    return operand if machine.stack.pop() == 0 else machine.pc + 1


def _print(machine, operand):
    machine.outputs.append(machine.stack.pop())
    return machine.pc + 1


_EXECUTE = {
    Op.HALT: _halt, Op.PUSH: _push, Op.LOAD: _load, Op.STORE: _store,
    Op.ADD: _add, Op.LT: _less_than, Op.JUMP: _jump,
    Op.JUMP_IF_FALSE: _jump_if_false, Op.PRINT_INT: _print,
}


def _step(machine):
    instruction = machine.code[machine.pc]
    machine.count += 1
    op, operand = _decode(instruction, len(machine.code))
    _check_stack(op, machine.stack)
    machine.pc = _EXECUTE[op](machine, operand)


def _execute(machine, instruction_budget):
    if not 1 <= len(machine.code) <= MAX_INSTRUCTIONS:
        raise _Stop(Status.INVALID_IMAGE)
    while True:
        if machine.count >= instruction_budget:
            raise _Stop(Status.TIMEOUT)
        if not 0 <= machine.pc < len(machine.code):
            raise _Stop(Status.INVALID_ADDRESS)
        _step(machine)


def run(program: Program, instruction_budget: int = 100_000) -> Result:
    """Execute with fresh state, counting attempted instructions including faults.

    ``pc`` identifies the stopping instruction (or the invalid next fetch).
    A timeout occurs before fetching when the instruction budget is exhausted.
    """
    if type(instruction_budget) is not int or not 0 <= instruction_budget <= 0xFFFFFFFF:
        raise ValueError("instruction_budget must be an integer from 0 to 4294967295")
    machine = _Machine(program.instructions)
    try:
        _execute(machine, instruction_budget)
    except _Stop as stop:
        return Result(tuple(machine.outputs), stop.status, machine.count, machine.pc)
