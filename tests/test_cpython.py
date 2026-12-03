"""Direct CPython export, native decoder, framed calls, and board regressions."""

import contextlib
import dis
import io
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile
import types
import unittest
from unittest.mock import patch

from fpga_python.cli import main
from fpga_python.constants import (
    ConstantEnvelope, ConstantRecord, INT_MAX, INT_MIN, KIND_INT32,
)
from fpga_python.object_types import (
    BOOL, INTEGER, MAX_TYPE_ID, NONE, type_payload_domain,
)
from fpga_python.cpython import (CPythonImage, CPythonBundle, compile_function,
                                 compile_module, function_constants, load_image,
                                  integer_argument, VERSION_WORD)
from fpga_python._cpython_instructions import (
    BINARY_OP, COPY, SWAP, TAG_BOOL, TAG_INT, TAG_NONE, _binary, _stack, _Validation,
)
from fpga_python.transport import (
    Decoder, Frame, encode_frame, ProtocolError, RESET, UPLOAD, UPLOAD_CONSTANTS,
    HEAP_ALLOC, HEAP_READ, HEAP_WRITE, HEAP_RELEASE, HEAP_TYPE,
    HEAP_BOX, HEAP_UNBOX, HEAP_RETAIN, RUN, GET_STATUS, REPLY, OUTPUT, DONE,
)
from sim.run_system import run_actions

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "examples/add.py").read_text()
CALL_SOURCE = (ROOT / 'examples/function_call.py').read_text()


STORE_SOURCES = (
    'def add(a,b): a=a+b; return a',
    'def add(a,b): b=a-b; return b',
    'def add(a,b): a,b=b,a; return a-b',
    'def add(a,b): a=a+b; b=a-b; return a+b',
    'def leaf(a,b): a=a+b; return a\ndef add(a,b): a=a-b; return leaf(b,a)+a+b',
)


def store_cases():
    # Inputs are a=8, b=3. Return a-b to make order and aliases observable.
    tail = bytes([89, 1, 44, 10]) + bytes(10) + bytes([35, 0])
    cases = [(bytes([86, 1, 112, 0]), 0), (bytes([86, 0, 112, 1]), 0)]
    for first in (0, 1):
        for second in (0, 1):
            arg = first*16 + second
            # store b in first; load second (possibly updated), then store a.
            loaded = 3 if second == first or second == 1 else 8
            final_b = 3
            cases.append((bytes([86, 1, 113, arg, 112, 0]), loaded-final_b))
            # Stack [a,b]: first gets b, second then gets a (last store wins).
            expected = {(0,0): 5, (0,1): -5, (1,0): 5, (1,1): 0}[first,second]
            cases.append((bytes([89, 1, 114, arg]), expected))
    return [(bytes([128, 0])+body+tail, expected) for body, expected in cases]


def stack_cases():
    sub = bytes([44,10])+bytes(10)
    cases = [(bytes([86,0,59,1])+sub, 0),
             (bytes([89,1,86,0,59,3])+sub*3, 5),
             (bytes([89,1,117,2])+sub, -5),
             (bytes([89,1,89,1,117,4])+sub*3, 0)]
    return [(bytes([128,0])+body+bytes([35,0]),value) for body,value in cases]


def tagged_stack_bundle(copy):
    leaf = compile_function('def add(a,b): return a-b')
    global_load = bytes([92,1])+bytes(8)
    call = bytes([52,2])+bytes(6)
    if copy:
        # Duplicate FUNCTION and NULL, consume both call setups in succession.
        body = global_load+bytes([59,2,59,2,89,1])+call+bytes([86,1])+call
    else:
        # Move NULL and FUNCTION to/from TOS; restore a valid CALL layout.
        body = global_load+bytes([117,2,117,2,89,1,117,4,117,4,117,3,117,3])+call
    entry = CPythonImage(bytes([128,0])+body+bytes([35,0]))
    return CPythonBundle((leaf,entry),((255,)*4,(0,255,255,255)),1)


class NativeStackExportTests(unittest.TestCase):
    def test_stack_operations_preserve_chained_assignment_and_tags(self):
        source = 'def add(a,b): a=b=a+b; return a-b'
        namespace = {}; exec(source, namespace)
        image = compile_function(source)
        self.assertEqual(image.code,namespace['add'].__code__.co_code)
        self.assertIn(bytes([59,1]),image.code)
        self.assertEqual(load_image(image.to_bytes()),image)
        for code,_ in stack_cases(): CPythonImage(code).validate()
        for copy in (False,True):
            bundle=tagged_stack_bundle(copy)
            self.assertEqual(load_image(bundle.to_bytes()),bundle)

    def test_stack_operations_validate_depth_capacity_and_preserve_noninteger_tags(self):
        for opcode,depth,message in ((59,0,'depth'),(117,0,'depth'),(117,1,'depth'),
                                     (59,2,'underflow'),(117,2,'underflow'),
                                     (59,255,'underflow'),(117,255,'underflow')):
            with self.subTest(opcode=opcode,depth=depth),self.assertRaisesRegex(ValueError,message):
                CPythonImage(bytes([128,0,86,0,opcode,depth,35,0])).validate()
        for opcode in (59,117):
            with self.assertRaisesRegex(ValueError,'underflow'):
                CPythonImage(bytes([128,0,opcode,2,35,0])).validate()
        with self.assertRaisesRegex(ValueError,'exceeds 4'):
            CPythonImage(bytes([128,0,89,1,89,1,59,4,35,0])).validate()
        # Moving NULL or FUNCTION to a store must still reject non-integers.
        for moves in (bytes([59,1]), bytes([59,2]), bytes([117,2])):
            code=bytes([128,0,92,1])+bytes(8)+moves+bytes([112,0,35,0])
            with self.assertRaisesRegex(ValueError,'integer'):
                CPythonImage(code).validate((0,255,255,255),1,8)

    def test_bool_none_tags_preserved_by_stack_ops_and_rejected_by_arithmetic(self):
        # BOOL and NONE are valid value tags that COPY/SWAP preserve but integer
        # arithmetic rejects, mirroring the RTL tag domain. No supported opcode
        # pushes them yet, so the validator state is built directly here.
        def state_with(tags):
            state = _Validation(b'', None, 0, 4)
            state.stack = list(tags)
            return state

        # COPY preserves a BOOL tag and a NONE tag.
        state = state_with([TAG_INT, TAG_BOOL])
        _stack(state, COPY, 1)
        self.assertEqual(state.stack, [TAG_INT, TAG_BOOL, TAG_BOOL])
        state = state_with([TAG_INT, TAG_NONE])
        _stack(state, COPY, 1)
        self.assertEqual(state.stack, [TAG_INT, TAG_NONE, TAG_NONE])
        # SWAP exchanges tags positionally.
        state = state_with([TAG_BOOL, TAG_INT])
        _stack(state, SWAP, 2)
        self.assertEqual(state.stack, [TAG_INT, TAG_BOOL])
        # Integer arithmetic rejects BOOL and None operands.
        for bad in ((TAG_BOOL, TAG_INT), (TAG_INT, TAG_NONE), (TAG_NONE, TAG_BOOL)):
            state = state_with(list(bad))
            with self.subTest(operands=bad), self.assertRaisesRegex(ValueError, 'integer operands'):
                _binary(state, BINARY_OP, 0)

    def test_local_stores_preserve_compiler_bytes_and_native_aliases(self):
        seen = set()
        for source in STORE_SOURCES:
            namespace = {}; exec(source, namespace)
            image = compile_function(source)
            self.assertEqual(image.code, namespace['add'].__code__.co_code)
            self.assertEqual(load_image(image.to_bytes()), image)
            for function in (image.functions if isinstance(image, CPythonBundle) else (image,)):
                seen.update(function.code[::2])
        self.assertTrue({112, 113, 114} <= seen)
        for code, _ in store_cases():
            self.assertEqual(load_image(CPythonImage(code).to_bytes()).code, code)

    def test_local_stores_validate_slots_stack_and_tags(self):
        for opcode in (112, 113, 114):
            for arg in range(256):
                valid = arg <= 1 if opcode == 112 else arg >> 4 <= 1 and arg & 15 <= 1
                if not valid:
                    with self.subTest(opcode=opcode, arg=arg), self.assertRaisesRegex(ValueError, 'local'):
                        CPythonImage(bytes([128,0,89,1,opcode,arg,35,0])).validate()
            for depth in range(2 if opcode == 114 else 1):
                code = bytes([128,0])+bytes([86,0])*depth+bytes([opcode,0,35,0])
                with self.assertRaisesRegex(ValueError, 'underflow'):
                    CPythonImage(code).validate()
            code = bytes([128,0,92,1])+bytes(8)+bytes([opcode,0,35,0])
            with self.assertRaisesRegex(ValueError, 'integer'):
                CPythonImage(code).validate((0,255,255,255), 1, 8)



class NativeLoadConstExportTests(unittest.TestCase):
    """LOAD_CONST (82) host codec: exact compiler bytes plus a typed envelope."""

    @staticmethod
    def _pinned(source, name='add'):
        namespace = {}; exec(source, namespace)
        return namespace[name].__code__

    def test_load_const_preserves_compiler_operand_and_code_bytes(self):
        # The concrete example: freshly compiled return -1 / return 256 keeps
        # the exact pinned 3.14.4 co_code, including the plain co_consts
        # operand, and owns zero inline cache units.
        for source in ('def add(a,b): return -1', 'def add(a,b): return 256',
                       'def add(a,b): return 300', 'def add(a,b): return a+300',
                       'def add(a,b): return -2147483648',
                       'def add(a,b): return 2147483647'):
            with self.subTest(source=source):
                code = self._pinned(source)
                image = compile_function(source)
                self.assertEqual(image.code, code.co_code)
                self.assertIn(bytes([82]), image.code)
                self.assertEqual(load_image(image.to_bytes()), image)
                loads = [i for i in dis.get_instructions(code)
                         if i.opname == 'LOAD_CONST']
                self.assertTrue(loads)
                for instruction in loads:
                    unit = image.code[instruction.offset:instruction.offset+2]
                    self.assertEqual(unit, bytes([82, instruction.arg]))
                    self.assertEqual(code.co_consts[instruction.arg],
                                     instruction.argval)
                lines = image.disassemble()
                self.assertIn('LOAD_CONST', lines)

    def test_function_constants_keeps_co_consts_extents(self):
        cases = {
            'def add(a,b): return -1': [(1, -1)],           # artifact 1 at extent 0 skipped
            'def add(a,b): return 256': [(0, 256)],
            'def add(a,b): return 300': [(0, 300)],
            'def add(a,b): return a+300': [(0, 300)],
            'def add(a,b): return -2147483648': [(1, -2147483648)],
            'def add(a,b): return 2147483647': [(0, 2147483647)],
            'def add(a,b): return a-b': [],
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                code = self._pinned(source)
                compile_function(source)  # The image itself must validate.
                envelope = function_constants(code)
                self.assertEqual([(r.index, r.value) for r in envelope.records],
                                 expected)
                # The serialized envelope round-trips through the #156 codec.
                self.assertEqual(
                    ConstantEnvelope.from_bytes(envelope.to_bytes()), envelope)

    def test_load_const_rejects_unsupported_constant_domain(self):
        for source in ('def add(a,b): return None', 'def add(a,b): return "x"',
                       'def add(a,b): return True', 'def add(a,b): return 0.5',
                       'def add(a,b): return 2**40', 'def add(a,b): return (1,2)'):
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, 'signed-int32 constant'):
                    compile_function(source)
                with self.assertRaisesRegex(ValueError, 'signed-int32 constant'):
                    function_constants(self._pinned(source))
        # CF14 bundles share one device constant table across functions, so
        # per-function extents would collide: bundles stay rejected.
        with self.assertRaisesRegex(ValueError, 'single-function images only'):
            compile_module('def leaf(a,b): return -1\ndef entry(a,b): return leaf(a,b)+1')
        with self.assertRaisesRegex(ValueError, 'single-function images only'):
            CPythonBundle((CPythonImage(bytes([128, 0, 82, 0, 35, 0])),),
                         ((255,)*4,), 0).validate()
        # A raw LOAD_CONST image without constants still validates structurally
        # (the device faults the extent at execution); the bundle context
        # rejects it, and it is never silently enabled on the host.
        CPythonImage(bytes([128, 0, 82, 0, 35, 0])).validate()
        with self.assertRaisesRegex(ValueError, 'single-function images only'):
            CPythonImage(bytes([128, 0, 82, 0, 35, 0])).validate(constants=False)

    def test_host_session_sends_image_constants_and_arguments(self):
        from fpga_python.transport import CPythonSession
        from tests.test_transport import FakePort
        port = FakePort()
        session = CPythonSession(port)
        code = self._pinned('def add(a,b): return -1')
        image = compile_function('def add(a,b): return -1')
        envelope = function_constants(code)
        session.upload(image.to_bytes())
        session.upload_constants(envelope)
        session.call(20, 22)
        self.assertEqual([c.kind for c in port.commands],
                         [UPLOAD, UPLOAD_CONSTANTS, RUN])
        self.assertEqual(port.commands[0].payload, image.to_bytes())
        self.assertEqual(port.commands[1].payload, envelope.to_bytes())
        self.assertEqual(port.commands[2].payload, struct.pack('<Iii', 100000, 20, 22))



class NativeArithmeticExportTests(unittest.TestCase):
    def test_small_constants_preserve_compiler_bytes_and_domain(self):
        for value in (0, 1, 254, 255):
            source = f'def add(a,b): return {value}'
            namespace = {}; exec(source, namespace)
            image = compile_function(source)
            self.assertEqual(image.code, namespace['add'].__code__.co_code)
            self.assertIn(bytes([94, value]), image.code)
            self.assertEqual(load_image(image.to_bytes()), image)
        # Every encoded byte is valid. 256 needs LOAD_CONST, not EXTENDED_ARG;
        # literals beyond the small-int domain are exercised with their
        # constants by NativeLoadConstExportTests below.
        for value in range(256):
            CPythonImage(bytes([128, 0, 94, value, 35, 0])).validate()
        self.assertIn(bytes([94, 255]), compile_function('def add(a,b): return 255').code)
        with self.assertRaisesRegex(ValueError, 'exceeds 4'):
            CPythonImage(bytes([128, 0]) + bytes([94, 1]) * 5 + bytes([35, 0])).validate()

    def test_multiplication_preserves_compiler_bytes_and_caches(self):
        for expression in ('a*b', 'b*a', 'a*(a-b)', '-(a*b)'):
            with self.subTest(expression=expression):
                source = f'def multiply(a,b): return {expression}'
                namespace = {}
                exec(source, namespace)
                function = namespace['multiply']
                image = compile_function(source, 'multiply')
                self.assertEqual(image.code, function.__code__.co_code)
                self.assertEqual(load_image(image.to_bytes()), image)
                for instruction in dis.get_instructions(function):
                    if instruction.opname == 'BINARY_OP':
                        self.assertEqual(image.code[instruction.offset+2:instruction.offset+12], bytes(10))

    def test_subtraction_preserves_compiler_bytes_and_caches(self):
        for expression in ('a-b', 'b-a', '(a-b)+b', '-(a-b)'):
            with self.subTest(expression=expression):
                source = f'def subtract(a,b): return {expression}'
                namespace = {}
                exec(source, namespace)
                function = namespace['subtract']
                image = compile_function(source, 'subtract')
                self.assertEqual(image.code, function.__code__.co_code)
                self.assertEqual(load_image(image.to_bytes()), image)
                for instruction in dis.get_instructions(function):
                    if instruction.opname == 'BINARY_OP':
                        self.assertEqual(image.code[instruction.offset+2:instruction.offset+12], bytes(10))
                self.assertIn('BINARY_OP', image.disassemble())

    def test_binary_arithmetic_rejects_invalid_modes_stack_tags_and_caches(self):
        for expression in ('a-b', 'a*b'):
            image = compile_function(f'def arithmetic(a,b): return {expression}', 'arithmetic')
            binary_mode = image.code[5]
            for mode in (1, 18, 23, 255):
                code = bytearray(image.code)
                code[5] = mode
                with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'only BINARY_OP'):
                    CPythonImage(bytes(code)).validate()
            for index in range(6, 16):
                code = bytearray(image.code)
                code[index] = 1
                with self.subTest(cache_byte=index), self.assertRaisesRegex(ValueError, 'CACHE'):
                    CPythonImage(bytes(code)).validate()
            code = bytes([128, 0, 44, binary_mode]) + bytes(10) + bytes([35, 0])
            with self.assertRaisesRegex(ValueError, 'underflow'):
                CPythonImage(code).validate()
            code = bytes([128, 0, 92, 1]) + bytes(8) + bytes([44, binary_mode]) + bytes(10) + bytes([35, 0])
            with self.assertRaisesRegex(ValueError, 'integer operands'):
                CPythonImage(code).validate((0, 255, 255, 255), 1, 8)

    def test_unary_negation_preserves_compiler_bytes(self):
        for expression in ('-a', '-b', '-(-a)'):
            with self.subTest(expression=expression):
                source = f'def negate(a,b): return {expression}'
                namespace = {}
                exec(source, namespace)
                image = compile_function(source, 'negate')
                self.assertEqual(image.code, namespace['negate'].__code__.co_code)
                self.assertEqual(load_image(image.to_bytes()), image)
                self.assertIn('UNARY_NEGATIVE', image.disassemble())

    def test_unary_negation_rejects_bad_stack_operand_and_type(self):
        for code, message in (
                (bytes([128, 0, 41, 0, 35, 0]), 'underflow'),
                (bytes([128, 0, 86, 0, 41, 1, 35, 0]), 'zero operand'),
                (bytes([128, 0, 86, 0, 41, 0]), 'no supported RETURN_VALUE')):
            with self.subTest(code=code.hex()), self.assertRaisesRegex(ValueError, message):
                CPythonImage(code).validate()
        # LOAD_GLOBAL pushes FUNCTION and NULL; NULL cannot be negated.
        code = bytes([128, 0, 92, 1]) + bytes(8) + bytes([41, 0, 35, 0])
        with self.assertRaisesRegex(ValueError, 'integer operand'):
            CPythonImage(code).validate((0, 255, 255, 255), 1, 8)

    def test_intrinsic1_compiler_emits_unary_positive_and_validates_selectors(self):
        source = 'def add(a,b): return +a'
        namespace = {}; exec(source, namespace)
        image = compile_function(source, 'add')
        self.assertEqual(image.code, namespace['add'].__code__.co_code)
        self.assertEqual(load_image(image.to_bytes()), image)
        self.assertIn(bytes([53, 5]), image.code)
        for instruction in dis.get_instructions(namespace['add']):
            if instruction.opname == 'CALL_INTRINSIC_1':
                self.assertEqual(instruction.opcode, 53)
                self.assertEqual(instruction.arg, 5)
                self.assertEqual(image.code[instruction.offset + 2:instruction.offset + 2], bytes(0))
        # A valid unary-positive image validates with an integer operand.
        CPythonImage(bytes([128, 0, 86, 0, 53, 5, 35, 0])).validate()
        # Selector 0 is invalid; selectors above the highest defined selector
        # are unknown.
        for selector in (0, 12, 255):
            with self.subTest(selector=selector), self.assertRaisesRegex(ValueError, 'selector'):
                CPythonImage(bytes([128, 0, 86, 0, 53, selector, 35, 0])).validate()
        # Unimplemented in-range selectors are rejected.
        for selector in (1, 2, 3, 4, 6, 7, 8, 9, 10, 11):
            with self.subTest(selector=selector), self.assertRaisesRegex(ValueError, 'implemented'):
                CPythonImage(bytes([128, 0, 86, 0, 53, selector, 35, 0])).validate()
        # Underflow and non-integer tags are rejected.
        with self.assertRaisesRegex(ValueError, 'underflow'):
            CPythonImage(bytes([128, 0, 53, 5, 35, 0])).validate()
        code = bytes([128, 0, 92, 1]) + bytes(8) + bytes([53, 5, 35, 0])
        with self.assertRaisesRegex(ValueError, 'integer'):
            CPythonImage(code).validate((0, 255, 255, 255), 1, 8)

    def test_intrinsic2_dispatch_rejects_every_selector_in_integer_subset(self):
        # CALL_INTRINSIC_2 serves exception-group and type-parameter metadata,
        # which require objects the bounded integer runtime does not provide.
        # The compiler therefore emits no bounded-subset trigger for it; the
        # dispatch still validates and rejects every selector explicitly.
        # Selector 0 is invalid; selectors above the defined range are unknown.
        for selector in (0, 6, 255):
            with self.subTest(selector=selector), self.assertRaisesRegex(ValueError, 'selector'):
                CPythonImage(bytes([128, 0, 86, 0, 86, 1, 54, selector, 35, 0])).validate()
        # Every defined selector is unsupported in the integer subset.
        for selector in (1, 2, 3, 4, 5):
            with self.subTest(selector=selector), self.assertRaisesRegex(ValueError, 'implemented'):
                CPythonImage(bytes([128, 0, 86, 0, 86, 1, 54, selector, 35, 0])).validate()
        # Two integer inputs are required before any rejection.
        with self.assertRaisesRegex(ValueError, 'underflow'):
            CPythonImage(bytes([128, 0, 54, 5, 35, 0])).validate()
        with self.assertRaisesRegex(ValueError, 'underflow'):
            CPythonImage(bytes([128, 0, 86, 0, 54, 5, 35, 0])).validate()
        code = bytes([128, 0, 86, 0, 86, 1, 54, 5, 35, 0])
        with self.assertRaisesRegex(ValueError, 'integer'):
            CPythonImage(code).validate((0, 255, 255, 255), 1, 8)



