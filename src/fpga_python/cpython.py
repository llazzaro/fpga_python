"""Export unchanged CPython 3.14.4 bytecode for the small integer FPGA core.

The CP14 header is a transport envelope, not an instruction translation. Its
payload begins with the exact co_code bytes, including CPython's inline caches.
Compilation never executes the source module or the selected function.
"""

from dataclasses import dataclass
import ast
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
LOAD_GLOBAL, CALL = 92, 52
UNARY_NEGATIVE = 41
LOAD_SMALL_INT = 94
COPY, SWAP = 59, 117
STORE_FAST, STORE_FAST_LOAD_FAST, STORE_FAST_STORE_FAST = 112, 113, 114
MAX_FUNCTIONS = 4
DIRECTORY_SIZE = 40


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

    def validate(self, globals_map=None, function_count=0, stack_limit=4):
        require_version()
        if not 2 <= len(self.code) <= MAX_CODE_BYTES or len(self.code) % 2:
            raise ValueError("CPython code must contain 1 to 128 two-byte code units")
        pc, stack = 0, []
        while pc < len(self.code):
            opcode, arg = self.code[pc:pc+2]
            advance = 2
            if opcode == RESUME:
                if pc != 0 or arg != 0:
                    raise ValueError("only initial RESUME 0 is supported")
            elif opcode == LOAD_SMALL_INT:
                # The pinned compiler emits 0..255; all byte operands are valid.
                stack.append('int')
            elif opcode in (LOAD_FAST, LOAD_FAST_BORROW):
                if arg > 1:
                    raise ValueError("only the two argument locals are supported")
                stack.append('int')
            elif opcode in (LOAD_PAIR, LOAD_PAIR_OWNED):
                if arg >> 4 > 1 or arg & 15 > 1:
                    raise ValueError("fused load refers to an unsupported local")
                stack.extend(('int', 'int'))
            elif opcode in (STORE_FAST, STORE_FAST_LOAD_FAST, STORE_FAST_STORE_FAST):
                if opcode == STORE_FAST:
                    valid_slots = arg <= 1
                else:
                    valid_slots = arg >> 4 <= 1 and arg & 15 <= 1
                if not valid_slots:
                    raise ValueError("store refers to an unsupported local")
                count = 2 if opcode == STORE_FAST_STORE_FAST else 1
                if len(stack) < count:
                    raise ValueError("CPython operand stack underflow")
                if any(tag != 'int' for tag in stack[-count:]):
                    raise ValueError("local stores require integer operands")
                if opcode != STORE_FAST_LOAD_FAST:
                    del stack[-count:]
            elif opcode in (COPY, SWAP):
                if arg < (1 if opcode == COPY else 2):
                    raise ValueError("invalid CPython stack depth operand")
                if arg > len(stack):
                    raise ValueError("CPython operand stack underflow")
                if opcode == COPY:
                    if len(stack) == stack_limit:
                        raise ValueError(f"CPython operand stack exceeds {stack_limit} entries")
                    stack.append(stack[-arg])
                else:
                    stack[-1], stack[-arg] = stack[-arg], stack[-1]
            elif opcode == UNARY_NEGATIVE:
                if arg != 0:
                    raise ValueError("UNARY_NEGATIVE requires a zero operand")
                if not stack:
                    raise ValueError("CPython operand stack underflow")
                if stack[-1] != 'int':
                    raise ValueError("negation requires an integer operand")
            elif opcode == BINARY_OP:
                if arg not in (0, 5, 10):
                    raise ValueError("only BINARY_OP 0 (+), 5 (*) and 10 (-) are supported")
                if len(stack) < 2:
                    raise ValueError("CPython operand stack underflow")
                if stack[-2:] != ['int', 'int']:
                    raise ValueError("binary arithmetic requires integer operands")
                if self.code[pc+2:pc+12] != bytes(10):
                    raise ValueError("BINARY_OP requires five unspecialized CACHE entries")
                stack[-2:] = ['int']
                advance = 12
            elif opcode == LOAD_GLOBAL:
                index = arg >> 1
                if (globals_map is None or not arg & 1 or index >= len(globals_map) or
                        not 0 <= globals_map[index] < function_count):
                    raise ValueError("LOAD_GLOBAL requires a statically resolved Python function and NULL")
                if self.code[pc+2:pc+10] != bytes(8):
                    raise ValueError("LOAD_GLOBAL requires four unspecialized CACHE entries")
                stack.extend(('function', 'null'))
                advance = 10
            elif opcode == CALL:
                if arg != 2:
                    raise ValueError("only CALL 2 with two positional integers is supported")
                if len(stack) < 4 or stack[-4:] != ['function', 'null', 'int', 'int']:
                    raise ValueError("CALL requires function, NULL, and two integer arguments")
                if self.code[pc+2:pc+8] != bytes(6):
                    raise ValueError("CALL requires three unspecialized CACHE entries")
                stack[-4:] = ['int']
                advance = 8
            elif opcode == RETURN_VALUE:
                if arg != 0 or stack != ['int'] or pc + 2 != len(self.code):
                    raise ValueError("RETURN_VALUE requires one value and must end the function")
                return
            elif opcode == NOP and arg == 0:
                pass
            else:
                name = dis.opname[opcode]
                raise ValueError(f"unsupported CPython instruction {name} ({opcode}) at byte {pc}")
            if len(stack) > stack_limit:
                raise ValueError(f"CPython operand stack exceeds {stack_limit} entries")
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

    def disassemble(self, globals_map=None, function_count=0, stack_limit=4):
        self.validate(globals_map, function_count, stack_limit)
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
    if any(i.opcode == CALL for i in dis.get_instructions(code)):
        return compile_module(source, name, filename)
    _validate_signature(code)
    image = CPythonImage(code.co_code)
    image.validate()
    return image


