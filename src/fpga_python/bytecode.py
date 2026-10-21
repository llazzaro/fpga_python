"""Version 1 instruction image format shared by software and RTL."""

from dataclasses import dataclass
from enum import IntEnum
import struct

MAX_INSTRUCTIONS = 256
MAX_STACK = 32
MAX_VARIABLES = 16
INT_MIN = -(1 << 31)
INT_MAX = (1 << 31) - 1
MAGIC = b"FPVM"
VERSION = 1
HEADER = struct.Struct("<4sII")
WORD_PAIR = struct.Struct("<II")


class Op(IntEnum):
    HALT = 0
    PUSH = 1
    LOAD = 2
    STORE = 3
    ADD = 4
    LT = 5
    JUMP = 6
    JUMP_IF_FALSE = 7
    PRINT_INT = 8


class Status(IntEnum):
    HALTED = 0
    OVERFLOW = 1
    INVALID_OPCODE = 2
    INVALID_ADDRESS = 3
    STACK_UNDERFLOW = 4
    STACK_OVERFLOW = 5
    UNINITIALIZED = 6
    TIMEOUT = 7
    INVALID_IMAGE = 8


@dataclass(frozen=True)
class Instruction:
    opcode: int
    operand: int = 0


@dataclass(frozen=True)
class Program:
    instructions: tuple[Instruction, ...]

    def to_bytes(self) -> bytes:
        if not 1 <= len(self.instructions) <= MAX_INSTRUCTIONS:
            raise ValueError("image must contain 1 to 256 instructions")
        body = bytearray()
        for instruction in self.instructions:
            op, arg = instruction.opcode, instruction.operand
            if type(op) is not int and not isinstance(op, Op):
                raise ValueError("opcode must be an integer")
            if not 0 <= op <= 0xFFFFFFFF or type(arg) is not int:
                raise ValueError("instruction words must be integers in range")
            if op == Op.PUSH:
                if not INT_MIN <= arg <= INT_MAX:
                    raise ValueError("PUSH operand must fit signed 32 bits")
            elif not 0 <= arg <= 0xFFFFFFFF:
                raise ValueError("operand must fit unsigned 32 bits")
            body.extend(WORD_PAIR.pack(op, arg & 0xFFFFFFFF))
        return HEADER.pack(MAGIC, VERSION, len(self.instructions)) + body

    @classmethod
    def from_bytes(cls, data: bytes) -> "Program":
        if len(data) < HEADER.size:
            raise ValueError("truncated image header")
        magic, version, count = HEADER.unpack_from(data)
        if magic != MAGIC or version != VERSION:
            raise ValueError("unsupported image magic or version")
        if not 1 <= count <= MAX_INSTRUCTIONS:
            raise ValueError("image must contain 1 to 256 instructions")
        if len(data) != HEADER.size + count * WORD_PAIR.size:
            raise ValueError("image length does not match instruction count")
        instructions = []
        for offset in range(HEADER.size, len(data), WORD_PAIR.size):
            op, arg = WORD_PAIR.unpack_from(data, offset)
            if op == Op.PUSH and arg & 0x80000000:
                arg -= 1 << 32
            instructions.append(Instruction(op, arg))
        return cls(tuple(instructions))

    def disassemble(self) -> str:
        lines = []
        for pc, ins in enumerate(self.instructions):
            try:
                name = Op(ins.opcode).name
            except ValueError:
                name = f"UNKNOWN_{ins.opcode}"
            lines.append(f"{pc:03d}  {name:<14} {ins.operand}")
        return "\n".join(lines)