class NativeBundleExportTests(unittest.TestCase):
    def test_call_bundle_preserves_every_function_and_global_binding(self):
        bundle=compile_function(CALL_SOURCE,'entry')
        self.assertIsInstance(bundle,CPythonBundle)
        module=compile(CALL_SOURCE,'calls.py','exec',dont_inherit=True,optimize=0)
        codes=[v for v in module.co_consts if isinstance(v,types.CodeType)]
        self.assertEqual([v.code for v in bundle.functions],[v.co_code for v in codes])
        self.assertEqual(bundle.globals_maps,((255,255,255,255),(0,255,255,255)))
        self.assertEqual(load_image(bundle.to_bytes()),bundle)
        self.assertIn('CALL',bundle.disassemble())
        raw=bundle.to_bytes()
        for index,code in enumerate(codes):
            offset,length=struct.unpack_from('<HH',raw,20+index*8)
            self.assertEqual(raw[12+offset:12+offset+length],code.co_code)

    def test_call_bundle_rejects_dynamic_binding_unsupported_calls_and_bad_directory(self):
        sources=[CALL_SOURCE+'\nadd = entry\n', CALL_SOURCE+'\nprint("must not execute")\n',
                 'def add(a,b): return a+b\ndef entry(a,b): return add(a)',
                 'def entry(a,b): return abs(a)',
                 'def add[T](a,b): return a+b\ndef entry(a,b): return add(a,b)',
                 'def add(a,b=1): return a+b\ndef entry(a,b): return add(a,b)']
        for source in sources:
            with self.subTest(source=source),patch('builtins.print') as output:
                with self.assertRaises(ValueError):compile_module(source)
                output.assert_not_called()
        image=compile_module(CALL_SOURCE).to_bytes()
        variants=[]
        for index,value in [(12,5),(13,4),(14,1),(15,16),(16,1),(20,0),(22,255),(24,7)]:
            raw=bytearray(image);raw[index]=value;variants.append(raw)
        variants += [image[:-1],image+b'\0'*8]
        for raw in variants:
            with self.subTest(raw=bytes(raw).hex()),self.assertRaises(ValueError):load_image(raw)



class NativeImageExportTests(unittest.TestCase):
    def test_code_is_exact_cpython_output_with_caches(self):
        module = compile(SOURCE, "add.py", "exec", dont_inherit=True, optimize=0)
        code = next(value for value in module.co_consts if isinstance(value, types.CodeType))
        image = compile_function(SOURCE)
        self.assertEqual(image.code, code.co_code)
        self.assertEqual(image.to_bytes()[12:12+len(code.co_code)], code.co_code)
        self.assertEqual(CPythonImage.from_bytes(image.to_bytes()), image)
        self.assertEqual([i.opname for i in dis.get_instructions(code)],
                         ["RESUME", "LOAD_FAST_BORROW_LOAD_FAST_BORROW", "BINARY_OP", "RETURN_VALUE"])
        binary = next(i for i in dis.get_instructions(code) if i.opname == 'BINARY_OP')
        self.assertEqual(code.co_code[binary.offset+2:binary.offset+12], bytes(10))
        self.assertEqual(len(code.co_code),18)
        self.assertIn("CACHE", image.disassemble())

    def test_export_never_executes_source(self):
        with patch('builtins.print') as output:
            image = compile_function("print('must not run on host')\n" + SOURCE)
            output.assert_not_called()
        self.assertEqual(image.code, compile_function(SOURCE).code)

    def test_unsupported_functions_and_version_fail_explicitly(self):
        for source in ("def add(a,b): return a/b", "def add(a,b): return str(a)",
                       "def add(a,b,c): return a+b", "async def add(a,b): return a+b",
                       "def add(a,b):\n c=a+b\n return c", "def other(a,b): return a+b"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                compile_function(source)
        with patch("fpga_python.cpython.sys.version_info", (3,14,5)):
            with self.assertRaisesRegex(ValueError, "3.14.4 exactly"):
                compile_function(SOURCE)
        for value in (True, 1.0, -(1<<31)-1, 1<<31):
            with self.subTest(value=value), self.assertRaises(ValueError):
                integer_argument(value)

    def test_bad_images_and_cache_layout_rejected(self):
        image = compile_function(SOURCE).to_bytes()
        mutations = [image[:5], b"FPVM"+image[4:], image[:4]+struct.pack('<I',1)+image[8:],
                     image[:-1], image[:-1]+b'\x01']
        bad_cache = bytearray(image); bad_cache[18] = 1; mutations.append(bytes(bad_cache))
        for data in mutations:
            with self.subTest(data=data.hex()), self.assertRaises(ValueError):
                CPythonImage.from_bytes(data)

    def test_cli_export_and_disassemble(self):
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'add.cp14'
            self.assertEqual(main(['cpython-compile',str(ROOT/'examples/add.py'),'-o',str(target)]),0)
            output=io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(['cpython-disassemble',str(target)]),0)
            self.assertIn('BINARY_OP',output.getvalue())
            self.assertIn('RETURN_VALUE',output.getvalue())

    def test_host_sends_arguments_and_returns_device_result(self):
        from fpga_python.transport import CPythonSession
        from tests.test_transport import FakePort
        port=FakePort()
        session=CPythonSession(port)
        image=compile_function(SOURCE).to_bytes()
        session.upload(image)
        self.assertEqual(session.call(20,22).outputs,(-55,))
        self.assertEqual(session.call(-7,12).outputs,(-55,))
        self.assertEqual(port.commands[0].payload,image)
        self.assertEqual(port.commands[1].payload,struct.pack('<Iii',100000,20,22))
        self.assertEqual(port.commands[2].payload,struct.pack('<Iii',100000,-7,12))
        before=len(port.commands)
        for a,b in [(True,1),(0,1<<31)]:
            with self.assertRaises(ValueError):session.call(a,b)
        self.assertEqual(len(port.commands),before)

    def test_constant_envelope_upload_validates_before_the_wire(self):
        from fpga_python.transport import CPythonSession
        from tests.test_transport import FakePort
        port=FakePort()
        session=CPythonSession(port)
        # The concrete example from issue #157: -1, 256 and the signed 32-bit
        # bounds travel in one UPLOAD_CONSTANTS payload, byte-for-byte the
        # #156 envelope serialization.
        envelope=ConstantEnvelope((ConstantRecord(0,KIND_INT32,-1),
                                   ConstantRecord(1,KIND_INT32,256),
                                   ConstantRecord(2,KIND_INT32,INT_MIN),
                                   ConstantRecord(3,KIND_INT32,INT_MAX)))
        session.upload_constants(envelope)
        self.assertEqual(port.commands[-1].kind,UPLOAD_CONSTANTS)
        self.assertEqual(port.commands[-1].payload,envelope.to_bytes())
        # Nothing invalid or oversized ever reaches the port: bad kinds,
        # out-of-range or duplicate extents, and envelopes that cannot fit one
        # frame are refused host-side.
        before=len(port.commands)
        invalid=(ConstantEnvelope((ConstantRecord(0,7,-1),)),
                 ConstantEnvelope((ConstantRecord(256,KIND_INT32,0),)),
                 ConstantEnvelope((ConstantRecord(0,KIND_INT32,0),
                                   ConstantRecord(0,KIND_INT32,1))),
                 ConstantEnvelope((ConstantRecord(0,KIND_INT32,INT_MIN-1),)),
                 ConstantEnvelope(tuple(ConstantRecord(i,KIND_INT32,i)
                                        for i in range(228))))
        for bad in invalid:
            with self.assertRaises(ValueError):session.upload_constants(bad)
        with self.assertRaises(ValueError):
            session.upload_constants((ConstantRecord(0,KIND_INT32,0),))
        self.assertEqual(len(port.commands),before)



@unittest.skipUnless(shutil.which('verilator'), 'requires Verilator')
class NativeSystemCase(unittest.TestCase):
    def command(self, kind, sequence, payload=b''):
        return [('send',encode_frame(Frame(kind,sequence,payload))),('wait',2000)]

    def simulate(self, actions):
        result=run_actions(actions,native=True)
        decoder=Decoder();frames=decoder.feed(bytes.fromhex(result['tx_hex']))
        self.assertEqual(decoder.errors,0)
        return frames,result

    def reply(self,frames,sequence,command,status=0):
        replies=[f for f in frames if f.kind==REPLY and f.sequence==sequence]
        self.assertEqual(len(replies),1,(sequence,frames))
        self.assertEqual(replies[0].payload[:2],bytes([command,status]))

    def completion(self,frames,sequence):
        events=[f for f in frames if f.sequence==sequence and f.kind!=REPLY]
        self.assertTrue(events)
        self.assertEqual(events[-1].kind,DONE)
        self.assertEqual(sum(f.kind==DONE for f in events),1)
        self.assertTrue(all(f.kind==OUTPUT for f in events[:-1]))
        return [struct.unpack('<i',f.payload)[0] for f in events[:-1]],struct.unpack('<BQQ',events[-1].payload)

    def snapshot(self,frames,sequence):
        # reply() asserts the two-byte acknowledgment; STATUS replies carry
        # the <BBBBIQQ> snapshot beyond it.
        replies=[f for f in frames if f.kind==REPLY and f.sequence==sequence]
        self.assertEqual(len(replies),1,(sequence,frames))
        return struct.unpack('<BBBBIQQ',replies[0].payload[2:])



class NativeStackSystemTests(NativeSystemCase):
    def test_stack_operations_native_order_and_deepest_bundle_indexes(self):
        cases=[(CPythonImage(code),value) for code,value in stack_cases()]
        sub=bytes([44,10])+bytes(10)
        for body,value in ((bytes([89,1])*3+bytes([86,0,59,7]),15),
                           (bytes([89,1])*4+bytes([117,8]),10)):
            function=CPythonImage(bytes([128,0])+body+sub*7+bytes([35,0]))
            cases.append((CPythonBundle((function,),((255,)*4,),0),value))
        cases += [(tagged_stack_bundle(True),2),(tagged_stack_bundle(False),5)]
        actions=[]
        for index,(image,_) in enumerate(cases):
            actions+=self.command(UPLOAD,index*2+1,image.to_bytes())
            actions+=self.command(RUN,index*2+2,struct.pack('<Iii',1000,8,3))
        frames,_=self.simulate(actions)
        for index,(_,value) in enumerate(cases):
            values,done=self.completion(frames,index*2+2)
            self.assertEqual((values,done[0]),([value],0),index)

    def test_chained_assignment_compiler_and_nested_calls_repeated_runs(self):
        sources=['def add(a,b): a=b=a+b; return a+b',
                 'def leaf(a,b): a=b=a-b; return a+b\ndef add(a,b): a=b=a+b; return a+leaf(a,b)+b']
        actions=[];expected=[];seq=0
        for source in sources:
            namespace={};exec(source,namespace)
            seq+=1;actions+=self.command(UPLOAD,seq,compile_function(source).to_bytes())
            for a,b in ((8,3),(-7,12),(0,0),(8,3)):
                seq+=1;actions+=self.command(RUN,seq,struct.pack('<Iii',1000,a,b))
                expected.append((seq,namespace['add'](a,b)))
        frames,_=self.simulate(actions)
        for seq,value in expected:
            values,done=self.completion(frames,seq)
            self.assertEqual((values,done[0]),([value],0))

    def test_copied_and_swapped_function_and_null_tags_cannot_be_stored(self):
        actions=[]
        for index,moves in enumerate((bytes([59,1]),bytes([59,2]),bytes([117,2]))):
            bundle=tagged_stack_bundle(True)
            # Keep a structurally valid directory; bypass host code validation.
            raw=bytearray(bundle.to_bytes())
            start=12+struct.unpack_from('<H',raw,28)[0]
            raw[start+12:start+16]=moves+bytes([112,0])
            actions+=self.command(UPLOAD,index*2+1,raw)
            actions+=self.command(RUN,index*2+2,struct.pack('<Iii',1000,8,3))
        frames,_=self.simulate(actions)
        for index in range(3):
            values,done=self.completion(frames,index*2+2)
            self.assertEqual((values,done[0]),([],2))

    def test_stack_operations_device_faults_frame_isolation_and_reset(self):
        cases=[]
        for opcode,depth,status in ((59,0,3),(117,0,3),(117,1,3),
                                    (59,2,4),(117,2,4),(59,255,4),(117,255,4)):
            cases.append((bytes([128,0,86,0,opcode,depth,35,0]),status))
        cases += [(bytes([128,0,opcode,2,35,0]),4) for opcode in (59,117)]
        cases += [(bytes([128,0,89,1,89,1,59,depth,35,0]),5) for depth in (1,4)]
        actions=[]
        for index,(code,_) in enumerate(cases):
            raw=struct.pack('<4sII',b'CP14',VERSION_WORD,len(code))+code+bytes(-len(code)%8)
            actions+=self.command(UPLOAD,index*2+1,raw)
            actions+=self.command(RUN,index*2+2,struct.pack('<Iii',100,8,3))
        seq=len(cases)*2
        for opcode in (59,117):
            # Caller retains an operand; callee must not access the caller frame.
            source='def leaf(a,b): return a+a\ndef add(a,b): return a+leaf(a,b)'
            bundle=compile_function(source)
            code=bytes([128,0,86,0,59,1,44,0])+bytes(10)+bytes([35,0])
            bundle=CPythonBundle((CPythonImage(code),bundle.functions[1]),bundle.globals_maps,1)
            raw=bytearray(bundle.to_bytes())
            start=12+struct.unpack_from('<H',raw,20)[0]
            raw[start+4:start+6]=bytes([opcode,2])
            seq+=1;actions+=self.command(UPLOAD,seq,raw)
            seq+=1;actions+=self.command(RUN,seq,struct.pack('<Iii',1000,8,3))
            cases.append((None,4))
        seq+=1;actions+=self.command(RESET,seq)
        seq+=1;actions+=self.command(UPLOAD,seq,tagged_stack_bundle(True).to_bytes())
        seq+=1;actions+=self.command(RUN,seq,struct.pack('<Iii',1000,8,3))
        frames,_=self.simulate(actions)
        for index,(_,status) in enumerate(cases):
            values,done=self.completion(frames,index*2+2)
            self.assertEqual((values,done[0]),([],status),index)
        self.assertEqual(self.completion(frames,seq)[0],[2])



class NativeLocalSystemTests(NativeSystemCase):
    def test_local_stores_compiled_assignments_calls_and_reinitialization(self):
        actions = []; expected = []; seq = 0
        for source in STORE_SOURCES:
            namespace = {}; exec(source, namespace)
            seq += 1
            actions += self.command(UPLOAD, seq, compile_function(source).to_bytes())
            for a,b in ((8,3), (-7,12), (0,0), (8,3)):
                seq += 1
                actions += self.command(RUN, seq, struct.pack('<Iii',1000,a,b))
                expected.append((seq, namespace['add'](a,b)))
        frames, _ = self.simulate(actions)
        for seq, value in expected:
            outputs, done = self.completion(frames, seq)
            self.assertEqual((outputs, done[0]), ([value], 0))

    def test_local_stores_native_aliases_and_order(self):
        actions = []
        for index, (code, _) in enumerate(store_cases()):
            actions += self.command(UPLOAD,index*2+1,CPythonImage(code).to_bytes())
            actions += self.command(RUN,index*2+2,struct.pack('<Iii',100,8,3))
        frames, _ = self.simulate(actions)
        for index, (_, value) in enumerate(store_cases()):
            outputs, done = self.completion(frames,index*2+2)
            self.assertEqual((outputs,done[0]),([value],0),index)

    def test_local_stores_device_faults_and_reset_recovery(self):
        cases = []
        for opcode in (112,113,114):
            for arg in ((2,255) if opcode == 112 else (2,16+2,32,255)):
                cases.append((bytes([128,0,89,1,opcode,arg,35,0]),3))
            for depth in range(2 if opcode == 114 else 1):
                cases.append((bytes([128,0])+bytes([86,0])*depth+bytes([opcode,0,35,0]),4))
        actions = []
        for index, (code, _) in enumerate(cases):
            raw = struct.pack('<4sII',b'CP14',VERSION_WORD,len(code))+code+bytes(-len(code)%8)
            actions += self.command(UPLOAD,index*2+1,raw)
            actions += self.command(RUN,index*2+2,struct.pack('<Iii',100,8,3))
        seq = len(cases)*2+1
        actions += self.command(RESET,seq)
        actions += self.command(UPLOAD,seq+1,compile_function(STORE_SOURCES[0]).to_bytes())
        actions += self.command(RUN,seq+2,struct.pack('<Iii',100,8,3))
        frames, _ = self.simulate(actions)
        for index, (_, status) in enumerate(cases):
            values, done = self.completion(frames,index*2+2)
            self.assertEqual((values,done[0]),([],status))
        self.assertEqual(self.completion(frames,seq+2)[0],[11])



class NativeConstantSystemTests(NativeSystemCase):
    def test_small_constants_compiled_single_bundle_and_repeated_runs(self):
        sources = ['def add(a,b): return a+1']
        sources += [f'def add(a,b): return {v}' for v in (0, 1, 254, 255)]
        sources += ['def leaf(a,b): return a+1\ndef add(a,b): return leaf(a,b)+1']
        actions = []; expected = []; seq = 0
        for source in sources:
            namespace = {}; exec(source, namespace)
            seq += 1
            actions += self.command(UPLOAD, seq, compile_function(source).to_bytes())
            for a, b in ((20, 22), (-7, 12), (0, 0)):
                seq += 1
                actions += self.command(RUN, seq, struct.pack('<Iii', 100, a, b))
                expected.append((seq, namespace['add'](a,b)))
        frames, _ = self.simulate(actions)
        for seq, value in expected:
            outputs, done = self.completion(frames, seq)
            self.assertEqual((outputs, done[0]), ([value], 0))

    def test_small_constant_stack_capacity_overflow_and_reset_recovery(self):
        add_one = compile_function('def add(a,b): return a+1')
        full = bytes([128, 0]) + bytes([94, 255])*4
        valid = full + (bytes([44, 0])+bytes(10))*3 + bytes([35, 0])
        invalid = full + bytes([94, 0, 35, 0])
        raw = struct.pack('<4sII', b'CP14', VERSION_WORD, len(invalid)) + invalid + bytes(-len(invalid)%8)
        actions = self.command(UPLOAD, 1, raw)
        actions += self.command(RUN, 2, struct.pack('<Iii', 100, 0, 0))
        actions += self.command(RESET, 3)
        actions += self.command(UPLOAD, 4, CPythonImage(valid).to_bytes())
        actions += self.command(RUN, 5, struct.pack('<Iii', 100, 0, 0))
        actions += self.command(UPLOAD, 6, add_one.to_bytes())
        actions += self.command(RUN, 7, struct.pack('<Iii', 100, (1<<31)-1, 0))
        actions += self.command(RUN, 8, struct.pack('<Iii', 100, 41, 0))
        frames, _ = self.simulate(actions)
        for seq, values, status, count in ((2, [], 5, 6), (5, [1020], 0, 9),
                                           (7, [], 1, 4), (8, [42], 0, 5)):
            outputs, done = self.completion(frames, seq)
            self.assertEqual((outputs, done[:2]), (values, (status, count)))



