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

from .bytecode import INT_MAX, INT_MIN
from .constants import (
    ConstantEnvelope, ConstantRecord, KIND_INT32, MAX_CONSTANTS,
)

PYTHON_VERSION = (3, 14, 4)
VERSION_WORD = 0x030E04
HEADER = struct.Struct("<4sII")
from ._cpython_instructions import (
    MAX_CODE_BYTES, RESUME, LOAD_FAST, LOAD_FAST_BORROW, LOAD_PAIR,
    LOAD_PAIR_OWNED, BINARY_OP, RETURN_VALUE, NOP, LOAD_GLOBAL, CALL,
    UNARY_NEGATIVE, LOAD_SMALL_INT, LOAD_CONST, COPY, SWAP, STORE_FAST,
    STORE_FAST_LOAD_FAST, STORE_FAST_STORE_FAST, validate_code,
)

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

    def validate(self, globals_map=None, function_count=0, stack_limit=4, constants=None):
        require_version()
        validate_code(self.code, globals_map, function_count, stack_limit, constants)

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
    # The compiler's own co_consts travel separately (function_constants);
    # validating against them here rejects unsupported constant kinds and
    # indexes before any image byte is produced.
    image.validate(constants=code.co_consts)
    return image


def function_constants(code):
    """Envelope holding exactly the int32 constants this function references.

    LOAD_CONST's operand indexes the pinned CPython 3.14.4 co_consts tuple, so
    each record keeps its co_consts position as the device extent. Only the
    referenced constants travel; unreferenced compiler artifacts (including the
    non-int32 intermediates CPython may keep) are skipped. Every referenced
    constant must be a signed 32-bit int: None/bool/float/string/aggregate
    constants are rejected, never silently enabled.
    """
    require_version()
    records = {}
    for instruction in dis.get_instructions(code):
        if instruction.opcode != LOAD_CONST:
            continue
        index = instruction.arg
        if index is None or not 0 <= index < MAX_CONSTANTS:
            raise ValueError("LOAD_CONST index exceeds the device constant table")
        if index >= len(code.co_consts):
            raise ValueError("LOAD_CONST index is out of range")
        value = code.co_consts[index]
        if type(value) is not int or not INT_MIN <= value <= INT_MAX:
            raise ValueError(
                f"LOAD_CONST at co_consts index {index} requires a signed-int32 "
                f"constant, not {type(value).__name__}")
        records[index] = value
    return ConstantEnvelope(tuple(
        ConstantRecord(index, KIND_INT32, value)
        for index, value in sorted(records.items())))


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
            # One device constant table is shared by every bundle member, so
            # per-function co_consts extents would collide; LOAD_CONST stays
            # single-image until per-function tables exist.
            function.validate(mapping, count, 8, False)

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
        count, entry, chunks = _bundle_directory(data)
        functions, mappings, offset = [], [], DIRECTORY_SIZE
        for index in range(count):
            function, mapping, offset = _bundle_function(data, index, offset, chunks*8)
            functions.append(function)
            mappings.append(mapping)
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
    names = _definition_names(tree, entry)
    module = compile(source, filename, 'exec', dont_inherit=True, optimize=0)
    codes = {v.co_name: v for v in module.co_consts if isinstance(v, types.CodeType)}
    functions, mappings = [], []
    for name in names:
        code = codes[name]
        _validate_signature(code)
        mappings.append(_global_mapping(code, names))
        functions.append(CPythonImage(code.co_code))
    bundle = CPythonBundle(tuple(functions), tuple(mappings), names.index(entry))
    bundle.validate()
    return bundle


def _bundle_directory(data):
    if len(data) < HEADER.size+DIRECTORY_SIZE:
        raise ValueError("truncated CF14 function directory")
    magic, version, chunks = HEADER.unpack_from(data)
    if magic != b'CF14' or version != VERSION_WORD or not 5 <= chunks <= 256 or len(data) != 12+chunks*8:
        raise ValueError("invalid CF14 envelope")
    count, entry, argc, stack_limit, reserved = struct.unpack_from('<BBBBI', data, 12)
    if not 1 <= count <= 4 or entry >= count or (argc, stack_limit, reserved) != (2, 8, 0):
        raise ValueError("unsupported CF14 directory configuration")
    return count, entry, chunks


def _bundle_function(data, index, offset, limit):
    start, size, *mapping = struct.unpack_from('<HH4B', data, 20+index*8)
    if start != offset or not 2 <= size <= 256 or size % 2 or start+size > limit:
        raise ValueError("invalid CF14 function extent")
    function = CPythonImage(bytes(data[12+start:12+start+size]))
    padded = (size+7)//8*8
    if any(data[12+start+size:12+start+padded]):
        raise ValueError("CF14 function alignment padding must be zero")
    return function, tuple(mapping), offset+padded


def _is_docstring(node):
    return (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str))


def _definition_name(node):
    if (not isinstance(node, ast.FunctionDef) or node.decorator_list or node.type_params or
            node.args.defaults or any(node.args.kw_defaults)):
        raise ValueError("function bundles allow only undecorated function definitions without defaults")
    return node.name


def _definition_names(tree, entry):
    # Static bindings only; instructions still come from compile().
    names = []
    for node in tree.body:
        if _is_docstring(node):
            continue
        name = _definition_name(node)
        if name in names:
            raise ValueError("duplicate function binding in bundle")
        names.append(name)
    if not 1 <= len(names) <= MAX_FUNCTIONS or entry not in names:
        raise ValueError("expected one to four functions including the requested entry")
    return names


def _global_mapping(code, names):
    if len(code.co_names) > 4 or any(global_name not in names for global_name in code.co_names):
        raise ValueError("bundle globals must name at most four included Python functions")
    mapping = tuple(names.index(global_name) for global_name in code.co_names)
    return mapping + (255,)*(4-len(mapping))