def _validate_signature(code):
    if (code.co_argcount != 2 or code.co_kwonlyargcount or code.co_nlocals != 2 or
            code.co_freevars or code.co_cellvars or code.co_flags & (0x04 | 0x08 | 0x20 | 0x80 | 0x200)):
        raise ValueError("expected an ordinary function with exactly two argument locals")


@dataclass(frozen=True)
class CPythonBundle:
    """Bounded function directory plus unchanged code and resolved co_names."""

    functions: tuple[CPythonImage, ...]
    globals_maps: tuple[tuple[int, ...], ...]
    entry: int

    @property
    def code(self):
        return self.functions[self.entry].code

    def validate(self):
        require_version()
        count = len(self.functions)
        if not 1 <= count <= MAX_FUNCTIONS or not 0 <= self.entry < count:
            raise ValueError("bundle requires one to four functions and a valid entry")
        if len(self.globals_maps) != count:
            raise ValueError("bundle global maps do not match its function directory")
        for function, mapping in zip(self.functions, self.globals_maps):
            if len(mapping) != 4 or any(v != 255 and not 0 <= v < count for v in mapping):
                raise ValueError("invalid global function map")
            function.validate(mapping, count, 8)

    def to_bytes(self):
        self.validate()
        body = bytearray(DIRECTORY_SIZE)
        struct.pack_into('<BBBBI', body, 0, len(self.functions), self.entry, 2, 8, 0)
        for index, (function, mapping) in enumerate(zip(self.functions, self.globals_maps)):
            struct.pack_into('<HH4B', body, 8+index*8, len(body), len(function.code), *mapping)
            body.extend(function.code)
            body.extend(bytes(-len(function.code) % 8))
        return HEADER.pack(b'CF14', VERSION_WORD, len(body)//8) + body

    @classmethod
    def from_bytes(cls, data):
        require_version()
        if len(data) < HEADER.size+DIRECTORY_SIZE:
            raise ValueError("truncated CF14 function directory")
        magic, version, chunks = HEADER.unpack_from(data)
        if magic != b'CF14' or version != VERSION_WORD or not 5 <= chunks <= 256 or len(data) != 12+chunks*8:
            raise ValueError("invalid CF14 envelope")
        count, entry, argc, stack_limit, reserved = struct.unpack_from('<BBBBI', data, 12)
        if not 1 <= count <= 4 or entry >= count or (argc, stack_limit, reserved) != (2, 8, 0):
            raise ValueError("unsupported CF14 directory configuration")
        functions, mappings, offset = [], [], DIRECTORY_SIZE
        for index in range(count):
            start, size, *mapping = struct.unpack_from('<HH4B', data, 20+index*8)
            if start != offset or not 2 <= size <= 256 or size % 2 or start+size > chunks*8:
                raise ValueError("invalid CF14 function extent")
            functions.append(CPythonImage(bytes(data[12+start:12+start+size])))
            mappings.append(tuple(mapping))
            padded = (size+7)//8*8
            if any(data[12+start+size:12+start+padded]):
                raise ValueError("CF14 function alignment padding must be zero")
            offset += padded
        if offset != chunks*8 or any(data[20+count*8:12+DIRECTORY_SIZE]):
            raise ValueError("CF14 directory has trailing or unused data")
        bundle = cls(tuple(functions), tuple(mappings), entry)
        bundle.validate()
        return bundle

    def disassemble(self):
        self.validate()
        sections = []
        for index, (function, mapping) in enumerate(zip(self.functions, self.globals_maps)):
            sections.append(f"Function {index}{' (entry)' if index == self.entry else ''}; globals={mapping}\n" +
                            function.disassemble(mapping, len(self.functions), 8))
        return '\n\n'.join(sections)


def load_image(data):
    return CPythonBundle.from_bytes(data) if data[:4] == b'CF14' else CPythonImage.from_bytes(data)


def compile_module(source, entry='entry', filename='<source>'):
    require_version()
    tree = ast.parse(source, filename)
    # Static global binding validation only; instructions come from compile().
    names = []
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        if (not isinstance(node, ast.FunctionDef) or node.decorator_list or node.type_params or
                node.args.defaults or any(node.args.kw_defaults)):
            raise ValueError("function bundles allow only undecorated function definitions without defaults")
        if node.name in names:
            raise ValueError("duplicate function binding in bundle")
        names.append(node.name)
    if not 1 <= len(names) <= MAX_FUNCTIONS or entry not in names:
        raise ValueError("expected one to four functions including the requested entry")
    module = compile(source, filename, 'exec', dont_inherit=True, optimize=0)
    codes = {v.co_name: v for v in module.co_consts if isinstance(v, types.CodeType)}
    functions, mappings = [], []
    for name in names:
        code = codes[name]
        _validate_signature(code)
        if len(code.co_names) > 4 or any(global_name not in names for global_name in code.co_names):
            raise ValueError("bundle globals must name at most four included Python functions")
        mapping = tuple(names.index(global_name) for global_name in code.co_names)
        mappings.append(mapping + (255,)*(4-len(mapping)))
        functions.append(CPythonImage(code.co_code))
    bundle = CPythonBundle(tuple(functions), tuple(mappings), names.index(entry))
    bundle.validate()
    return bundle