class NativeConstantTableSystemTests(NativeSystemCase):
    """Issue #157: transactional signed-int32 constant table loading on device."""

    @staticmethod
    def envelope_bytes(records):
        return ConstantEnvelope(
            tuple(ConstantRecord(index, KIND_INT32, value) for index, value in records)
        ).to_bytes()

    def snapshot(self, frames, sequence):
        # NativeSystemCase.snapshot asserts and unpacks the STATUS payload.
        replies = [f for f in frames if f.kind == REPLY and f.sequence == sequence]
        self.assertEqual(len(replies), 1, (sequence, frames))
        return struct.unpack('<BBBBIQQ', replies[0].payload[2:])

    def flags(self, frames, sequence):
        return self.snapshot(frames, sequence)[1]

    def test_int32_constant_table_upload_publishes_with_unchanged_code(self):
        # The concrete example: constants -1, 256, INT_MIN and INT_MAX with
        # unchanged code bytes. -1 and 256 are pinned from the CPython 3.14.4
        # compiler's own co_consts; the bounds come from the #156 envelope.
        values = []
        for source in ('def f(): return -1', 'def f(): return 256'):
            namespace = {}; exec(source, namespace)
            values.append(namespace['f'].__code__.co_consts[-1])
        values += [INT_MIN, INT_MAX]
        self.assertEqual(values, [-1, 256, -2147483648, 2147483647])
        namespace = {}; exec(SOURCE, namespace)
        payload = self.envelope_bytes(list(enumerate(values)))
        actions = self.command(UPLOAD, 1, compile_function(SOURCE).to_bytes())
        actions += self.command(RUN, 2, struct.pack('<Iii', 100, 20, 22))
        actions += self.command(UPLOAD_CONSTANTS, 3, payload)
        actions += self.command(RUN, 4, struct.pack('<Iii', 100, 20, 22))
        actions += self.command(GET_STATUS, 5)
        frames, result = self.simulate(actions)
        self.assertEqual(self.completion(frames, 2)[0], [namespace['add'](20, 22)])
        self.reply(frames, 3, UPLOAD_CONSTANTS)
        # The constants ride beside the image: same co_code, same result.
        self.assertEqual(self.completion(frames, 4)[0], [namespace['add'](20, 22)])
        self.assertEqual(self.flags(frames, 5), 3)
        self.assertEqual(result['image_valid'], 1)

    def test_rejected_constant_envelopes_invalidate_and_isolate_code(self):
        good = self.envelope_bytes([(0, -1), (1, 256)])
        cases = [
            # bad magic, bad version, truncated header
            struct.pack('<4sII', b'XXXX', 1, 1) + struct.pack('<IBi', 0, 0, -1),
            struct.pack('<4sII', b'CPCT', 2, 1) + struct.pack('<IBi', 0, 0, -1),
            b'CPCT' + struct.pack('<I', 1),
            # count/length mismatch: claims two records, carries one
            struct.pack('<4sII', b'CPCT', 1, 2) + struct.pack('<IBi', 0, 0, -1),
            # extra trailing record bytes beyond the declared count
            struct.pack('<4sII', b'CPCT', 1, 1) + struct.pack('<IBi', 0, 0, -1) * 2,
            # extent at and beyond MAX_CONSTANTS
            struct.pack('<4sII', b'CPCT', 1, 1) + struct.pack('<IBi', 256, 0, -1),
            struct.pack('<4sII', b'CPCT', 1, 1) + struct.pack('<IBi', 0xFFFFFFFF, 0, -1),
            # duplicate extent
            struct.pack('<4sII', b'CPCT', 1, 2) + struct.pack('<IBi', 0, 0, -1) * 2,
            # unsupported kind
            struct.pack('<4sII', b'CPCT', 1, 1) + struct.pack('<IBi', 0, 1, -1),
            # declared count beyond device capacity
            struct.pack('<4sII', b'CPCT', 1, 0xFFFFFFFF),
        ]
        actions = self.command(UPLOAD, 1, compile_function(SOURCE).to_bytes())
        actions += self.command(UPLOAD_CONSTANTS, 2, good)
        actions += self.command(GET_STATUS, 3)
        seq = 4
        for payload in cases:
            actions += self.command(UPLOAD_CONSTANTS, seq, payload)
            actions += self.command(GET_STATUS, seq + 1)
            seq += 2
        # A corrupt frame fails checksum before the envelope is judged.
        corrupt = bytearray(encode_frame(Frame(UPLOAD_CONSTANTS, seq, good)))
        corrupt[7] ^= 1
        actions += [('send', bytes(corrupt)), ('wait', 2000)]
        # An incomplete frame times out mid-envelope.
        actions += [('send', encode_frame(Frame(UPLOAD_CONSTANTS, seq + 1, good))[:20]),
                    ('wait', 3000)]
        seq += 2
        # Rejections never touch the runnable image: the code still executes.
        actions += self.command(RUN, seq, struct.pack('<Iii', 100, 20, 22))
        frames, result = self.simulate(actions)
        self.reply(frames, 2, UPLOAD_CONSTANTS)
        self.assertEqual(self.flags(frames, 3), 3)
        for index in range(len(cases)):
            self.reply(frames, 4 + index * 2, UPLOAD_CONSTANTS, 10)
            # Recognition invalidates the previous table even when the frame
            # is rejected; the image bit is untouched.
            self.assertEqual(self.flags(frames, 5 + index * 2), 1)
        self.reply(frames, seq - 2, UPLOAD_CONSTANTS, 5)
        self.reply(frames, seq - 1, UPLOAD_CONSTANTS, 9)
        self.assertEqual(self.completion(frames, seq)[0], [42])
        self.assertEqual(result['image_valid'], 1)

    def test_single_frame_capacity_boundary(self):
        # 227 records (2055 payload bytes) is the largest envelope one frame
        # can carry; the transport refuses to frame anything larger.
        full = self.envelope_bytes([(i, i - 113) for i in range(227)])
        self.assertEqual(len(full), 12 + 227 * 9)
        with self.assertRaises(ProtocolError):
            encode_frame(Frame(UPLOAD_CONSTANTS, 2,
                               self.envelope_bytes([(i, 0) for i in range(228)])))
        actions = self.command(UPLOAD_CONSTANTS, 1, full)
        actions += self.command(GET_STATUS, 2)
        frames, _ = self.simulate(actions)
        self.reply(frames, 1, UPLOAD_CONSTANTS)
        self.assertEqual(self.flags(frames, 2), 2)

    def test_reset_clears_and_shorter_replacement_republishes(self):
        first = self.envelope_bytes(list(enumerate([-1, 256, INT_MIN, INT_MAX])))
        second = self.envelope_bytes([(0, 7), (1, 9)])
        actions = self.command(UPLOAD_CONSTANTS, 1, first)
        actions += self.command(GET_STATUS, 2)
        actions += self.command(RESET, 3)
        actions += self.command(GET_STATUS, 4)
        actions += self.command(UPLOAD_CONSTANTS, 5, second)
        actions += self.command(GET_STATUS, 6)
        frames, _ = self.simulate(actions)
        self.reply(frames, 1, UPLOAD_CONSTANTS)
        self.assertEqual(self.flags(frames, 2), 2)
        self.reply(frames, 3, RESET)
        self.assertEqual(self.flags(frames, 4), 0)
        self.reply(frames, 5, UPLOAD_CONSTANTS)
        self.assertEqual(self.flags(frames, 6), 2)

    def test_constant_upload_during_run_is_busy_without_invalidating(self):
        # One multiply plus a NOP slide keep the core busy for hundreds of
        # cycles while the constants header is recognized; like UPLOAD, a busy
        # UPLOAD_CONSTANTS is rejected and leaves the published table alone.
        code = (bytes([128, 0]) + bytes([86, 0, 86, 1, 44, 5]) + bytes(10)
                + bytes([27, 0]) * 111 + bytes([86, 0, 44, 0]) + bytes(10)
                + bytes([35, 0]))
        self.assertEqual(len(code), 256)
        actions = self.command(UPLOAD, 1, CPythonImage(code).to_bytes())
        actions += self.command(UPLOAD_CONSTANTS, 2, self.envelope_bytes([(0, -1), (1, 256)]))
        actions += [('send', encode_frame(Frame(RUN, 3, struct.pack('<Iii', 500, 20, 22)))),
                    ('wait', 100)]
        actions += [('send', encode_frame(Frame(UPLOAD_CONSTANTS, 4, self.envelope_bytes([(2, 7)])))),
                    ('wait', 100)]
        actions += [('send', encode_frame(Frame(GET_STATUS, 5))), ('wait', 1500)]
        frames, _ = self.simulate(actions)
        self.reply(frames, 2, UPLOAD_CONSTANTS)
        self.reply(frames, 4, UPLOAD_CONSTANTS, 6)
        state = self.snapshot(frames, 5)
        self.assertEqual(state[0], 2)  # RUNNING
        self.assertEqual(state[1], 3)  # image and constants both still valid
        self.assertEqual(self.completion(frames, 3)[0], [460])



class NativeLoadConstSystemTests(NativeSystemCase):
    """Issue #79 first milestone: execute LOAD_CONST (82) for int32 constants."""

    @staticmethod
    def _function(source):
        namespace = {}; exec(source, namespace)
        code = namespace['add'].__code__
        return namespace['add'], compile_function(source), function_constants(code)

    def test_concrete_example_runs_unchanged_through_the_loader(self):
        # Freshly compiled return -1 / return 256 (plus the domain's other
        # bounds) upload as exact compiler bytes plus a typed envelope; the
        # expected results come from pinned CPython 3.14.4 execution.
        sources = ('def add(a,b): return -1', 'def add(a,b): return 256',
                   'def add(a,b): return 300', 'def add(a,b): return a+300',
                   'def add(a,b): return -2147483648',
                   'def add(a,b): return 2147483647')
        actions = []; expected = []; seq = 0
        for source in sources:
            function, image, envelope = self._function(source)
            seq += 1; actions += self.command(UPLOAD, seq, image.to_bytes())
            seq += 1; actions += self.command(UPLOAD_CONSTANTS, seq, envelope.to_bytes())
            for a, b in ((20, 22), (-7, 12), (0, 0)):
                seq += 1
                actions += self.command(RUN, seq, struct.pack('<Iii', 100, a, b))
                expected.append((seq, function(a, b)))
        frames, _ = self.simulate(actions)
        for seq, value in expected:
            outputs, done = self.completion(frames, seq)
            self.assertEqual((outputs, done[0]), ([value], 0), (seq, value))

    def test_constant_and_image_upload_order_is_independent(self):
        function, image, envelope = self._function('def add(a,b): return 300')
        actions = self.command(UPLOAD_CONSTANTS, 1, envelope.to_bytes())
        actions += self.command(UPLOAD, 2, image.to_bytes())
        actions += self.command(RUN, 3, struct.pack('<Iii', 100, 20, 22))
        frames, _ = self.simulate(actions)
        self.assertEqual(self.completion(frames, 3)[0], [function(20, 22)])

    def test_reset_and_reupload_control_constant_availability(self):
        function, image, envelope = self._function('def add(a,b): return -1')
        actions = self.command(UPLOAD, 1, image.to_bytes())
        actions += self.command(UPLOAD_CONSTANTS, 2, envelope.to_bytes())
        actions += self.command(RUN, 3, struct.pack('<Iii', 100, 20, 22))
        actions += self.command(RESET, 4)
        actions += self.command(UPLOAD, 5, image.to_bytes())
        # RESET dropped the published table: the same image now faults
        # instead of serving a constant nobody uploaded.
        actions += self.command(RUN, 6, struct.pack('<Iii', 100, 20, 22))
        actions += self.command(UPLOAD_CONSTANTS, 7, envelope.to_bytes())
        actions += self.command(RUN, 8, struct.pack('<Iii', 100, 20, 22))
        frames, _ = self.simulate(actions)
        self.assertEqual(self.completion(frames, 3)[0], [function(20, 22)])
        self.assertEqual(self.completion(frames, 6)[1][:2], (3, 2))  # INVALID_ADDRESS
        self.assertEqual(self.completion(frames, 8)[0], [function(20, 22)])

    def test_missing_extents_fault_without_serving_stale_entries(self):
        # A shorter replacement must not leak entries from the previous,
        # larger table: LOAD_CONST of a dropped extent is a bad index.
        larger = ConstantEnvelope((ConstantRecord(0, KIND_INT32, 7),
                                   ConstantRecord(1, KIND_INT32, 9))).to_bytes()
        smaller = ConstantEnvelope((ConstantRecord(0, KIND_INT32, 7),)).to_bytes()
        loads_zero = CPythonImage(bytes([128, 0, 82, 0, 35, 0])).to_bytes()
        loads_one = CPythonImage(bytes([128, 0, 82, 1, 35, 0])).to_bytes()
        actions = self.command(UPLOAD, 1, loads_zero)
        actions += self.command(UPLOAD_CONSTANTS, 2, larger)
        actions += self.command(RUN, 3, struct.pack('<Iii', 100, 20, 22))
        actions += self.command(UPLOAD, 4, loads_one)
        actions += self.command(UPLOAD_CONSTANTS, 5, smaller)
        actions += self.command(RUN, 6, struct.pack('<Iii', 100, 20, 22))
        frames, _ = self.simulate(actions)
        self.assertEqual(self.completion(frames, 3)[0], [7])
        self.assertEqual(self.completion(frames, 6)[1][:2], (3, 2))  # INVALID_ADDRESS
        # Without any envelope the same image faults too.
        actions = self.command(UPLOAD, 1, loads_one)
        actions += self.command(RUN, 2, struct.pack('<Iii', 100, 20, 22))
        frames, _ = self.simulate(actions)
        self.assertEqual(self.completion(frames, 2)[1][:2], (3, 2))

    def test_load_const_stack_capacity_fault(self):
        # LOAD_CONST owns zero cache units: five two-byte units fill the
        # four-entry single-function stack before the fifth push. The host
        # codec rejects the depth first; the device check is exercised
        # through a raw image, like every other device fault fixture.
        code = bytes([128, 0]) + bytes([82, 0]) * 5 + bytes([35, 0])
        with self.assertRaisesRegex(ValueError, 'exceeds 4'):
            CPythonImage(code).validate()
        image = struct.pack('<4sII', b'CP14', VERSION_WORD, len(code)) + code + bytes(-len(code) % 8)
        envelope = ConstantEnvelope((ConstantRecord(0, KIND_INT32, 7),)).to_bytes()
        actions = self.command(UPLOAD, 1, image)
        actions += self.command(UPLOAD_CONSTANTS, 2, envelope)
        actions += self.command(RUN, 3, struct.pack('<Iii', 100, 20, 22))
        frames, _ = self.simulate(actions)
        outputs, done = self.completion(frames, 3)
        self.assertEqual(outputs, [])
        self.assertEqual(done[0], 5)  # STACK_OVERFLOW
        self.assertEqual(done[1], 6)   # the faulting push is attempted



class NativeHeapServiceCase(NativeSystemCase):
    """Shared framed heap-service helpers for issues #159/#160/#161/#162."""
    def alloc(self, sequence, value, type_id=INTEGER):
        return self.command(HEAP_ALLOC, sequence, struct.pack('<Bi', type_id, value))

    def box(self, sequence, value):
        return self.command(HEAP_BOX, sequence, struct.pack('<i', value))

    def heap_reply(self, frames, sequence, command, status=0):
        replies = [f for f in frames if f.kind == REPLY and f.sequence == sequence]
        self.assertEqual(len(replies), 1, (sequence, frames))
        self.assertEqual(replies[0].payload[:2], bytes([command, status]))
        return replies[0].payload[2:]

    def heap_type_reply(self, frames, sequence, status=0):
        return struct.unpack('<BB', self.heap_reply(frames, sequence, HEAP_TYPE, status))

    def retain(self, sequence, handle):
        return self.command(HEAP_RETAIN, sequence, struct.pack('<I', handle))

    def read(self, sequence, handle):
        return self.command(HEAP_READ, sequence, struct.pack('<I', handle))

    def release(self, sequence, handle):
        return self.command(HEAP_RELEASE, sequence, struct.pack('<I', handle))

    def type_read(self, sequence, handle):
        return self.command(HEAP_TYPE, sequence, struct.pack('<I', handle))

    def unbox(self, sequence, handle):
        return self.command(HEAP_UNBOX, sequence, struct.pack('<I', handle))

    def write(self, sequence, handle, value):
        return self.command(HEAP_WRITE, sequence, struct.pack('<Ii', handle, value))

