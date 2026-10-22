"""Export unchanged CPython 3.14.4 bytecode for the small integer FPGA core.

The CP14 header is a transport envelope, not an instruction translation. Its
payload begins with the exact co_code bytes, including CPython's inline caches.
Compilation never executes the source module or the selected function.
"""

from dataclasses import dataclass
import dis
import struct
import sys
import types

from .bytecode import INT_MIN, INT_MAX

PYTHON_VERSION = (3, 14, 4)
VERSION_WORD = 0x030E04
HEADER = struct.Struct("<4sII")
MAX_CODE_BYTES = 256
RESUME, LOAD_FAST, LOAD_FAST_BORROW = 128, 84, 86
LOAD_PAIR, LOAD_PAIR_OWNED, BINARY_OP, RETURN_VALUE, NOP = 87, 89, 44, 35, 27


def require_version():
    if sys.implementation.name != "cpython" or sys.version_info[:3] != PYTHON_VERSION:
        raise ValueError("native FPGA bytecode requires CPython 3.14.4 exactly")


def integer_argument(value):
    if type(value) is not int or not INT_MIN <= value <= INT_MAX:
        raise ValueError("native FPGA arguments must be signed 32-bit integers")
    return value


@dataclass(frozen=True)
class CPythonImage:
    code: bytes

    def validate(self):
        require_version()
        if not 2 <= len(self.code) <= MAX_CODE_BYTES or len(self.code) % 2:
            raise ValueError("CPython code must contain 1 to 128 two-byte code units")
        pc, depth = 0, 0
        while pc < len(self.code):
            opcode, arg = self.code[pc:pc+2]
            advance = 2
            if opcode == RESUME:
                if pc != 0 or arg != 0:
                    raise ValueError("only initial RESUME 0 is supported")
            elif opcode in (LOAD_FAST, LOAD_FAST_BORROW):
                if arg > 1:
                    raise ValueError("only the two argument locals are supported")
                depth += 1
            elif opcode in (LOAD_PAIR, LOAD_PAIR_OWNED):
                if arg >> 4 > 1 or arg & 15 > 1:
                    raise ValueError("fused load refers to an unsupported local")
                depth += 2
            elif opcode == BINARY_OP:
                if arg != 0:
                    raise ValueError("only BINARY_OP 0 (+) is supported")
                if depth < 2:
                    raise ValueError("CPython operand stack underflow")
                if self.code[pc+2:pc+12] != bytes(10):
                    raise ValueError("BINARY_OP requires five unspecialized CACHE entries")
                depth -= 1
                advance = 12
            elif opcode == RETURN_VALUE:
                if arg != 0 or depth != 1 or pc + 2 != len(self.code):
                    raise ValueError("RETURN_VALUE requires one value and must end the function")
                return
            elif opcode == NOP and arg == 0:
                pass
            else:
                name = dis.opname[opcode]
                raise ValueError(f"unsupported CPython instruction {name} ({opcode}) at byte {pc}")
            if depth > 4:
                raise ValueError("CPython operand stack exceeds four small integers")
            pc += advance
        raise ValueError("CPython function has no supported RETURN_VALUE")

    def to_bytes(self):
        self.validate()
        return HEADER.pack(b"CP14", VERSION_WORD, len(self.code)) + self.code + bytes(-len(self.code) % 8)

    @classmethod
    def from_bytes(cls, data):
        require_version()
        if len(data) < HEADER.size:
            raise ValueError("truncated CP14 image")
        magic, version, size = HEADER.unpack_from(data)
        if magic != b"CP14" or version != VERSION_WORD:
            raise ValueError("expected CPython 3.14.4 CP14 image")
        if not 2 <= size <= MAX_CODE_BYTES or len(data) != HEADER.size + (size + 7) // 8 * 8:
            raise ValueError("invalid CP14 image length")
        if any(data[HEADER.size+size:]):
            raise ValueError("CP14 alignment padding must be zero")
        image = cls(bytes(data[HEADER.size:HEADER.size+size]))
        image.validate()
        return image

    def disassemble(self):
        self.validate()
        lines, pc = [], 0
        while pc < len(self.code):
            opcode, arg = self.code[pc:pc+2]
            lines.append(f"{pc:03d}  {dis.opname[opcode]:<38} {arg}")
            pc += 2
        return "\n".join(lines)


def compile_function(source, name="add", filename="<source>"):
    require_version()
    module = compile(source, filename, "exec", dont_inherit=True, optimize=0)
    candidates = [value for value in module.co_consts
                  if isinstance(value, types.CodeType) and value.co_name == name]
    if len(candidates) != 1:
        raise ValueError(f"expected one top-level function named {name!r}")
    code = candidates[0]
    if (code.co_argcount != 2 or code.co_kwonlyargcount or code.co_nlocals != 2 or
            code.co_freevars or code.co_cellvars or code.co_flags & (0x04 | 0x08 | 0x20 | 0x80 | 0x200)):
        raise ValueError("expected an ordinary function with exactly two argument locals")
    image = CPythonImage(code.co_code)
    image.validate()
    return image