class NativeHeapSystemTests(NativeHeapServiceCase):
    """Issue #159: bounded heap allocator with validated handles."""

    def test_concrete_example_allocate_release_and_reuse(self):
        # One fixed-size slot: allocate, read and rewrite it, release it,
        # refuse the stale handle, and reuse the slot under a new generation.
        actions = self.alloc(1, -5)
        actions += self.read(2, 0)
        actions += self.write(3, 0, 7)
        actions += self.read(4, 0)
        actions += self.release(5, 0)
        actions += self.release(6, 0)
        actions += self.read(7, 0)
        actions += self.alloc(8, 256)
        actions += self.read(9, 0x10)
        frames, _ = self.simulate(actions)
        # Slot 0 generation 0 is handle 0 by the serialized handle contract.
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 1, HEAP_ALLOC))[0], 0)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 2, HEAP_READ))[0], -5)
        self.heap_reply(frames, 3, HEAP_WRITE)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 4, HEAP_READ))[0], 7)
        self.heap_reply(frames, 5, HEAP_RELEASE)
        self.heap_reply(frames, 6, HEAP_RELEASE, 12)   # double release
        self.heap_reply(frames, 7, HEAP_READ, 12)      # stale handle
        reused = struct.unpack('<I', self.heap_reply(frames, 8, HEAP_ALLOC))[0]
        self.assertEqual(reused, 0x10)                  # same slot, next generation
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 9, HEAP_READ))[0], 256)
        # The released handle stays refused even though the slot is live again.
        frames, _ = self.simulate(self.write(1, 0, 9))
        self.heap_reply(frames, 1, HEAP_WRITE, 12)

    def test_pool_capacity_and_deterministic_slot_reuse(self):
        actions = []; handles = []
        for index in range(16):
            actions += self.alloc(index + 1, index * 3 - 24)
        actions += self.alloc(17, 999)                  # 17th: pool exhausted
        actions += self.release(18, 5)
        actions += self.alloc(19, 42)                  # reuses the freed slot
        actions += self.read(20, 0)
        actions += self.read(21, 15)
        frames, _ = self.simulate(actions)
        for index in range(16):
            handle = struct.unpack('<I', self.heap_reply(frames, index + 1, HEAP_ALLOC))[0]
            self.assertEqual(handle, index)
            handles.append(handle)
        self.heap_reply(frames, 17, HEAP_ALLOC, 11)
        reused = struct.unpack('<I', self.heap_reply(frames, 19, HEAP_ALLOC))[0]
        self.assertEqual(reused, 0x15)                 # slot 5, generation 1
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 20, HEAP_READ))[0], -24)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 21, HEAP_READ))[0], 21)

    def test_stale_never_allocated_and_malformed_handles(self):
        # A fresh pool: no slot is live, so even handle 0 is refused.
        actions = self.read(1, 0)
        actions += self.alloc(2, -1)
        # Generation mismatches in both directions, never-allocated slots, and
        # nonzero reserved handle bits are all BAD_HANDLE.
        for sequence, handle in ((3, 0x10), (4, 0x10000), (5, 1 << 31),
                                 (6, 1 << 20), (7, 0x80000010 | 0), (8, 15)):
            actions += self.read(sequence, handle)
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 1, HEAP_READ, 12)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 2, HEAP_ALLOC))[0], 0)
        for sequence in range(3, 9):
            self.heap_reply(frames, sequence, HEAP_READ, 12)
        # Writes and releases validate exactly like reads.
        actions = self.write(1, 0x10, 5) + self.release(2, 0x10)
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 1, HEAP_WRITE, 12)
        self.heap_reply(frames, 2, HEAP_RELEASE, 12)

    def test_reset_clears_pool_and_bumps_generations(self):
        actions = self.alloc(1, -5)
        actions += self.command(RESET, 2)
        actions += self.read(3, 0)
        actions += self.alloc(4, 7)
        # The RESET command frees the whole pool and bumps every generation:
        # the fresh round starts one generation later, observable in the
        # handles, and pre-reset handles are refused.
        for index in range(15):
            actions += self.alloc(5 + index, index)
        actions += self.alloc(20, 999)                  # slot 0 is held: pool full
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 1, HEAP_ALLOC)
        self.heap_reply(frames, 2, RESET)
        self.heap_reply(frames, 3, HEAP_READ, 12)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 4, HEAP_ALLOC))[0], 0x10)
        for index in range(15):
            handle = struct.unpack('<I', self.heap_reply(frames, 5 + index, HEAP_ALLOC))[0]
            self.assertEqual(handle, 0x11 + index)
        self.heap_reply(frames, 20, HEAP_ALLOC, 11)

    def test_heap_commands_isolate_image_and_constants(self):
        source = 'def add(a,b): return 300'
        namespace = {}; exec(source, namespace)
        image = compile_function(source)
        envelope = function_constants(namespace['add'].__code__)
        actions = self.command(UPLOAD, 1, image.to_bytes())
        actions += self.command(UPLOAD_CONSTANTS, 2, envelope.to_bytes())
        actions += self.alloc(3, -5)
        actions += self.read(4, 0)
        actions += self.type_read(5, 0)
        actions += self.command(GET_STATUS, 6)
        actions += self.command(RUN, 7, struct.pack('<Iii', 100, 20, 22))
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 3, HEAP_ALLOC)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 4, HEAP_READ))[0], -5)
        self.assertEqual(self.heap_type_reply(frames, 5), (INTEGER, 0))
        self.assertEqual(self.snapshot(frames, 6)[1], 3)  # image and constants intact
        self.assertEqual(self.completion(frames, 7)[0], [namespace['add'](20, 22)])

    def test_heap_payload_lengths_are_rejected_without_state_change(self):
        for kind, payload in ((HEAP_ALLOC, b''), (HEAP_ALLOC, bytes(4)),
                              (HEAP_TYPE, bytes(5)), (HEAP_READ, bytes(5)),
                              (HEAP_WRITE, bytes(4)), (HEAP_RELEASE, bytes(8)),
                              (HEAP_BOX, bytes(5)), (HEAP_UNBOX, bytes(3)),
                              (HEAP_RETAIN, bytes(5)), (HEAP_RETAIN, bytes(3))):
            with self.subTest(kind=kind, length=len(payload)):
                actions = self.command(kind, 1, payload)
                actions += self.alloc(2, -5)
                frames, _ = self.simulate(actions)
                self.reply(frames, 1, kind, 4)
                # The rejected command allocated nothing.
                self.assertEqual(
                    struct.unpack('<I', self.heap_reply(frames, 2, HEAP_ALLOC))[0], 0)

class NativeHeapHeaderSystemTests(NativeHeapServiceCase):
    """Issue #160: builtin object headers and type IDs."""

    def test_live_slot_reports_type_and_identity(self):
        # Concrete example: a live slot reports its type, alias handles share
        # one identity, and distinct live slots never do.
        actions = self.alloc(1, -5, INTEGER)
        actions += self.type_read(2, 0)              # the slot's type and index
        actions += self.type_read(3, 0)              # the same handle again: alias
        actions += self.alloc(4, -5, INTEGER)        # an equal but distinct object
        actions += self.type_read(5, 1)
        actions += self.write(6, 0, 7)               # a write through the alias copy
        actions += self.read(7, 0)                   # is visible through the original
        actions += self.release(8, 0)
        actions += self.type_read(9, 0)             # stale handle
        frames, _ = self.simulate(actions)
        self.assertEqual(self.heap_type_reply(frames, 2), (INTEGER, 0))
        self.assertEqual(self.heap_type_reply(frames, 3), (INTEGER, 0))
        self.assertEqual(self.heap_type_reply(frames, 5), (INTEGER, 1))
        self.heap_reply(frames, 6, HEAP_WRITE)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 7, HEAP_READ))[0], 7)
        self.heap_reply(frames, 8, HEAP_RELEASE)
        self.heap_reply(frames, 9, HEAP_TYPE, 12)

    def test_builtin_type_registry_domains(self):
        # BOOL and NONE payload domains are pinned to the CPython 3.14.4
        # value domain: int(True)/int(False) and the none singleton's zero.
        self.assertEqual((int(True), int(False)), (1, 0))
        actions = self.alloc(1, INT_MIN, INTEGER)    # any int32 fits INTEGER
        actions += self.alloc(2, INT_MAX, INTEGER)
        actions += self.alloc(3, int(False), BOOL)
        actions += self.alloc(4, int(True), BOOL)
        actions += self.alloc(5, 0, NONE)
        actions += self.type_read(6, 0)
        actions += self.type_read(7, 3)
        actions += self.type_read(8, 4)
        actions += self.read(9, 3)
        frames, _ = self.simulate(actions)
        for sequence in range(1, 6):
            self.heap_reply(frames, sequence, HEAP_ALLOC)
        self.assertEqual(self.heap_type_reply(frames, 6), (INTEGER, 0))
        self.assertEqual(self.heap_type_reply(frames, 7), (BOOL, 3))
        self.assertEqual(self.heap_type_reply(frames, 8), (NONE, 4))
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 9, HEAP_READ))[0], 1)

    def test_unknown_types_and_bad_domains_reject_without_state_change(self):
        cases = [(MAX_TYPE_ID + 1, 0), (7, 0), (255, -1),
                 (BOOL, 7), (BOOL, -1), (NONE, 1), (NONE, INT_MIN)]
        for sequence, (type_id, value) in enumerate(cases, 1):
            actions = self.alloc(sequence, value, type_id)
            frames, _ = self.simulate(actions)
            self.heap_reply(frames, sequence, HEAP_ALLOC, 13)  # BAD_TYPE
        # The host codec refuses the same inputs before any byte is sent.
        for type_id, value in cases:
            with self.subTest(case=(type_id, value)):
                self.assertFalse(type_payload_domain(type_id, value))
        # Nothing was committed: the first valid allocation still takes slot 0.
        frames, _ = self.simulate(self.alloc(1, 5, INTEGER))
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 1, HEAP_ALLOC))[0], 0)

    def test_reset_invalidates_typed_handles(self):
        actions = self.alloc(1, 1, BOOL)
        actions += self.command(RESET, 2)
        actions += self.type_read(3, 0)
        actions += self.alloc(4, 0, NONE)
        actions += self.type_read(5, 0x10)
        actions += self.unbox(6, 0)
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 1, HEAP_ALLOC)
        self.heap_reply(frames, 2, RESET)
        self.heap_reply(frames, 3, HEAP_TYPE, 12)    # pre-reset handle stale
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 4, HEAP_ALLOC))[0], 0x10)
        self.assertEqual(self.heap_type_reply(frames, 5), (NONE, 0))
        self.heap_reply(frames, 6, HEAP_UNBOX, 12)   # and so is any boxed access

class NativeHeapBoxSystemTests(NativeHeapServiceCase):
    """Issue #161: boxed int32 objects of the INTEGER heap type."""

    def test_box_unbox_concrete_example(self):
        # Box -7, preserve its object identity through two handles (alias
        # copies of one handle), then unbox -7 from either.
        actions = self.box(1, -7)
        actions += self.unbox(2, 0)
        actions += self.unbox(3, 0)
        actions += self.type_read(4, 0)
        frames, _ = self.simulate(actions)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 1, HEAP_BOX))[0], 0)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 2, HEAP_UNBOX))[0], -7)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 3, HEAP_UNBOX))[0], -7)
        self.assertEqual(self.heap_type_reply(frames, 4), (INTEGER, 0))

    def test_every_box_is_a_fresh_object(self):
        # Under pinned CPython 3.14.4 equal int values may share one object
        # (observed: int("5") is 5); this runtime's boxes never do, so no
        # int interning compatibility is claimed for any value.
        namespace = {}; exec('value = int("5")\nsame = 5\ninterned = value is same', namespace)
        self.assertTrue(namespace['interned'])
        actions = self.box(1, 5)
        actions += self.box(2, 5)
        actions += self.type_read(3, 0)
        actions += self.type_read(4, 1)
        actions += self.unbox(5, 0)
        actions += self.unbox(6, 1)
        actions += self.release(7, 0)
        actions += self.unbox(8, 1)
        frames, _ = self.simulate(actions)
        handles = [struct.unpack('<I', self.heap_reply(frames, sequence, HEAP_BOX))[0]
                   for sequence in (1, 2)]
        self.assertEqual(handles, [0, 1])     # distinct objects, equal value
        self.assertEqual(self.heap_type_reply(frames, 3), (INTEGER, 0))
        self.assertEqual(self.heap_type_reply(frames, 4), (INTEGER, 1))
        for sequence in (5, 6):
            self.assertEqual(
                struct.unpack('<i', self.heap_reply(frames, sequence, HEAP_UNBOX))[0], 5)
        # Releasing one box never disturbs its equal-valued sibling.
        self.heap_reply(frames, 7, HEAP_RELEASE)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 8, HEAP_UNBOX))[0], 5)

    def test_unbox_rejects_wrong_type_and_stale_handles(self):
        actions = self.box(1, -1)                  # slot 0, INTEGER
        actions += self.alloc(2, 1, BOOL)         # slot 1, BOOL
        actions += self.alloc(3, 0, NONE)          # slot 2, NONE
        actions += self.unbox(4, 1)
        actions += self.unbox(5, 2)
        actions += self.unbox(6, 0)
        actions += self.release(7, 0)
        actions += self.unbox(8, 0)
        frames, _ = self.simulate(actions)
        for sequence in (1, 2, 3):
            self.heap_reply(frames, sequence, HEAP_BOX if sequence == 1 else HEAP_ALLOC)
        self.heap_reply(frames, 4, HEAP_UNBOX, 13)   # wrong type: BAD_TYPE
        self.heap_reply(frames, 5, HEAP_UNBOX, 13)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 6, HEAP_UNBOX))[0], -1)
        self.heap_reply(frames, 7, HEAP_RELEASE)
        self.heap_reply(frames, 8, HEAP_UNBOX, 12)   # stale handle

    def test_box_boundaries_and_allocation_failure(self):
        actions = self.box(1, INT_MIN) + self.box(2, INT_MAX)
        actions += self.unbox(3, 0) + self.unbox(4, 1)
        for index in range(14):                    # fill the remaining slots
            actions += self.box(5 + index, index)
        actions += self.box(19, 0)                 # seventeenth box: pool full
        actions += self.release(20, 0)
        actions += self.box(21, 7)                 # reuse under a new generation
        actions += self.unbox(22, 0x10)
        frames, _ = self.simulate(actions)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 3, HEAP_UNBOX))[0], INT_MIN)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 4, HEAP_UNBOX))[0], INT_MAX)
        for sequence in range(5, 19):
            self.heap_reply(frames, sequence, HEAP_BOX)
        self.heap_reply(frames, 19, HEAP_BOX, 11)    # HEAP_EXHAUSTED, nothing committed
        self.heap_reply(frames, 20, HEAP_RELEASE)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 21, HEAP_BOX))[0], 0x10)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 22, HEAP_UNBOX))[0], 7)

    def test_box_service_leaves_immediate_execution_unchanged(self):
        source = 'def add(a,b): return a+300'
        namespace = {}; exec(source, namespace)
        image = compile_function(source)
        envelope = function_constants(namespace['add'].__code__)
        actions = self.command(UPLOAD, 1, image.to_bytes())
        actions += self.command(UPLOAD_CONSTANTS, 2, envelope.to_bytes())
        actions += self.box(3, -7)
        actions += self.unbox(4, 0)
        actions += self.command(RUN, 5, struct.pack('<Iii', 100, 20, 22))
        actions += self.type_read(6, 0)
        actions += self.command(RUN, 7, struct.pack('<Iii', 100, -7, 12))
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 3, HEAP_BOX)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 4, HEAP_UNBOX))[0], -7)
        # Immediate argument arithmetic and constant loading are unchanged,
        # and the boxed object survives both runs.
        self.assertEqual(self.completion(frames, 5)[0], [namespace['add'](20, 22)])
        self.assertEqual(self.heap_type_reply(frames, 6), (INTEGER, 0))
        self.assertEqual(self.completion(frames, 7)[0], [namespace['add'](-7, 12)])

    def test_heap_commands_are_busy_during_run_and_survive_it(self):
        # Two multiplies plus a NOP slide keep the core busy long enough for
        # both new box commands to be recognized mid-run.
        code = (bytes([128, 0]) + bytes([86, 0, 86, 1, 44, 5]) + bytes(10)
                + bytes([86, 0, 86, 1, 44, 5]) + bytes(10)
                + bytes([27, 0]) * 104 + bytes([44, 0]) + bytes(10)
                + bytes([35, 0]))
        self.assertEqual(len(code), 256)
        actions = self.command(UPLOAD, 1, CPythonImage(code).to_bytes())
        actions += self.alloc(2, -5)
        actions += [('send', encode_frame(Frame(RUN, 3, struct.pack('<Iii', 500, 20, 22)))),
                    ('wait', 60)]
        actions += [('send', encode_frame(Frame(HEAP_BOX, 4, struct.pack('<i', 3)))),
                    ('wait', 60)]
        actions += [('send', encode_frame(Frame(HEAP_UNBOX, 5, struct.pack('<I', 0)))),
                    ('wait', 60)]
        actions += [('send', encode_frame(Frame(GET_STATUS, 6))), ('wait', 1500)]
        actions += self.read(7, 0)
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 2, HEAP_ALLOC)
        self.heap_reply(frames, 4, HEAP_BOX, 6)     # BUSY while running
        self.heap_reply(frames, 5, HEAP_UNBOX, 6)   # BUSY while running
        state = self.snapshot(frames, 6)
        self.assertEqual(state[0], 2)                  # RUNNING
        self.assertEqual(state[1], 1)                 # heap owns no image bit
        # The allocation survives the completed run untouched.
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 7, HEAP_READ))[0], -5)
        self.assertEqual(self.completion(frames, 3)[0], [880])

class NativeHeapOwnershipSystemTests(NativeHeapServiceCase):
    """Issue #162: reference ownership for boxed heap objects."""

    def test_duplicate_release_concrete_example(self):
        # Duplicating then releasing a boxed integer frees it only after
        # the final owner is released: one box, one retained alias owner,
        # and the box stays reachable until the second release.
        actions = self.box(1, -7)
        actions += self.retain(2, 0)
        actions += self.release(3, 0)               # one owner left: alive
        actions += self.unbox(4, 0)
        actions += self.type_read(5, 0)             # identity intact
        actions += self.write(6, 0, 5)              # alias writes stay visible
        actions += self.unbox(7, 0)
        actions += self.release(8, 0)               # the final owner frees it
        actions += self.unbox(9, 0)
        actions += self.release(10, 0)              # a further release is stale
        actions += self.alloc(11, 5, INTEGER)       # reuse under a new generation
        actions += self.unbox(12, 0x10)
        frames, _ = self.simulate(actions)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 1, HEAP_BOX))[0], 0)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 2, HEAP_RETAIN))[0], 2)
        self.heap_reply(frames, 3, HEAP_RELEASE)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 4, HEAP_UNBOX))[0], -7)
        self.assertEqual(self.heap_type_reply(frames, 5), (INTEGER, 0))
        self.heap_reply(frames, 6, HEAP_WRITE)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 7, HEAP_UNBOX))[0], 5)
        self.heap_reply(frames, 8, HEAP_RELEASE)
        self.heap_reply(frames, 9, HEAP_UNBOX, 12)   # freed: BAD_HANDLE
        self.heap_reply(frames, 10, HEAP_RELEASE, 12)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 11, HEAP_ALLOC))[0], 0x10)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 12, HEAP_UNBOX))[0], 5)

    def test_retain_validates_handles_and_failures_commit_nothing(self):
        # Retain validates like every handle operation: stale,
        # never-allocated and malformed handles report BAD_HANDLE, and the
        # failed operations leave the live object's owner count untouched.
        actions = self.retain(1, 0)                  # fresh pool: nothing live
        actions += self.box(2, -7)
        for sequence, handle in ((3, 0x10), (4, 1 << 20), (5, 1 << 31), (6, 15)):
            actions += self.retain(sequence, handle)
        actions += self.retain(7, 0)                # still one owner
        actions += self.retain(8, 0)                # then two, then three
        actions += self.release(9, 0) + self.release(10, 0)
        actions += self.release(11, 0)              # the third release frees it
        actions += self.unbox(12, 0)
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 1, HEAP_RETAIN, 12)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 2, HEAP_BOX))[0], 0)
        for sequence in range(3, 7):
            self.heap_reply(frames, sequence, HEAP_RETAIN, 12)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 7, HEAP_RETAIN))[0], 2)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 8, HEAP_RETAIN))[0], 3)
        for sequence in (9, 10, 11):
            self.heap_reply(frames, sequence, HEAP_RELEASE)
        self.heap_reply(frames, 12, HEAP_UNBOX, 12)

    def test_owner_ceiling_refuses_the_256th_retain(self):
        # The owner count is bounded 1..255 and never wraps: 254 retains
        # take a born box to 255 owners, the 256th retain is refused with
        # OWNER_OVERFLOW and commits nothing (a release then retain recovers
        # exactly 255), and RESET drops every owner at once.
        actions = self.box(1, 7)
        for index in range(254):
            actions += self.retain(2 + index, 0)
        actions += self.retain(256, 0)               # 256th owner: refused
        actions += self.unbox(257, 0)               # object intact and live
        actions += self.release(258, 0)              # back to 254 owners
        actions += self.retain(259, 0)              # recovery proves the
        actions += self.command(RESET, 260)          # refused retain committed
        actions += self.unbox(261, 0)                # no owner survives RESET
        actions += self.alloc(262, 9, INTEGER)       # slot 0, next generation
        frames, _ = self.simulate(actions)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 1, HEAP_BOX))[0], 0)
        for index in range(254):                    # counts climb 2..255
            self.assertEqual(struct.unpack(
                '<I', self.heap_reply(frames, 2 + index, HEAP_RETAIN))[0], 2 + index)
        self.heap_reply(frames, 256, HEAP_RETAIN, 14)   # OWNER_OVERFLOW
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 257, HEAP_UNBOX))[0], 7)
        self.heap_reply(frames, 258, HEAP_RELEASE)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 259, HEAP_RETAIN))[0], 255)
        self.heap_reply(frames, 260, RESET)
        self.heap_reply(frames, 261, HEAP_UNBOX, 12)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 262, HEAP_ALLOC))[0], 0x10)

    def test_final_owner_accounting_across_registered_types(self):
        # Ownership is one mechanism over every registered type — the
        # extension point for later epic #148 children: INTEGER, BOOL and
        # NONE objects each keep exactly their retained owners alive and
        # free with the final release only.
        actions = self.alloc(1, INT_MIN, INTEGER)
        actions += self.alloc(2, int(True), BOOL)
        actions += self.alloc(3, 0, NONE)
        for base, handle in ((4, 0), (6, 1), (8, 2)):
            actions += self.retain(base, handle) + self.retain(base + 1, handle)
        for base, handle in ((10, 0), (12, 1), (14, 2)):
            actions += self.release(base, handle) + self.release(base + 1, handle)
        actions += self.type_read(16, 0) + self.type_read(17, 1) + self.type_read(18, 2)
        actions += self.read(19, 1)
        actions += self.release(20, 0) + self.release(21, 1) + self.release(22, 2)
        actions += self.type_read(23, 0) + self.unbox(24, 0) + self.read(25, 2)
        frames, _ = self.simulate(actions)
        for sequence in range(1, 4):
            self.heap_reply(frames, sequence, HEAP_ALLOC)
        for sequence in (4, 6, 8):                  # each object reaches
            self.assertEqual(struct.unpack(         # two owners, then three
                '<I', self.heap_reply(frames, sequence, HEAP_RETAIN))[0], 2)
        for sequence in (5, 7, 9):
            self.assertEqual(struct.unpack(
                '<I', self.heap_reply(frames, sequence, HEAP_RETAIN))[0], 3)
        for sequence in range(10, 16):              # partial releases keep
            self.heap_reply(frames, sequence, HEAP_RELEASE)   # every object live
        self.assertEqual(self.heap_type_reply(frames, 16), (INTEGER, 0))
        self.assertEqual(self.heap_type_reply(frames, 17), (BOOL, 1))
        self.assertEqual(self.heap_type_reply(frames, 18), (NONE, 2))
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 19, HEAP_READ))[0], 1)
        for sequence in (20, 21, 22):               # the final owners free
            self.heap_reply(frames, sequence, HEAP_RELEASE)
        self.heap_reply(frames, 23, HEAP_TYPE, 12)
        self.heap_reply(frames, 24, HEAP_UNBOX, 12)
        self.heap_reply(frames, 25, HEAP_READ, 12)

    def test_ownership_is_busy_during_run_and_survives_it(self):
        # Two multiplies plus a NOP slide keep the core busy long enough
        # for RETAIN and RELEASE to be recognized mid-run; both report
        # BUSY without touching the pool, and the boxed object keeps its
        # owners across the completed run.
        code = (bytes([128, 0]) + bytes([86, 0, 86, 1, 44, 5]) + bytes(10)
                + bytes([86, 0, 86, 1, 44, 5]) + bytes(10)
                + bytes([27, 0]) * 104 + bytes([44, 0]) + bytes(10)
                + bytes([35, 0]))
        self.assertEqual(len(code), 256)
        actions = self.command(UPLOAD, 1, CPythonImage(code).to_bytes())
        actions += self.box(2, -7)
        actions += self.retain(3, 0)                # two owners before the run
        actions += [('send', encode_frame(Frame(RUN, 4, struct.pack('<Iii', 500, 20, 22)))),
                    ('wait', 60)]
        actions += [('send', encode_frame(Frame(HEAP_RETAIN, 5, struct.pack('<I', 0)))),
                    ('wait', 60)]
        actions += [('send', encode_frame(Frame(HEAP_RELEASE, 6, struct.pack('<I', 0)))),
                    ('wait', 60)]
        actions += [('send', encode_frame(Frame(GET_STATUS, 7))), ('wait', 1500)]
        actions += self.unbox(8, 0)                  # ownership survived the run
        actions += self.release(9, 0)                # one owner left
        actions += self.unbox(10, 0)
        actions += self.release(11, 0)               # the final owner frees it
        actions += self.unbox(12, 0)
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 2, HEAP_BOX)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 3, HEAP_RETAIN))[0], 2)
        self.heap_reply(frames, 5, HEAP_RETAIN, 6)   # BUSY while running
        self.heap_reply(frames, 6, HEAP_RELEASE, 6)  # BUSY while running
        state = self.snapshot(frames, 7)
        self.assertEqual(state[0], 2)                # RUNNING
        self.assertEqual(state[1], 1)                # heap owns no image bit
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 8, HEAP_UNBOX))[0], -7)
        self.heap_reply(frames, 9, HEAP_RELEASE)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 10, HEAP_UNBOX))[0], -7)
        self.heap_reply(frames, 11, HEAP_RELEASE)
        self.heap_reply(frames, 12, HEAP_UNBOX, 12)
        self.assertEqual(self.completion(frames, 4)[0], [880])

class NativeHeapOwnershipSystemTests(NativeHeapServiceCase):
    """Issue #162: ownership for boxed integer references."""

    def test_concrete_example_duplicate_then_release(self):
        # Box -7, duplicate it (a second owner), release once and still
        # read -7, then release the final owner: only now does the object
        # free, and the slot is reused under a new generation.
        actions = self.box(1, -7)
        actions += self.retain(2, 0)                   # duplicate: two owners
        actions += self.release(3, 0)                 # one owner remains
        actions += self.unbox(4, 0)                   # still live: -7
        actions += self.type_read(5, 0)
        actions += self.release(6, 0)                 # the final owner frees
        actions += self.unbox(7, 0)                   # stale handle
        actions += self.box(8, 9)                     # reuse, new generation
        actions += self.unbox(9, 0x10)
        frames, _ = self.simulate(actions)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 1, HEAP_BOX))[0], 0)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 2, HEAP_RETAIN))[0], 2)
        self.heap_reply(frames, 3, HEAP_RELEASE)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 4, HEAP_UNBOX))[0], -7)
        self.assertEqual(self.heap_type_reply(frames, 5), (INTEGER, 0))
        self.heap_reply(frames, 6, HEAP_RELEASE)
        self.heap_reply(frames, 7, HEAP_UNBOX, 12)    # freed only at the end
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 8, HEAP_BOX))[0], 0x10)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 9, HEAP_UNBOX))[0], 9)

    def test_release_underflow_is_unreachable_and_never_frees_early(self):
        # The count never underflows: reaching zero frees the slot and stales
        # the handle first, so extra releases meet BAD_HANDLE. A retained
        # object also never frees before its final owner.
        actions = self.box(1, 5)
        actions += self.retain(2, 0) + self.retain(3, 0)   # three owners
        actions += self.release(4, 0)
        actions += self.release(5, 0)
        actions += self.unbox(6, 0)                   # one owner left: live
        actions += self.release(7, 0)                 # frees now
        actions += self.release(8, 0)                # underflow attempt
        actions += self.release(9, 0)
        actions += self.read(10, 0)
        frames, _ = self.simulate(actions)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 2, HEAP_RETAIN))[0], 2)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 3, HEAP_RETAIN))[0], 3)
        for sequence in (4, 5):
            self.heap_reply(frames, sequence, HEAP_RELEASE)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 6, HEAP_UNBOX))[0], 5)
        self.heap_reply(frames, 7, HEAP_RELEASE)
        for sequence in (8, 9):
            self.heap_reply(frames, sequence, HEAP_RELEASE, 12)  # stale
        self.heap_reply(frames, 10, HEAP_READ, 12)

    def test_retain_rejects_stale_and_malformed_without_state_change(self):
        # Retain validates exactly like every other handle operation, and a
        # refused retain commits nothing: the pool still starts fresh.
        actions = self.retain(1, 0)                   # never allocated
        actions += self.box(2, -7)
        actions += self.retain(3, 0x10)              # stale generation
        actions += self.retain(4, 1 << 20)           # malformed reserved bits
        actions += self.retain(5, 1 << 31)
        actions += self.release(6, 0)                # free the only owner
        actions += self.retain(7, 0)                 # stale after release
        actions += self.box(8, 7)
        actions += self.retain(9, 0x10)
        frames, _ = self.simulate(actions)
        self.heap_reply(frames, 1, HEAP_RETAIN, 12)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 2, HEAP_BOX))[0], 0)
        for sequence in (3, 4, 5):
            self.heap_reply(frames, sequence, HEAP_RETAIN, 12)
        self.heap_reply(frames, 6, HEAP_RELEASE)
        self.heap_reply(frames, 7, HEAP_RETAIN, 12)
        # The fresh box still starts from one owner despite the refusals.
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 8, HEAP_BOX))[0], 0x10)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 9, HEAP_RETAIN))[0], 2)

    def test_owner_count_ceiling_refuses_the_256th_retain(self):
        # The 8-bit count holds at most 255 owners; the 256th retain reports
        # OWNER_OVERFLOW and commits nothing, then releasing one owner and
        # retaining it back proves the count never wrapped.
        actions = self.box(1, -1)                     # owner 1
        for index in range(254):                      # owners 2..255
            actions += self.retain(2 + index, 0)
        actions += self.retain(256, 0)                # refused: overflow
        actions += self.retain(257, 0)               # refused again
        actions += self.release(258, 0)              # 254 owners left
        actions += self.retain(259, 0)               # back to 255
        actions += self.unbox(260, 0)                # still live throughout
        frames, _ = self.simulate(actions)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 255, HEAP_RETAIN))[0], 255)
        self.heap_reply(frames, 256, HEAP_RETAIN, 14)   # OWNER_OVERFLOW
        self.heap_reply(frames, 257, HEAP_RETAIN, 14)
        self.heap_reply(frames, 258, HEAP_RELEASE)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 259, HEAP_RETAIN))[0], 255)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 260, HEAP_UNBOX))[0], -1)

    def test_aliases_and_later_types_share_the_ownership_mechanism(self):
        # Any copy of one handle names the same owners, distinct objects
        # never share them, and BOOL/NONE objects retain and release through
        # the same claimed header byte (the extension point for later types).
        actions = self.box(1, 3)
        actions += self.box(2, 3)                    # equal value, distinct object
        actions += self.retain(3, 1)                # only the second box gains
        actions += self.release(4, 0)               # the first box frees at once
        actions += self.unbox(5, 1)                 # the second is still live
        actions += self.alloc(6, 1, BOOL)           # reuse: slot 0, generation 1
        actions += self.alloc(7, 0, NONE)           # slot 2, generation 0
        actions += self.retain(8, 0x10)             # the BOOL object gains an owner
        actions += self.type_read(9, 0x10)
        actions += self.retain(10, 2)               # the NONE object too
        actions += self.release(11, 2)
        actions += self.read(12, 2)                 # NONE keeps its final owner
        frames, _ = self.simulate(actions)
        handles = [struct.unpack('<I', self.heap_reply(frames, sequence, HEAP_BOX))[0]
                   for sequence in (1, 2)]
        self.assertEqual(handles, [0, 1])
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 3, HEAP_RETAIN))[0], 2)
        self.heap_reply(frames, 4, HEAP_RELEASE)
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 5, HEAP_UNBOX))[0], 3)
        bool_handle = struct.unpack('<I', self.heap_reply(frames, 6, HEAP_ALLOC))[0]
        none_handle = struct.unpack('<I', self.heap_reply(frames, 7, HEAP_ALLOC))[0]
        self.assertEqual((bool_handle, none_handle), (0x10, 2))
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 8, HEAP_RETAIN))[0], 2)
        self.assertEqual(self.heap_type_reply(frames, 9), (BOOL, 0))
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 10, HEAP_RETAIN))[0], 2)
        self.heap_reply(frames, 11, HEAP_RELEASE)
        self.heap_reply(frames, 12, HEAP_READ)      # zero payload, still live

    def test_reset_invalidates_ownership_with_the_pool(self):
        # RESET frees every slot and bumps every generation: owners do not
        # survive it, and the fresh round starts from one owner again.
        actions = self.box(1, -7)
        actions += self.retain(2, 0)
        actions += self.command(RESET, 3)
        actions += self.retain(4, 0)                # stale after reset
        actions += self.box(5, 7)                   # slot 0, generation 1
        actions += self.retain(6, 0x10)
        frames, _ = self.simulate(actions)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 2, HEAP_RETAIN))[0], 2)
        self.heap_reply(frames, 3, RESET)
        self.heap_reply(frames, 4, HEAP_RETAIN, 12)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 5, HEAP_BOX))[0], 0x10)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 6, HEAP_RETAIN))[0], 2)

    def test_ownership_is_busy_during_run_and_survives_it(self):
        # Two multiplies plus a NOP slide keep the core busy long enough for
        # RETAIN to be recognized mid-run; ownership survives the completed
        # run untouched and immediate execution is unchanged.
        code = (bytes([128, 0]) + bytes([86, 0, 86, 1, 44, 5]) + bytes(10)
                + bytes([86, 0, 86, 1, 44, 5]) + bytes(10)
                + bytes([27, 0]) * 104 + bytes([44, 0]) + bytes(10)
                + bytes([35, 0]))
        self.assertEqual(len(code), 256)
        actions = self.command(UPLOAD, 1, CPythonImage(code).to_bytes())
        actions += self.box(2, -7)
        actions += self.retain(3, 0)
        actions += [('send', encode_frame(Frame(RUN, 4, struct.pack('<Iii', 500, 20, 22)))),
                    ('wait', 60)]
        actions += [('send', encode_frame(Frame(HEAP_RETAIN, 5, struct.pack('<I', 0)))),
                    ('wait', 60)]
        actions += [('send', encode_frame(Frame(HEAP_RELEASE, 6, struct.pack('<I', 0)))),
                    ('wait', 60)]
        actions += [('send', encode_frame(Frame(GET_STATUS, 7))), ('wait', 1500)]
        actions += self.unbox(8, 0)
        actions += self.type_read(9, 0)
        actions += self.command(RUN, 10, struct.pack('<Iii', 500, -7, 12))
        frames, _ = self.simulate(actions)
        self.assertEqual(struct.unpack('<I', self.heap_reply(frames, 3, HEAP_RETAIN))[0], 2)
        self.heap_reply(frames, 5, HEAP_RETAIN, 6)    # BUSY while running
        self.heap_reply(frames, 6, HEAP_RELEASE, 6)  # BUSY, nothing dropped
        state = self.snapshot(frames, 7)
        self.assertEqual(state[0], 2)                 # RUNNING
        self.assertEqual(state[1], 1)                  # heap owns no image bit
        # Two owners survive the completed run and the next one untouched.
        self.assertEqual(struct.unpack('<i', self.heap_reply(frames, 8, HEAP_UNBOX))[0], -7)
        self.assertEqual(self.heap_type_reply(frames, 9), (INTEGER, 0))
        self.assertEqual(self.completion(frames, 4)[0], [880])
        self.assertEqual(self.completion(frames, 10)[0], [-168])

class NativeMultiplicationSystemTests(NativeSystemCase):
    def test_multiplication_full_width_boundaries_and_repeated_calls(self):
        minimum, maximum = -(1 << 31), (1 << 31) - 1
        pairs = [(0, 0), (minimum, 0), (0, minimum), (minimum, 1), (1, minimum),
                 (minimum, -1), (-1, minimum), (maximum, 1), (maximum, -1),
                 (-7, 12), (7, -12), (-7, -12), (46340, 46340), (46341, 46341),
                 (-46340, 46340), (-46341, 46341), (65536, 65536), (-65536, 65536),
                 (minimum, minimum), (maximum, maximum), (8, 3)]
        # Exercise each multiplier bit, including products whose low 32 bits
        # look in range while the retained high bits prove overflow.
        pairs += [(1, 1 << bit) for bit in range(31)]
        pairs += [(4, -(1 << bit)) for bit in range(31)]
        rng = random.Random(445)
        pairs += [(rng.randrange(-30000, 30001), rng.randrange(-30000, 30001))
                  for _ in range(30)]
        pairs += [(rng.randrange(minimum, maximum+1), rng.randrange(minimum, maximum+1))
                  for _ in range(30)]
        source = (ROOT / 'examples/multiply.py').read_text()
        namespace = {}
        exec(source, namespace)
        actions = self.command(UPLOAD, 1, compile_function(source, 'multiply').to_bytes())
        for seq, (a, b) in enumerate(pairs, 2):
            actions += self.command(RUN, seq, struct.pack('<Iii', 100, a, b))
        frames, _ = self.simulate(actions)
        self.reply(frames, 1, UPLOAD)
        for seq, (a, b) in enumerate(pairs, 2):
            expected = namespace['multiply'](a, b)
            self.reply(frames, seq, RUN)
            values, done = self.completion(frames, seq)
            if minimum <= expected <= maximum:
                self.assertEqual((values, done[:2]), ([expected], (0, 4)), (a, b))
            else:
                self.assertEqual((values, done[:2]), ([], (1, 3)), (a, b))

    def test_multiplication_nested_calls_and_mixed_arithmetic(self):
        source = ('def multiply(a,b): return a*b\n'
                  'def middle(a,b): return -multiply(b,a)\n'
                  'def entry(a,b): return a + middle(a,b) - b\n')
        namespace = {}
        exec(source, namespace)
        bundle = compile_module(source)
        self.assertEqual([f.code for f in bundle.functions],
                         [namespace[name].__code__.co_code for name in ('multiply', 'middle', 'entry')])
        pairs = [(8, 3), (-7, 12), (0, 0), (-1000, -22)]
        actions = self.command(UPLOAD, 1, bundle.to_bytes())
        for seq, (a, b) in enumerate(pairs, 2):
            actions += self.command(RUN, seq, struct.pack('<Iii', 100, a, b))
        actions += self.command(RUN, 6, struct.pack('<Iii', 100, 46341, 46341))
        actions += self.command(RUN, 7, struct.pack('<Iii', 100, 8, 3))
        frames, _ = self.simulate(actions)
        for seq, (a, b) in enumerate(pairs, 2):
            values, done = self.completion(frames, seq)
            self.assertEqual((values, done[0]), ([namespace['entry'](a, b)], 0))
        values, done = self.completion(frames, 6)
        self.assertEqual((values, done[0]), ([], 1))
        self.assertEqual(self.completion(frames, 7)[0], [-19])

    def test_device_validates_multiplication_and_counts_one_instruction(self):
        image = compile_function('def multiply(a,b): return a*b', 'multiply')
        cases = []
        for code, status in ((bytes([128, 0, 44, 5, 35, 0]), 4),
                             (bytes([128, 0, 87, 1, 44, 5, 35, 0]), 3)):
            raw = struct.pack('<4sII', b'CP14', VERSION_WORD, len(code))
            cases.append((raw + code + bytes(-len(code) % 8), status))
        bundle = compile_module('def multiply(a,b): return a*b\ndef entry(a,b): return multiply(a,b)')
        raw = bytearray(bundle.to_bytes())
        entry_start = 12 + struct.unpack_from('<H', raw, 28)[0]
        raw[entry_start + 12:entry_start + 14] = bytes([44, 5])
        cases.append((raw, 2))
        actions = []
        for index, (raw, _) in enumerate(cases):
            actions += self.command(UPLOAD, index * 2 + 1, raw)
            actions += self.command(RUN, index * 2 + 2, struct.pack('<Iii', 100, 8, 3))
        actions += self.command(RESET, 7)
        actions += self.command(UPLOAD, 8, image.to_bytes())
        # Budget 3 allows the whole multiplication, but not RETURN_VALUE.
        actions += self.command(RUN, 9, struct.pack('<Iii', 3, 8, 3))
        actions += self.command(RUN, 10, struct.pack('<Iii', 4, 8, 3))
        frames, _ = self.simulate(actions)
        for index, (_, status) in enumerate(cases):
            values, done = self.completion(frames, index * 2 + 2)
            self.assertEqual((values, done[0]), ([], status))
        values, done = self.completion(frames, 9)
        self.assertEqual((values, done[:2]), ([], (7, 3)))
        values, done = self.completion(frames, 10)
        self.assertEqual((values, done[:2]), ([24], (0, 4)))



class NativeSubtractionSystemTests(NativeSystemCase):
    def test_subtraction_operand_order_boundaries_overflow_and_repeated_calls(self):
        minimum, maximum = -(1 << 31), (1 << 31) - 1
        pairs = [(20, 22), (22, 20), (-7, 12), (7, -12), (0, 0), (-7, -12),
                 (minimum, 0), (maximum, 0), (minimum, minimum), (maximum, maximum),
                 (-1, maximum), (-1, minimum), (0, minimum), (minimum, 1),
                 (maximum, -1), (minimum, maximum), (maximum, minimum), (8, 3)]
        rng = random.Random(4410)
        pairs += [(rng.randrange(minimum, maximum+1), rng.randrange(minimum, maximum+1))
                  for _ in range(40)]
        for expression in ('a-b', 'b-a'):
            with self.subTest(expression=expression):
                source = f'def subtract(a,b): return {expression}'
                namespace = {}
                exec(source, namespace)
                function = namespace['subtract']
                actions = self.command(UPLOAD, 1, compile_function(source, 'subtract').to_bytes())
                for seq, (a, b) in enumerate(pairs, 2):
                    actions += self.command(RUN, seq, struct.pack('<Iii', 100, a, b))
                frames, _ = self.simulate(actions)
                self.reply(frames, 1, UPLOAD)
                for seq, (a, b) in enumerate(pairs, 2):
                    expected = function(a, b)
                    self.reply(frames, seq, RUN)
                    values, done = self.completion(frames, seq)
                    if minimum <= expected <= maximum:
                        self.assertEqual((values, done[:2]), ([expected], (0, 4)), (expression, a, b))
                    else:
                        self.assertEqual((values, done[:2]), ([], (1, 3)), (expression, a, b))

    def test_subtraction_nested_calls_preserve_operands_and_overflow_recovery(self):
        source = ('def subtract(a,b): return a-b\n'
                  'def middle(a,b): return -subtract(b,a)\n'
                  'def entry(a,b): return a + middle(a,b) - b\n')
        namespace = {}
        exec(source, namespace)
        bundle = compile_module(source)
        self.assertEqual([f.code for f in bundle.functions],
                         [namespace[name].__code__.co_code for name in ('subtract', 'middle', 'entry')])
        pairs = [(8, 3), (-7, 12), (0, 0), (-1000, -22)]
        actions = self.command(UPLOAD, 1, bundle.to_bytes())
        for seq, (a, b) in enumerate(pairs, 2):
            actions += self.command(RUN, seq, struct.pack('<Iii', 100, a, b))
        actions += self.command(RUN, 6, struct.pack('<Iii', 100, -(1 << 31), 1))
        actions += self.command(RUN, 7, struct.pack('<Iii', 100, 8, 3))
        frames, _ = self.simulate(actions)
        for seq, (a, b) in enumerate(pairs, 2):
            values, done = self.completion(frames, seq)
            self.assertEqual((values, done[0]), ([namespace['entry'](a, b)], 0))
        values, done = self.completion(frames, 6)
        self.assertEqual((values, done[0]), ([], 1))
        self.assertEqual(self.completion(frames, 7)[0], [10])

    def test_device_validates_subtraction_modes_stack_tags_and_code_bounds(self):
        image = compile_function('def subtract(a,b): return a-b', 'subtract')
        cases = []
        for mode in (1, 18, 23, 255):
            code = bytearray(image.code)
            code[5] = mode
            raw = struct.pack('<4sII', b'CP14', VERSION_WORD, len(code))
            cases.append((raw + code + bytes(-len(code) % 8), 2))
        for code, status in ((bytes([128, 0, 44, 10, 35, 0]), 4),
                             (bytes([128, 0, 87, 1, 44, 10, 35, 0]), 3)):
            raw = struct.pack('<4sII', b'CP14', VERSION_WORD, len(code))
            cases.append((raw + code + bytes(-len(code) % 8), status))
        bundle = compile_module('def subtract(a,b): return a-b\ndef entry(a,b): return subtract(a,b)')
        raw = bytearray(bundle.to_bytes())
        entry_start = 12 + struct.unpack_from('<H', raw, 28)[0]
        # LOAD_GLOBAL leaves FUNCTION/NULL on top; subtraction must reject them.
        raw[entry_start + 12:entry_start + 14] = bytes([44, 10])
        cases.append((raw, 2))
        actions = []
        for index, (raw, _) in enumerate(cases):
            actions += self.command(UPLOAD, index * 2 + 1, raw)
            actions += self.command(RUN, index * 2 + 2, struct.pack('<Iii', 100, 8, 3))
        seq = len(cases) * 2 + 1
        actions += self.command(RESET, seq)
        actions += self.command(UPLOAD, seq + 1, image.to_bytes())
        actions += self.command(RUN, seq + 2, struct.pack('<Iii', 3, 8, 3))
        actions += self.command(RUN, seq + 3, struct.pack('<Iii', 100, 8, 3))
        frames, _ = self.simulate(actions)
        for index, (_, status) in enumerate(cases):
            values, done = self.completion(frames, index * 2 + 2)
            self.assertEqual((values, done[0]), ([], status))
        values, done = self.completion(frames, seq + 2)
        self.assertEqual((values, done[:2]), ([], (7, 3)))
        values, done = self.completion(frames, seq + 3)
        self.assertEqual((values, done[:2]), ([5], (0, 4)))



class NativeNegationSystemTests(NativeSystemCase):
    def test_unary_negation_repeated_calls_boundaries_and_overflow(self):
        for expression, slot in (('-a', 0), ('-b', 1), ('-(-a)', 0)):
            with self.subTest(expression=expression):
                source = f'def negate(a,b): return {expression}'
                namespace = {}
                exec(source, namespace)
                function = namespace['negate']
                count = len(list(dis.get_instructions(function)))
                values = [0, 1, -1, (1 << 31) - 1, -(1 << 31), -7, 12]
                rng = random.Random(41)
                values += [rng.randrange(-(1 << 31) + 1, 1 << 31) for _ in range(20)]
                pairs = [(value, 19) if slot == 0 else (19, value) for value in values]
                actions = self.command(UPLOAD, 1, compile_function(source, 'negate').to_bytes())
                for seq, (a, b) in enumerate(pairs, 2):
                    actions += self.command(RUN, seq, struct.pack('<Iii', 100, a, b))
                frames, _ = self.simulate(actions)
                self.reply(frames, 1, UPLOAD)
                for seq, (a, b) in enumerate(pairs, 2):
                    self.check_negation_run(frames, seq, (a,b), slot, function, count)

    def check_negation_run(self, frames, seq, pair, slot, function, count):
        self.reply(frames, seq, RUN)
        outputs, done = self.completion(frames, seq)
        if pair[slot] == -(1 << 31):
            # Double negation still overflows on the first negation.
            self.assertEqual((outputs, done[:2]), ([], (1, 3)))
        else:
            self.assertEqual((outputs, done[:2]), ([function(*pair)], (0, count)))

    def test_unary_negation_in_nested_calls_preserves_caller_state(self):
        source = ('def negate(a,b): return -a\n'
                  'def entry(a,b): return a + -negate(b,a) + b\n')
        namespace = {}
        exec(source, namespace)
        bundle = compile_module(source)
        self.assertEqual([f.code for f in bundle.functions],
                         [namespace[name].__code__.co_code for name in ('negate', 'entry')])
        pairs = [(8, 3), (-7, 12), (0, -100), ((1 << 31) - 1, 0), (-(1 << 31), 0)]
        actions = self.command(UPLOAD, 1, bundle.to_bytes())
        for seq, (a, b) in enumerate(pairs, 2):
            actions += self.command(RUN, seq, struct.pack('<Iii', 100, a, b))
        actions += self.command(RUN, 7, struct.pack('<Iii', 100, 0, -(1 << 31)))
        actions += self.command(RUN, 8, struct.pack('<Iii', 100, 8, 3))
        frames, _ = self.simulate(actions)
        for seq, (a, b) in enumerate(pairs, 2):
            outputs, done = self.completion(frames, seq)
            self.assertEqual((outputs, done[0]), ([namespace['entry'](a, b)], 0))
        self.assertEqual(self.completion(frames, 7)[0], [])
        self.assertEqual(self.completion(frames, 7)[1][0], 1)
        self.assertEqual(self.completion(frames, 8)[0], [14])

    def test_device_rejects_invalid_negation_and_recovers(self):
        cases = []
        for code, status in (
                (bytes([128, 0, 41, 0, 35, 0]), 4),
                (bytes([128, 0, 86, 0, 41, 1, 35, 0]), 2),
                (bytes([128, 0, 86, 0, 41, 0]), 3)):
            raw = struct.pack('<4sII', b'CP14', VERSION_WORD, len(code))
            cases.append((raw + code + bytes(-len(code) % 8), status))
        bundle = compile_module('def negate(a,b): return -a\ndef entry(a,b): return negate(a,b)')
        raw = bytearray(bundle.to_bytes())
        entry_start = 12 + struct.unpack_from('<H', raw, 28)[0]
        # Replace the argument loads with negation of LOAD_GLOBAL's NULL tag.
        raw[entry_start + 12:entry_start + 14] = bytes([41, 0])
        cases.append((raw, 2))
        actions = []
        for index, (image, _) in enumerate(cases):
            actions += self.command(UPLOAD, index * 2 + 1, image)
            actions += self.command(RUN, index * 2 + 2, struct.pack('<Iii', 100, 8, 3))
        actions += self.command(RESET, 9)
        actions += self.command(UPLOAD, 10, compile_function('def negate(a,b): return -a', 'negate').to_bytes())
        actions += self.command(RUN, 11, struct.pack('<Iii', 2, 8, 3))
        actions += self.command(RUN, 12, struct.pack('<Iii', 100, 8, 3))
        frames, _ = self.simulate(actions)
        for index, (_, status) in enumerate(cases):
            outputs, done = self.completion(frames, index * 2 + 2)
            self.assertEqual((outputs, done[0]), ([], status))
        self.assertEqual(self.completion(frames, 11)[1][:2], (7, 2))
        outputs, done = self.completion(frames, 12)
        self.assertEqual((outputs, done[:2]), ([-8], (0, 4)))

    def test_negation_at_maximum_code_and_stack_capacity(self):
        maximum_code = bytes([128, 0]) + bytes([27, 0]) * 124 + bytes([86, 1, 41, 0, 35, 0])
        self.assertEqual(len(maximum_code), 256)
        # Four stack entries before negation: a, b, a, b -> a, b, a, -b.
        full_stack = (bytes([128, 0, 87, 1, 87, 1, 41, 0]) +
                      (bytes([44, 0]) + bytes(10)) * 3 + bytes([35, 0]))
        actions = []
        for index, code in enumerate((maximum_code, full_stack)):
            actions += self.command(UPLOAD, index * 2 + 1, CPythonImage(code).to_bytes())
            actions += self.command(RUN, index * 2 + 2, struct.pack('<Iii', 200, 8, 3))
        frames, _ = self.simulate(actions)
        for seq, expected, count in ((2, -3, 128), (4, 16, 8)):
            outputs, done = self.completion(frames, seq)
            self.assertEqual((outputs, done[:2]), ([expected], (0, count)))


class NativeIntrinsicSystemTests(NativeSystemCase):
    def test_unary_positive_identity_repeated_calls_and_boundaries(self):
        source = 'def add(a,b): return +a'
        namespace = {}; exec(source, namespace)
        function = namespace['add']
        count = len(list(dis.get_instructions(function)))
        values = [0, 1, -1, (1 << 31) - 1, -(1 << 31), -7, 12]
        rng = random.Random(41)
        values += [rng.randrange(-(1 << 31) + 1, 1 << 31) for _ in range(20)]
        pairs = [(value, 19) for value in values]
        actions = self.command(UPLOAD, 1, compile_function(source, 'add').to_bytes())
        for seq, (a, b) in enumerate(pairs, 2):
            actions += self.command(RUN, seq, struct.pack('<Iii', 100, a, b))
        frames, _ = self.simulate(actions)
        self.reply(frames, 1, UPLOAD)
        for seq, (a, b) in enumerate(pairs, 2):
            self.reply(frames, seq, RUN)
            values_out, done = self.completion(frames, seq)
            self.assertEqual((values_out, done[:2]), ([function(a, b)], (0, count)), (a, b))

    def test_device_rejects_intrinsic_selectors_and_recovers(self):
        cases = []
        for code, status in (
                # Selector 0 is invalid.
                (bytes([128, 0, 86, 0, 53, 0, 35, 0]), 2),
                # Selectors above the defined range are unknown.
                (bytes([128, 0, 86, 0, 53, 12, 35, 0]), 2),
                (bytes([128, 0, 86, 0, 53, 255, 35, 0]), 2),
                # In-range but unimplemented selectors are unsupported.
                (bytes([128, 0, 86, 0, 53, 1, 35, 0]), 2),
                # One integer input is required.
                (bytes([128, 0, 53, 5, 35, 0]), 4),
                # LOAD_GLOBAL leaves FUNCTION/NULL; the intrinsic needs an int.
                (bytes([128, 0, 92, 1]) + bytes(8) + bytes([53, 5, 35, 0]), 2),
        ):
            raw = struct.pack('<4sII', b'CP14', VERSION_WORD, len(code))
            cases.append((raw + code + bytes(-len(code) % 8), status))
        actions = []
        for index, (raw, _) in enumerate(cases):
            actions += self.command(UPLOAD, index * 2 + 1, raw)
            actions += self.command(RUN, index * 2 + 2, struct.pack('<Iii', 100, 8, 3))
        seq = len(cases) * 2 + 1
        actions += self.command(RESET, seq)
        actions += self.command(UPLOAD, seq + 1, compile_function('def add(a,b): return +a').to_bytes())
        actions += self.command(RUN, seq + 2, struct.pack('<Iii', 100, 8, 3))
        frames, _ = self.simulate(actions)
        for index, (_, status) in enumerate(cases):
            values, done = self.completion(frames, index * 2 + 2)
            self.assertEqual((values, done[0]), ([], status), index)
        values, done = self.completion(frames, seq + 2)
        self.assertEqual((values, done[:2]), ([8], (0, 4)))


class NativeIntrinsic2SystemTests(NativeSystemCase):
    def test_device_rejects_every_intrinsic2_selector_and_recovers(self):
        cases = []
        for code, status in (
                # Selector 0 is invalid (two integer inputs present).
                (bytes([128, 0, 86, 0, 86, 1, 54, 0, 35, 0]), 2),
                # Selectors above the defined range are unknown.
                (bytes([128, 0, 86, 0, 86, 1, 54, 6, 35, 0]), 2),
                (bytes([128, 0, 86, 0, 86, 1, 54, 255, 35, 0]), 2),
                # Every defined selector is unsupported in the integer subset.
                (bytes([128, 0, 86, 0, 86, 1, 54, 1, 35, 0]), 2),
                (bytes([128, 0, 86, 0, 86, 1, 54, 5, 35, 0]), 2),
                # Zero or one integer input: stack underflow.
                (bytes([128, 0, 54, 5, 35, 0]), 4),
                (bytes([128, 0, 86, 0, 54, 5, 35, 0]), 4),
                # LOAD_GLOBAL leaves FUNCTION/NULL; the intrinsic needs ints.
                (bytes([128, 0, 92, 1]) + bytes(8) + bytes([54, 5, 35, 0]), 2),
        ):
            raw = struct.pack('<4sII', b'CP14', VERSION_WORD, len(code))
            cases.append((raw + code + bytes(-len(code) % 8), status))
        actions = []
        for index, (raw, _) in enumerate(cases):
            actions += self.command(UPLOAD, index * 2 + 1, raw)
            actions += self.command(RUN, index * 2 + 2, struct.pack('<Iii', 100, 8, 3))
        seq = len(cases) * 2 + 1
        actions += self.command(RESET, seq)
        actions += self.command(UPLOAD, seq + 1, compile_function('def add(a,b): return +a').to_bytes())
        actions += self.command(RUN, seq + 2, struct.pack('<Iii', 100, 8, 3))
        frames, _ = self.simulate(actions)
        for index, (_, status) in enumerate(cases):
            values, done = self.completion(frames, index * 2 + 2)
            self.assertEqual((values, done[0]), ([], status), index)
        values, done = self.completion(frames, seq + 2)
        self.assertEqual((values, done[:2]), ([8], (0, 4)))


class NativeCallSystemTests(NativeSystemCase):
    def test_real_call_repeated_arguments_one_upload(self):
        bundle=compile_function(CALL_SOURCE,'entry')
        pairs=[(20,22),(-7,12),(125,126),(-(1<<31),0),((1<<31)-1,0),(0,0)]
        rng=random.Random(523144)
        pairs += [(rng.randrange(-10000,10000),rng.randrange(-10000,10000)) for _ in range(20)]
        actions=self.command(UPLOAD,1,bundle.to_bytes())
        for seq,(a,b) in enumerate(pairs,2):
            actions+=self.command(RUN,seq,struct.pack('<Iii',1000,a,b))
        frames,_=self.simulate(actions)
        for seq,(a,b) in enumerate(pairs,2):
            self.reply(frames,seq,RUN)
            values,done=self.completion(frames,seq)
            self.assertEqual(values,[a+b])
            self.assertEqual(done[:2],(0,9))

    def test_nested_calls_preserve_caller_operands_and_argument_order(self):
        source='''
def first(a,b): return a
def second(a,b): return b
def add(a,b): return a+b
def entry(a,b): return a + add(first(b,a),second(a,b)) + b
'''
        namespace={};exec(source,namespace)
        bundle=compile_module(source)
        actions=self.command(UPLOAD,1,bundle.to_bytes())
        pairs=[(8,3),(-7,12),(125,126)]
        for seq,(a,b) in enumerate(pairs,2):
            actions+=self.command(RUN,seq,struct.pack('<Iii',1000,a,b))
        frames,_=self.simulate(actions)
        for seq,(a,b) in enumerate(pairs,2):
            values,done=self.completion(frames,seq)
            self.assertEqual(values,[namespace['entry'](a,b)])
            self.assertEqual(done[0],0)

    def test_four_active_frames_return_correctly(self):
        source='''
def bottom(a,b): return a+b
def third(a,b): return bottom(b,a)+a
def second(a,b): return third(a,b)+b
def entry(a,b): return second(a,b)+a
'''
        namespace={};exec(source,namespace)
        actions=self.command(UPLOAD,1,compile_module(source).to_bytes())
        actions+=self.command(RUN,2,struct.pack('<Iii',1000,8,3))
        frames,_=self.simulate(actions)
        values,done=self.completion(frames,2)
        self.assertEqual(values,[namespace['entry'](8,3)])
        self.assertEqual(done[0],0)

    def test_recursive_frame_overflow_budget_overflow_and_recovery(self):
        recursive=compile_module('def entry(a,b): return entry(a,b)')
        actions=self.command(UPLOAD,1,recursive.to_bytes())
        actions+=self.command(RUN,2,struct.pack('<Iii',1000,1,2))
        actions+=self.command(RUN,3,struct.pack('<Iii',4,1,2))
        actions+=self.command(RESET,4)
        actions+=self.command(UPLOAD,5,compile_module(CALL_SOURCE).to_bytes())
        actions+=self.command(RUN,6,struct.pack('<Iii',1000,(1<<31)-1,1))
        actions+=self.command(RUN,7,struct.pack('<Iii',1000,20,22))
        frames,_=self.simulate(actions)
        for seq,status in [(2,5),(3,7),(6,1)]:
            values,done=self.completion(frames,seq)
            self.assertEqual((values,done[0]),([],status))
        self.assertEqual(self.completion(frames,7)[0],[42])

    def test_device_validates_bundle_bounds_before_fetch_and_call(self):
        image=compile_module(CALL_SOURCE).to_bytes()
        cases=[]
        for index,value in [(12,5),(13,4),(14,1),(15,16),(16,1),(20,0),(22,255)]:
            raw=bytearray(image);raw[index]=value;cases.append(raw)
        actions=[]
        for index,raw in enumerate(cases):
            actions+=self.command(UPLOAD,index*2+1,raw)
            actions+=self.command(RUN,index*2+2,struct.pack('<Iii',1000,20,22))
        frames,_=self.simulate(actions)
        for index in range(len(cases)):
            values,done=self.completion(frames,index*2+2)
            self.assertEqual(values,[])
            self.assertEqual(done[0],8)

    def test_device_rejects_unsupported_call_forms_and_global_targets(self):
        image=compile_module(CALL_SOURCE).to_bytes()
        entry_start=12+struct.unpack_from('<H',image,28)[0]
        cases=[]
        for offset,value,status in [(entry_start+15,1,2),(entry_start+3,0,2),(32,7,3)]:
            raw=bytearray(image);raw[offset]=value;cases.append((raw,status))
        actions=[]
        for index,(raw,_) in enumerate(cases):
            actions+=self.command(UPLOAD,index*2+1,raw)
            actions+=self.command(RUN,index*2+2,struct.pack('<Iii',1000,20,22))
        frames,_=self.simulate(actions)
        for index,(_,status) in enumerate(cases):
            values,done=self.completion(frames,index*2+2)
            self.assertEqual((values,done[0]),([],status))

    def test_bundle_and_single_function_images_replace_each_other(self):
        actions=[]
        for index,image in enumerate([compile_module(CALL_SOURCE),compile_function(SOURCE),compile_module(CALL_SOURCE)]):
            actions+=self.command(UPLOAD,index*2+1,image.to_bytes())
            actions+=self.command(RUN,index*2+2,struct.pack('<Iii',1000,20,22))
        frames,_=self.simulate(actions)
        for index in range(3):
            values,done=self.completion(frames,index*2+2)
            self.assertEqual(values,[42])
            self.assertEqual(done[:2],(0,4 if index==1 else 9))



class NativeExecutionSystemTests(NativeSystemCase):
    def test_many_runtime_arguments_one_unchanged_upload(self):
        image=compile_function(SOURCE)
        pairs=[(20,22),(-7,12),(0,0),(125,126),(-(1<<31),0),((1<<31)-1,0),(-100,-200)]
        rng=random.Random(3144)
        pairs += [(rng.randrange(-1000000,1000000),rng.randrange(-1000000,1000000)) for _ in range(30)]
        actions=self.command(UPLOAD,1,image.to_bytes())
        for seq,(a,b) in enumerate(pairs,2):
            actions+=self.command(RUN,seq,struct.pack('<Iii',100,a,b))
        frames,_=self.simulate(actions)
        self.reply(frames,1,UPLOAD)
        for seq,(a,b) in enumerate(pairs,2):
            self.reply(frames,seq,RUN)
            outputs,done=self.completion(frames,seq)
            self.assertEqual(outputs,[a+b],(a,b))
            self.assertEqual(done[:2],(0,4))

    def test_decoder_executes_locals_not_a_hardwired_adder(self):
        actions=[]
        functions=[('return a',8),('return b',3),('return a+a',16),('return b+b',6),('return (a+b)+a',19)]
        for seq,(body,_) in enumerate(functions):
            image=compile_function(f'def add(a,b): {body}')
            actions+=self.command(UPLOAD,seq*2+1,image.to_bytes())
            actions+=self.command(RUN,seq*2+2,struct.pack('<Iii',100,8,3))
        frames,_=self.simulate(actions)
        for seq,(_,expected) in enumerate(functions):
            self.assertEqual(self.completion(frames,seq*2+2)[0],[expected])

    def test_overflow_budget_and_rerun_recovery(self):
        actions=self.command(UPLOAD,1,compile_function(SOURCE).to_bytes())
        cases=[((1<<31)-1,1,100,1,3),(-(1<<31),-1,100,1,3),(1,2,0,7,0),(1,2,3,7,3),(1,2,100,0,4)]
        for seq,(a,b,budget,_,_) in enumerate(cases,2):
            actions+=self.command(RUN,seq,struct.pack('<Iii',budget,a,b))
        frames,_=self.simulate(actions)
        for seq,(_,_,_,status,count) in enumerate(cases,2):
            outputs,done=self.completion(frames,seq)
            self.assertEqual(done[:2],(status,count))
            self.assertEqual(outputs,[3] if status==0 else [])

    def test_bad_native_opcode_and_stack_rejected_on_device(self):
        # Bypass host validation to exercise the hardware's own fault paths.
        codes=[(bytes([128,0,44,1,35,0]),2),
               (bytes([128,0,35,0]),4),
               (bytes([128,0,86,2,35,0]),3),
               (bytes([128,0,0,0,35,0]),2),
               (bytes([128,0,87,1,44,0,35,0]),3)]
        actions=[]
        for index,(code,_) in enumerate(codes):
            image=struct.pack('<4sII',b'CP14',VERSION_WORD,len(code))+code+bytes(-len(code)%8)
            actions+=self.command(UPLOAD,index*2+1,image)
            actions+=self.command(RUN,index*2+2,struct.pack('<Iii',100,1,2))
        frames,_=self.simulate(actions)
        for index,(_,status) in enumerate(codes):
            values,done=self.completion(frames,index*2+2)
            self.assertEqual(values,[])
            self.assertEqual(done[0],status)



class NativeLoaderSystemTests(NativeSystemCase):
    def test_native_format_and_run_length_required(self):
        from fpga_python.compiler import compile_source
        actions=self.command(UPLOAD,1,compile_source('print(42)').to_bytes())
        actions+=self.command(RUN,2,struct.pack('<Iii',100,20,22))
        actions+=self.command(UPLOAD,3,compile_function(SOURCE).to_bytes())
        actions+=self.command(RUN,4,struct.pack('<I',100))
        actions+=self.command(RESET,5)
        actions+=self.command(RUN,6,struct.pack('<Iii',100,20,22))
        frames,_=self.simulate(actions)
        for seq,command,status in [(1,UPLOAD,8),(2,RUN,7),(3,UPLOAD,0),(4,RUN,4),(5,RESET,0),(6,RUN,7)]:
            self.reply(frames,seq,command,status)

    def test_native_corruption_and_partial_upload_disable_old_code(self):
        image=compile_function(SOURCE).to_bytes()
        corrupt=bytearray(encode_frame(Frame(UPLOAD,2,image)));corrupt[7]^=1
        for raw,expected in [(bytes(corrupt),5),(encode_frame(Frame(UPLOAD,2,image))[:20],9)]:
            actions=self.command(UPLOAD,1,image)
            actions += [('send',raw),('wait',2000)]
            actions += self.command(RUN,3,struct.pack('<Iii',100,20,22))
            frames,result=self.simulate(actions)
            self.reply(frames,2,UPLOAD,expected)
            self.reply(frames,3,RUN,7)
            self.assertEqual(result['image_valid'],0)

    def test_native_reset_aborts_return_under_backpressure(self):
        for image in [compile_function(SOURCE).to_bytes(),compile_module(CALL_SOURCE).to_bytes(),
                      compile_function('def add(a,b): return -a').to_bytes(),
                      compile_function('def add(a,b): return a-b').to_bytes(),
                      compile_function('def add(a,b): return a*b').to_bytes()]:
            with self.subTest(magic=image[:4]):
                actions=self.command(UPLOAD,1,image)
                actions += [('ready',0)] + self.command(RUN,2,struct.pack('<Iii',100,20,22))
                actions += self.command(RESET,3) + [('assert_idle',0),('ready',1),('wait',2000)]
                actions += self.command(RUN,4,struct.pack('<Iii',100,20,22))
                frames,result=self.simulate(actions)
                self.reply(frames,3,RESET)
                self.reply(frames,4,RUN,7)
                self.assertFalse(any(f.kind==OUTPUT for f in frames))
                self.assertEqual(result['busy'],0)

    def test_maximum_code_and_shorter_replacement(self):
        # Last native instruction lives in the last memory line; fill the
        # intervening bytes with genuine CPython NOP code units.
        code=bytes([128,0])+bytes([27,0])*125+bytes([86,1,35,0])
        self.assertEqual(len(code),256)
        image=CPythonImage(code).to_bytes()
        actions=self.command(UPLOAD,1,image)
        actions+=self.command(RUN,2,struct.pack('<Iii',200,8,126))
        actions+=self.command(UPLOAD,3,compile_function(SOURCE).to_bytes())
        actions+=self.command(RUN,4,struct.pack('<Iii',100,20,22))
        frames,_=self.simulate(actions)
        self.assertEqual(self.completion(frames,2)[0],[126])
        self.assertEqual(self.completion(frames,4)[0],[42])



@unittest.skipUnless(shutil.which('iverilog') and shutil.which('vvp'), 'requires Icarus Verilog')
class NativeBoardCase(unittest.TestCase):
    def check_uart(self,commands,expected,counts):
        bench='''
`timescale 1ns/1ps
module native_board_test;
reg clk=0, button=1, rx=1;
wire tx; wire [3:0] led;
wire [7:0] received; wire valid, framing_error;
always #5 clk=~clk;
atlys_cpython #(1843200,115200) dut(clk,button,rx,tx,led);
defparam dut.conditioning.DEBOUNCE_TICKS=8;
uart_rx #(1843200,115200) monitor(clk,button,tx,received,valid,framing_error);
always @(posedge clk) begin
 if(valid) $display("BYTE %02x",received);
 if(framing_error) $fatal(1,"UART framing error");
end
task send;
 input [7:0] data; integer b;
 begin
  rx=0; repeat(16) @(negedge clk);
  for(b=0;b<8;b=b+1) begin rx=data[b];repeat(16) @(negedge clk);end
  rx=1;repeat(16) @(negedge clk);
 end
endtask
initial begin
 repeat(12) @(negedge clk);button=0;repeat(20) @(negedge clk);
 STIMULUS
 repeat(20000) @(negedge clk);
 if(led!==4'b0101) $fatal(1,"unexpected LEDs %b",led);
 $finish;
end
endmodule
'''.replace('STIMULUS', _uart_stimulus(commands))
        sources=['boards/atlys/atlys_cpython.v','boards/atlys/reset_conditioner.v',
                 'rtl/uart_rx.v','rtl/uart_tx.v','rtl/serial_loader.v',
                 'rtl/cpython_vm.v','rtl/heap.v','rtl/cpython_system.v']
        with tempfile.TemporaryDirectory() as directory:
            testbench=Path(directory)/'test.v';testbench.write_text(bench)
            executable=Path(directory)/'sim'
            subprocess.run(['iverilog','-g2001','-Wall','-s','native_board_test','-o',str(executable),
                            str(testbench),*(str(ROOT/name) for name in sources)],
                           capture_output=True,text=True,check=True)
            result=subprocess.run(['vvp',str(executable)],capture_output=True,text=True,check=True,timeout=30)
        data = _uart_bytes(result.stdout)
        decoder=Decoder();frames=decoder.feed(data)
        self.assertEqual(decoder.errors,0)
        self.assertEqual([struct.unpack('<i',f.payload)[0] for f in frames if f.kind==OUTPUT],expected)
        completed=[struct.unpack('<BQQ',f.payload)[:2] for f in frames if f.kind==DONE]
        self.assertEqual(completed,[(0,count) for count in counts])



class NativeStackBoardTests(NativeBoardCase):
    def test_stack_faults_are_atomic_and_reset_aborts_stack_operations(self):
        cases=[(59,0,3,0,0,3),(117,1,3,0,0,3),(59,4,3,0,0,4),
               (117,255,3,0,0,4),(59,4,4,0,0,5),
               (59,1,3,0,5,2),(117,2,3,5,0,2),(117,2,3,0,5,2)]
        checks=[]
        for opcode,arg,depth,left_tag,right_tag,status in cases:
            line=int.from_bytes(bytes([128,0,89,1,89,1,opcode,arg]),'little')
            checks.append(f"""
 reset=1;@(negedge clk);reset=0;
 load_we=1;load_opcode=32'h{line & 0xffffffff:08x};load_operand=32'h{line >> 32:08x};
 @(negedge clk);load_we=0;start=1;@(negedge clk);start=0;
 wait(dut.state==dut.DECODE && pc==6);@(negedge clk);
 dut.sp=4'd{depth};dut.stack_type[1]=3'd{left_tag};
 dut.stack_type[2]=3'd{right_tag};dut.right_type=3'd{right_tag};
 wait(done);@(negedge clk);
 if(status!=4'd{status} || out_valid || dut.locals0!=8 || dut.locals1!=3 ||
    dut.sp!=4'd{depth} || dut.stack[0]!=8 || dut.stack[1]!=3 ||
    dut.stack[2]!=8 || dut.stack[3]!=3 || dut.stack_type[0]!=0 ||
    dut.stack_type[1]!=3'd{left_tag} || dut.stack_type[2]!=3'd{right_tag} || dut.stack_type[3]!=0)
  $fatal(1,"stack fault changed state: opcode {opcode}, depth {arg}");
""")
        for opcode in (59,117):
            for state in ('DECODE','EXECUTE'):
                # [a,b], then COPY/SWAP 2: reset must cancel its pending write.
                line=int.from_bytes(bytes([128,0,89,1,opcode,2,35,0]),'little')
                checks.append(f"""
 reset=1;@(negedge clk);reset=0;
 load_we=1;load_opcode=32'h{line & 0xffffffff:08x};load_operand=32'h{line >> 32:08x};
 @(negedge clk);load_we=0;start=1;@(negedge clk);start=0;
 wait(dut.state==dut.{state} && pc==4);@(negedge clk);
 reset=1;@(negedge clk);reset=0;
 if(busy || done || out_valid || dut.sp!=0 || instructions!=0 ||
    dut.stack[0]!=8 || dut.stack[1]!=3)
  $fatal(1,"reset failed to cancel {opcode} in {state}");
""")
        bench='''
`timescale 1ns/1ps
module stack_fault_test;
reg clk=0,reset=1,start=0,load_we=0;
reg [31:0] load_opcode=0,load_operand=0;
reg constant_load_we=0;reg [7:0] constant_load_addr=0;reg [31:0] constant_load_value=0;
reg constants_valid=0;reg constant_map_clear=0;
wire out_valid,busy,done;wire signed [31:0] out_data;
wire [3:0] status;wire [31:0] instructions,cycles;wire [8:0] pc;
always #5 clk=~clk;
cpython_vm dut(clk,reset,start,load_we,8'd0,load_opcode,load_operand,
 9'd8,32'd100,1'b0,32'd8,32'd3,1'b1,out_valid,out_data,busy,done,status,instructions,cycles,pc,
 constant_load_we,constant_load_addr,constant_load_value,
 constants_valid,constant_map_clear);
initial begin
 repeat(3) @(negedge clk);
 CHECKS
 $finish;
end
initial begin #100000; $fatal(1,"stack checks timed out");end
endmodule
'''.replace('CHECKS','\n'.join(checks))
        with tempfile.TemporaryDirectory() as directory:
            testbench=Path(directory)/'test.v';testbench.write_text(bench)
            executable=Path(directory)/'sim'
            subprocess.run(['iverilog','-g2001','-Wall','-s','stack_fault_test','-o',str(executable),
                            str(testbench),str(ROOT/'rtl/cpython_vm.v')],
                           capture_output=True,text=True,check=True)
            result=subprocess.run(['vvp',str(executable)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_copy_swap_preserve_bool_none_tags(self):
        # BOOL (3) and NONE (4) are valid value tags: COPY/SWAP must not reject
        # them as INVALID_OPCODE and must preserve the copied/swapped entry's
        # value and tag. The 8-byte image runs off its end after COPY/SWAP, so
        # finishing with a status other than INVALID_OPCODE plus a preserved tag
        # demonstrates the distinction (True/1/None/call-NULL tags stay distinct;
        # integer arithmetic, covered separately, still rejects non-INTEGER tags).
        cases = [
            # opcode, arg, depth, source_tag, source_index, target_index, target_tag
            (59, 1, 3, 3, 2, 3, 3),   # COPY 1: stack[-1] BOOL tag -> stack[3] BOOL tag
            (59, 1, 3, 4, 2, 3, 4),   # COPY 1: stack[-1] NONE tag -> stack[3] NONE tag
            (117, 2, 3, 3, 1, 2, 3),  # SWAP 2: stack[-2] BOOL tag -> stack[-1] BOOL tag
            (117, 2, 3, 4, 1, 2, 4),  # SWAP 2: stack[-2] NONE tag -> stack[-1] NONE tag
        ]
        checks = []
        for opcode, arg, depth, source_tag, source_index, target_index, target_tag in cases:
            line = int.from_bytes(bytes([128, 0, 89, 1, 89, 1, opcode, arg]), 'little')
            checks.append(f"""
 reset=1;@(negedge clk);reset=0;
 load_we=1;load_opcode=32'h{line & 0xffffffff:08x};load_operand=32'h{line >> 32:08x};
 @(negedge clk);load_we=0;start=1;@(negedge clk);start=0;
 wait(dut.state==dut.DECODE && pc==6);@(negedge clk);
 dut.sp=4'd{depth};
 dut.stack[0]=32'd3; dut.stack[1]=32'd3; dut.stack[2]=32'd3; dut.stack[3]=32'd3;
 dut.stack_type[0]=3'd0; dut.stack_type[1]=3'd0; dut.stack_type[2]=3'd0; dut.stack_type[3]=3'd0;
 dut.stack_type[{source_index}]=3'd{source_tag};
 wait(done);@(negedge clk);
 if(dut.status==4'd2 || dut.out_valid || dut.locals0!=3 || dut.locals1!=3 ||
    dut.stack[{target_index}]!=32'd3 || dut.stack_type[{target_index}]!=3'd{target_tag})
  $fatal(1,"BOOL/NONE tag not preserved by opcode {opcode}, arg {arg}, source tag {source_tag}");
""")
        bench = '''
`timescale 1ns/1ps
module copy_swap_tag_test;
reg clk=0,reset=1,start=0,load_we=0;
reg [31:0] load_opcode=0,load_operand=0;
reg constant_load_we=0;reg [7:0] constant_load_addr=0;reg [31:0] constant_load_value=0;
reg constants_valid=0;reg constant_map_clear=0;
wire out_valid,busy,done;wire signed [31:0] out_data;
wire [3:0] status;wire [31:0] instructions,cycles;wire [8:0] pc;
always #5 clk=~clk;
cpython_vm dut(clk,reset,start,load_we,8'd0,load_opcode,load_operand,
 9'd8,32'd100,1'b0,32'd3,32'd3,1'b1,out_valid,out_data,busy,done,status,instructions,cycles,pc,
 constant_load_we,constant_load_addr,constant_load_value,
 constants_valid,constant_map_clear);
initial begin
 repeat(3) @(negedge clk);
 CHECKS
 $finish;
end
initial begin #100000; $fatal(1,"copy/swap tag test timed out");end
endmodule
'''.replace('CHECKS','\n'.join(checks))
        with tempfile.TemporaryDirectory() as directory:
            testbench=Path(directory)/'test.v';testbench.write_text(bench)
            executable=Path(directory)/'sim'
            subprocess.run(['iverilog','-g2001','-Wall','-s','copy_swap_tag_test','-o',str(executable),
                            str(testbench),str(ROOT/'rtl/cpython_vm.v')],
                           capture_output=True,text=True,check=True)
            result=subprocess.run(['vvp',str(executable)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_chained_assignment_and_tagged_stack_calls_through_uart_pins(self):
        image=compile_function('def add(a,b): a=b=a+b; return a+b').to_bytes()
        self.check_uart([(UPLOAD,image),(RUN,struct.pack('<Iii',100,8,3)),
                         (RUN,struct.pack('<Iii',100,-7,12))],[22,10],[8,8])
        bundle=tagged_stack_bundle(True).to_bytes()
        self.check_uart([(UPLOAD,bundle),(RUN,struct.pack('<Iii',100,8,3))],[2],[17])



class NativeLocalBoardTests(NativeBoardCase):
    def test_store_faults_leave_locals_and_stack_unchanged(self):
        cases = []
        for opcode in (112,113,114):
            cases += [(opcode, 2 if opcode == 112 else 32, 2, 0, 0, 3)]
            cases += [(opcode, 0, 0, 0, 0, 4)]
            cases += [(opcode, 0, 2, 0, tag, 2) for tag in (1,2)]
        cases += [(114,0,1,0,0,4), (114,0,2,1,0,2), (114,0,2,2,0,2)]
        checks = []
        for opcode, arg, depth, left_tag, right_tag, status in cases:
            line = int.from_bytes(bytes([128,0,89,1,opcode,arg,35,0]), 'little')
            checks.append(f"""
 reset=1;@(negedge clk);reset=0;
 load_we=1;load_opcode=32'h{line & 0xffffffff:08x};load_operand=32'h{line >> 32:08x};
 @(negedge clk);load_we=0;start=1;@(negedge clk);start=0;
 wait(dut.state==dut.DECODE && pc==4);@(negedge clk);
 dut.sp=4'd{depth};dut.right_type=3'd{right_tag};dut.left_type=3'd{left_tag};
 wait(done);@(negedge clk);
 if(status!=4'd{status} || out_valid || dut.locals0!=8 || dut.locals1!=3 ||
    dut.sp!=4'd{depth} || dut.stack[0]!=8 || dut.stack[1]!=3 ||
    dut.stack_type[0]!=0 || dut.stack_type[1]!=0)
  $fatal(1,"fault wrote local/stack state: opcode {opcode}, arg {arg}, depth {depth}, tags {left_tag}/{right_tag}");
""")
        bench = '''
`timescale 1ns/1ps
module store_fault_test;
reg clk=0, reset=1, start=0, load_we=0;
reg [31:0] load_opcode=0,load_operand=0;
reg constant_load_we=0;reg [7:0] constant_load_addr=0;reg [31:0] constant_load_value=0;
reg constants_valid=0;reg constant_map_clear=0;
wire out_valid,busy,done;wire signed [31:0] out_data;
wire [3:0] status;wire [31:0] instructions,cycles;wire [8:0] pc;
always #5 clk=~clk;
cpython_vm dut(clk,reset,start,load_we,8'd0,load_opcode,load_operand,
 9'd8,32'd100,1'b0,32'd8,32'd3,1'b1,out_valid,out_data,busy,done,status,instructions,cycles,pc,
 constant_load_we,constant_load_addr,constant_load_value,
 constants_valid,constant_map_clear);
initial begin
 repeat(3) @(negedge clk);
 CHECKS
 $finish;
end
initial begin #100000; $fatal(1,"store faults timed out");end
endmodule
'''.replace('CHECKS', '\n'.join(checks))
        with tempfile.TemporaryDirectory() as directory:
            testbench=Path(directory)/'test.v';testbench.write_text(bench)
            executable=Path(directory)/'sim'
            subprocess.run(['iverilog','-g2001','-Wall','-s','store_fault_test','-o',str(executable),
                            str(testbench),str(ROOT/'rtl/cpython_vm.v')],
                           capture_output=True,text=True,check=True)
            result=subprocess.run(['vvp',str(executable)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_local_init_state(self):
        # Arguments initialize both local slots on every run; stores mark their
        # slot initialized; faults leave initialized bits unchanged (atomicity);
        # reset clears them. local_init is probed directly through the RTL
        # local-state interface.
        cases = [
            # code, args, expected_status, expected_local_init
            (bytes([128, 0, 86, 0, 35, 0, 27, 0]), (8, 3), 0, 3),   # LOAD_FAST 0, RETURN -> HALT, both init
            (bytes([128, 0, 89, 1, 112, 0, 35, 0]), (8, 3), 0, 3),   # LOAD_PAIR, STORE_FAST 0, RETURN -> HALT
            (bytes([128, 0, 89, 1, 112, 1, 35, 0]), (8, 3), 0, 3),   # LOAD_PAIR, STORE_FAST 1, RETURN -> HALT
            (bytes([128, 0, 89, 1, 112, 255, 35, 0]), (8, 3), 3, 3), # STORE_FAST 255 -> INVALID_ADDRESS, init unchanged
            (bytes([128, 0, 86, 0, 113, 0, 35, 0]), (8, 3), 0, 3),   # LOAD_FAST 0, STORE_FAST_LOAD_FAST 0, RETURN -> HALT
        ]
        checks = []
        for index, (code, args, expected_status, expected_init) in enumerate(cases):
            line = int.from_bytes(code, 'little')
            checks.append(f"""
 reset=1;@(negedge clk);reset=0;
 load_we=1;load_opcode=32'h{line & 0xffffffff:08x};load_operand=32'h{line >> 32:08x};
 @(negedge clk);load_we=0;start=1;@(negedge clk);start=0;
 wait(done);@(negedge clk);
 if(status!=4'd{expected_status} || dut.local_init!=2'd{expected_init})
  $fatal(1,"local init mismatch: case {index}, status %d init %b", status, dut.local_init);
""")
        # Reset clears all initialized bits.
        checks.append("""
 reset=1;@(negedge clk);reset=0;
 if(dut.local_init!=2'b00)
  $fatal(1,"reset did not clear local init bits %b", dut.local_init);
""")
        bench = '''
`timescale 1ns/1ps
module local_init_test;
reg clk=0, reset=1, start=0, load_we=0;
reg [31:0] load_opcode=0,load_operand=0;
reg constant_load_we=0;reg [7:0] constant_load_addr=0;reg [31:0] constant_load_value=0;
reg constants_valid=0;reg constant_map_clear=0;
wire out_valid,busy,done;wire signed [31:0] out_data;
wire [3:0] status;wire [31:0] instructions,cycles;wire [8:0] pc;
always #5 clk=~clk;
cpython_vm dut(clk,reset,start,load_we,8'd0,load_opcode,load_operand,
 9'd8,32'd100,1'b0,32'd8,32'd3,1'b1,out_valid,out_data,busy,done,status,instructions,cycles,pc,
 constant_load_we,constant_load_addr,constant_load_value,
 constants_valid,constant_map_clear);
initial begin
 repeat(3) @(negedge clk);
 CHECKS
 $finish;
end
initial begin #100000; $fatal(1,"local init test timed out");end
endmodule
'''.replace('CHECKS', '\n'.join(checks))
        with tempfile.TemporaryDirectory() as directory:
            testbench=Path(directory)/'test.v';testbench.write_text(bench)
            executable=Path(directory)/'sim'
            subprocess.run(['iverilog','-g2001','-Wall','-s','local_init_test','-o',str(executable),
                            str(testbench),str(ROOT/'rtl/cpython_vm.v')],
                           capture_output=True,text=True,check=True)
            result=subprocess.run(['vvp',str(executable)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_local_stores_through_uart_pins(self):
        image = compile_function(STORE_SOURCES[2]).to_bytes()
        self.check_uart([(UPLOAD,image),(RUN,struct.pack('<Iii',100,8,3)),
                         (RUN,struct.pack('<Iii',100,-7,12))], [-5,19], [6,6])



class NativeArithmeticBoardTests(NativeBoardCase):
    def test_small_constants_through_uart_pins(self):
        image = compile_function('def add(a,b): return a+1').to_bytes()
        commands = [(UPLOAD, image), (RUN, struct.pack('<Iii', 100, 41, 0)),
                    (RUN, struct.pack('<Iii', 100, -1, 0))]
        self.check_uart(commands, [42, 0], [5, 5])

    def test_reset_during_multiplication_discards_partial_product(self):
        image = compile_function('def multiply(a,b): return a*b', 'multiply')
        padded = image.code + bytes(-len(image.code) % 8)
        loads = []
        for address in range(len(padded) // 8):
            low, high = struct.unpack_from('<II', padded, address * 8)
            loads.append(f"write_line(8'd{address},32'h{low:08x},32'h{high:08x});")
        bench = '''
`timescale 1ns/1ps
module multiply_reset_test;
reg clk=0, reset=1, start=0, load_we=0, out_ready=0;
reg [7:0] load_addr=0;
reg [31:0] load_opcode=0, load_operand=0;
reg constant_load_we=0; reg [7:0] constant_load_addr=0; reg [31:0] constant_load_value=0;
reg constants_valid=0; reg constant_map_clear=0;
reg signed [31:0] arg0=0, arg1=0;
wire out_valid, busy, done;
wire signed [31:0] out_data;
wire [3:0] status;
wire [31:0] instruction_count, cycle_count;
wire [8:0] pc;
integer delay_index;
always #5 clk=~clk;
cpython_vm dut(clk,reset,start,load_we,load_addr,load_opcode,load_operand,
               9'd18,32'd4,1'b0,arg0,arg1,out_ready,out_valid,out_data,
               busy,done,status,instruction_count,cycle_count,pc,
               constant_load_we,constant_load_addr,constant_load_value,
 constants_valid,constant_map_clear);
task write_line;
 input [7:0] address; input [31:0] low, high;
 begin
  load_addr=address;load_opcode=low;load_operand=high;load_we=1;
  @(negedge clk);load_we=0;
 end
endtask
task launch;
 input signed [31:0] a,b;
 begin arg0=a;arg1=b;start=1;@(negedge clk);start=0;end
endtask
initial begin
 repeat(3) @(negedge clk);reset=0;
 LOADS
 // Abort before the first step, in the middle, and before the final step.
 for(delay_index=0;delay_index<=31;delay_index=delay_index+1) begin
  if(delay_index==0 || delay_index==15 || delay_index==31) begin
   launch(46341,46341);
   wait(dut.state==dut.MULTIPLY);@(negedge clk);
   repeat(delay_index) @(negedge clk);
   if(!busy || done || out_valid || instruction_count!=3 || dut.sp!=2 || dut.stack[0]!=46341)
    $fatal(1,"partial multiplication changed visible state");
   reset=1;@(negedge clk);reset=0;
   if(busy || done || out_valid || instruction_count!=0 || status!=0)
    $fatal(1,"reset did not abort multiplication");
   launch(-7,12);
   wait(out_valid || done);@(negedge clk);
   if(!out_valid || out_data!=-84 || instruction_count!=4 || status!=0)
    $fatal(1,"multiplication did not recover after reset");
   // Check a stable returned result under backpressure.
   repeat(5) begin
    @(negedge clk);
    if(!out_valid || out_data!=-84 || instruction_count!=4)
     $fatal(1,"result changed under backpressure");
   end
   out_ready=1;@(negedge clk);out_ready=0;
   if(busy || !done) $fatal(1,"completion handshake failed");
  end
 end
 $finish;
end
initial begin #100000; $fatal(1,"multiplication test timed out");end
endmodule
'''.replace('LOADS', '\n'.join(loads))
        with tempfile.TemporaryDirectory() as directory:
            testbench = Path(directory) / 'test.v'
            testbench.write_text(bench)
            executable = Path(directory) / 'sim'
            subprocess.run(['iverilog', '-g2001', '-Wall', '-s', 'multiply_reset_test',
                            '-o', str(executable), str(testbench), str(ROOT / 'rtl/cpython_vm.v')],
                           capture_output=True, text=True, check=True)
            result = subprocess.run(['vvp', str(executable)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_multiplication_through_uart_pins(self):
        source = (ROOT / 'examples/multiply.py').read_text()
        image = compile_function(source, 'multiply').to_bytes()
        commands = [(UPLOAD, image), (RUN, struct.pack('<Iii', 100, -7, 12)),
                    (RUN, struct.pack('<Iii', 100, 46340, 46340)),
                    (RUN, struct.pack('<Iii', 100, -(1 << 31), 1))]
        self.check_uart(commands, [-84, 2147395600, -(1 << 31)], [4, 4, 4])

    def test_subtraction_through_uart_pins(self):
        source = (ROOT / 'examples/subtract.py').read_text()
        image = compile_function(source, 'subtract').to_bytes()
        commands = [(UPLOAD, image), (RUN, struct.pack('<Iii', 100, 20, 22)),
                    (RUN, struct.pack('<Iii', 100, -7, 12)),
                    (RUN, struct.pack('<Iii', 100, -1, (1 << 31) - 1))]
        self.check_uart(commands, [-2, -19, -(1 << 31)], [4, 4, 4])

    def test_unary_negation_through_uart_pins(self):
        source = (ROOT / 'examples/negate.py').read_text()
        image = compile_function(source, 'negate').to_bytes()
        commands = [(UPLOAD, image), (RUN, struct.pack('<Iii', 100, 0, 19)),
                    (RUN, struct.pack('<Iii', 100, -7, 19)),
                    (RUN, struct.pack('<Iii', 100, (1 << 31) - 1, 19))]
        self.check_uart(commands, [0, 7, -((1 << 31) - 1)], [4, 4, 4])



    def test_unary_intrinsic_through_uart_pins(self):
        image = compile_function('def add(a,b): return +a').to_bytes()
        commands = [(UPLOAD, image), (RUN, struct.pack('<Iii', 100, 41, 0)),
                    (RUN, struct.pack('<Iii', 100, -7, 0)),
                    (RUN, struct.pack('<Iii', 100, (1 << 31) - 1, 0))]
        self.check_uart(commands, [41, -7, (1 << 31) - 1], [4, 4, 4])


class NativeCallBoardTests(NativeBoardCase):
    def test_native_code_and_runtime_args_through_uart_pins(self):
        image=compile_function(SOURCE).to_bytes()
        commands=[(UPLOAD,image),(RUN,struct.pack('<Iii',100,20,22)),
                  (RUN,struct.pack('<Iii',100,-7,12)),
                  (RUN,struct.pack('<Iii',100,0x7d,0x7e))]
        self.check_uart(commands,[42,5,251],[4,4,4])

    def test_real_call_and_nested_returns_through_uart_pins(self):
        image=compile_module(CALL_SOURCE).to_bytes()
        commands=[(UPLOAD,image),(RUN,struct.pack('<Iii',1000,20,22)),
                  (RUN,struct.pack('<Iii',1000,-7,12)),
                  (RUN,struct.pack('<Iii',1000,125,126))]
        self.check_uart(commands,[42,5,251],[9,9,9])



@unittest.skipUnless(shutil.which('iverilog') and shutil.which('vvp'), 'requires Icarus Verilog')
class NativeConstantTableBoardTests(unittest.TestCase):
    def test_table_values_rejection_reset_and_replacement_in_the_service(self):
        # Service-level bench on cpython_system: framed command bytes in,
        # reply bytes out, and the committed device table entries checked
        # directly. Pins the concrete example values and the ownership rule
        # that a shorter replacement leaves entries beyond its extent alone.
        first=ConstantEnvelope((ConstantRecord(0,KIND_INT32,-1),
                                ConstantRecord(1,KIND_INT32,256),
                                ConstantRecord(2,KIND_INT32,INT_MIN),
                                ConstantRecord(3,KIND_INT32,INT_MAX)))
        duplicate=(struct.pack('<4sII',b'CPCT',1,2)
                   +struct.pack('<IBi',0,KIND_INT32,-1)*2)
        second=ConstantEnvelope((ConstantRecord(0,KIND_INT32,7),
                                 ConstantRecord(1,KIND_INT32,9))).to_bytes()
        bench=_constant_table_bench(_constant_table_phases(first.to_bytes(),
                                                           duplicate,second))
        stdout=_run_service_bench(bench,'constant_table_test',
                                  ['rtl/serial_loader.v','rtl/cpython_vm.v',
                                   'rtl/heap.v','rtl/cpython_system.v'])
        decoder=Decoder();frames=decoder.feed(_uart_bytes(stdout))
        self.assertEqual(decoder.errors,0)
        self.assertEqual([(f.sequence,f.payload) for f in frames if f.kind==REPLY],
                         [(1,bytes([UPLOAD_CONSTANTS,0])),
                          (2,bytes([UPLOAD_CONSTANTS,10])),
                          (3,bytes([RESET,0])),
                          (4,bytes([UPLOAD_CONSTANTS,0]))])
        self.assertFalse(any(f.kind in (OUTPUT,DONE) for f in frames))



class NativeLoadConstBoardTests(NativeBoardCase):
    def test_load_const_through_uart_pins(self):
        # End-to-end on the board top: image, typed envelope and run
        # arguments all travel through the framed UART pins.
        source='def add(a,b): return -1'
        namespace={};exec(source,namespace)
        image=compile_function(source)
        envelope=function_constants(namespace['add'].__code__)
        commands=[(UPLOAD,image.to_bytes()),
                  (UPLOAD_CONSTANTS,envelope.to_bytes()),
                  (RUN,struct.pack('<Iii',100,20,22)),
                  (RUN,struct.pack('<Iii',100,-7,12))]
        self.check_uart(commands,[-1,-1],[3,3])



def _uart_stimulus(commands):
    stimulus = []
    for seq, (kind, payload) in enumerate(commands, 1):
        stimulus += [f"send(8'h{byte:02x});" for byte in encode_frame(Frame(kind, seq, payload))]
        stimulus.append('repeat(12000) @(negedge clk);')
    return '\n'.join(stimulus)


def _uart_bytes(stdout):
    return bytes(int(line.split()[1], 16) for line in stdout.splitlines() if line.startswith('BYTE '))


def _run_service_bench(bench, top, sources):
    """Compile and run one inline Verilog service bench; return its stdout."""
    with tempfile.TemporaryDirectory() as directory:
        testbench = Path(directory) / 'test.v'
        testbench.write_text(bench)
        executable = Path(directory) / 'sim'
        subprocess.run(['iverilog', '-g2001', '-Wall', '-s', top,
                        '-o', str(executable), str(testbench),
                        *(str(ROOT / name) for name in sources)],
                       capture_output=True, text=True, check=True)
        return subprocess.run(['vvp', str(executable)], capture_output=True,
                              text=True, check=True, timeout=60).stdout


def _constant_table_bench(phases):
    """Framed constant-table bench: each phase sends bytes then checks state."""
    stimulus = []
    for raw, check in phases:
        stimulus.append('\n'.join(f"send_byte(8'h{byte:02x});" for byte in raw))
        stimulus.append(check)
        stimulus.append('  repeat(500) @(negedge clk);')
    return '''
`timescale 1ns/1ps
module constant_table_test;
 reg clk=0, reset=1;
 reg [7:0] rx_data=0;
 reg rx_valid=0, tx_ready=1;
 wire [7:0] tx_data; wire tx_valid;
 wire busy, done, image_valid; wire [3:0] status;
 always #5 clk=~clk;
 cpython_system #(.FRAME_TIMEOUT_CYCLES(64)) dut(
  .clk(clk),.reset(reset),.rx_data(rx_data),.rx_valid(rx_valid),.rx_error(1'b0),
  .tx_data(tx_data),.tx_valid(tx_valid),.tx_ready(tx_ready),
  .busy(busy),.done(done),.status(status),.image_valid(image_valid));
 always @(posedge clk) if (tx_valid && tx_ready) $display("BYTE %02x",tx_data);
 task send_byte;
  input [7:0] data;
  begin
   rx_data=data;rx_valid=1;@(negedge clk);
   rx_valid=0;repeat(3) @(negedge clk);
  end
 endtask
 initial begin
  repeat(4) @(negedge clk);reset=0;
STIMULUS
  repeat(200) @(negedge clk);
  $finish;
 end
 initial begin #5000000; $fatal(1,"constant table bench timed out"); end
endmodule
'''.replace('STIMULUS', '\n'.join(stimulus))


def _constant_table_phases(first, duplicate, second):
    """Four upload/reject/reset/replace phases with their in-bench checks."""
    table_checks = '\n'.join(
        f"  if(dut.core.constant_table[{index}]!==32'h{value & 0xffffffff:08x})"
        f" $fatal(1,\"constant {index} mismatch\");"
        for index, value in enumerate((-1, 256, INT_MIN, INT_MAX)))
    def phase(raw, check):
        return encode_frame(Frame(*raw)), check
    return [
        phase((UPLOAD_CONSTANTS, 1, first), f"""
  if(dut.loader.constants_valid!==1'b1) $fatal(1,"first upload not published");
{table_checks}"""),
        phase((UPLOAD_CONSTANTS, 2, duplicate), """
  if(dut.loader.constants_valid!==1'b0) $fatal(1,"rejected upload published");"""),
        phase((RESET, 3), """
  if(dut.loader.constants_valid!==1'b0) $fatal(1,"reset left table published");"""),
        phase((UPLOAD_CONSTANTS, 4, second), f"""
  if(dut.loader.constants_valid!==1'b1) $fatal(1,"replacement not published");
  if(dut.core.constant_table[0]!==32'h{7:08x}) $fatal(1,"replacement entry 0 mismatch");
  if(dut.core.constant_table[1]!==32'h{9:08x}) $fatal(1,"replacement entry 1 mismatch");
  if(dut.core.constant_table[2]!==32'h{INT_MIN & 0xffffffff:08x})
   $fatal(1,"entry beyond the shorter extent changed");"""),
    ]
