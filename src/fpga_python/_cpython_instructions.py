"""Validate unchanged native instructions using an abstract tagged stack."""

from dataclasses import dataclass, field
import dis

from .bytecode import INT_MAX, INT_MIN


MAX_CODE_BYTES = 256
RESUME, LOAD_FAST, LOAD_FAST_BORROW = 128, 84, 86
LOAD_PAIR, LOAD_PAIR_OWNED, BINARY_OP, RETURN_VALUE, NOP = 87, 89, 44, 35, 27
LOAD_GLOBAL, CALL = 92, 52
CALL_INTRINSIC_1 = 53
CALL_INTRINSIC_2 = 54
UNARY_NEGATIVE = 41
LOAD_SMALL_INT = 94
LOAD_CONST = 82
COPY, SWAP = 59, 117
STORE_FAST, STORE_FAST_LOAD_FAST, STORE_FAST_STORE_FAST = 112, 113, 114

# Operand-stack value tags. INTEGER/FUNCTION/NULL_VALUE are the original
# CP14/CF14 tags; BOOL and NONE extend the domain so True/1, None and the
# call-NULL sentinel stay distinct through COPY/SWAP while integer arithmetic
# rejects them. Tags are only ever produced by supported opcodes today
# (INTEGER by loads/constants/arithmetic, FUNCTION/NULL_VALUE by LOAD_GLOBAL);
# BOOL and NONE are defined here so future instructions (for example
# COMPARE_OP or LOAD_CONST) can push them without changing the encoding.
TAG_INT = 'int'
TAG_BOOL = 'bool'
TAG_NONE = 'none'
TAG_FUNCTION = 'function'
TAG_NULL = 'null'


@dataclass
class _Validation:
    code: bytes
    globals_map: object
    function_count: int
    stack_limit: int
    # Constant-operand context for LOAD_CONST, in three modes:
    #   None    -- no constants are known here; the extent is unchecked and the
    #               device faults at execution if it was never uploaded;
    #   False   -- constants are unsupported in this context (CF14 bundles
    #               share one device table across functions);
    #   tuple   -- the function's co_consts; every LOAD_CONST index is checked.
    constants: object = None
    pc: int = 0
    stack: list = field(default_factory=list)



def _resume(state, opcode, arg):
    if state.pc != 0 or arg != 0:
        raise ValueError('only initial RESUME 0 is supported')
    return 2


def _small_int(state, opcode, arg):
    state.stack.append(TAG_INT)
    return 2


def _const(state, opcode, arg):
    # In pinned CPython 3.14.4 the operand is a plain co_consts index and the
    # opcode owns zero inline cache units, so every one-byte index fits the
    # device's 256-entry table. Only signed-int32 constants are admitted;
    # None/bool/float/string/aggregate constants stay unsupported.
    if state.constants is False:
        raise ValueError('CF14 bundles share one device constant table; '
                         'LOAD_CONST is supported for single-function images only')
    if state.constants is not None:
        if arg >= len(state.constants):
            raise ValueError('LOAD_CONST index is out of range')
        value = state.constants[arg]
        if type(value) is not int or not INT_MIN <= value <= INT_MAX:
            raise ValueError('LOAD_CONST requires a signed-int32 constant')
    state.stack.append(TAG_INT)
    return 2


def _local(state, opcode, arg):
    if arg > 1:
        raise ValueError('only the two argument locals are supported')
    state.stack.append(TAG_INT)
    return 2


def _pair(state, opcode, arg):
    if arg >> 4 > 1 or arg & 15 > 1:
        raise ValueError('fused load refers to an unsupported local')
    state.stack.extend((TAG_INT, TAG_INT))
    return 2


def _store(state, opcode, arg):
    if opcode == STORE_FAST:
        valid_slots = arg <= 1
    else:
        valid_slots = arg >> 4 <= 1 and arg & 15 <= 1
    if not valid_slots:
        raise ValueError('store refers to an unsupported local')
    count = 2 if opcode == STORE_FAST_STORE_FAST else 1
    if len(state.stack) < count:
        raise ValueError('CPython operand stack underflow')
    if any((tag != TAG_INT for tag in state.stack[-count:])):
        raise ValueError('local stores require integer operands')
    if opcode != STORE_FAST_LOAD_FAST:
        del state.stack[-count:]
    return 2


def _stack(state, opcode, arg):
    if arg < (1 if opcode == COPY else 2):
        raise ValueError('invalid CPython stack depth operand')
    if arg > len(state.stack):
        raise ValueError('CPython operand stack underflow')
    if opcode == COPY:
        if len(state.stack) == state.stack_limit:
            raise ValueError(f'CPython operand stack exceeds {state.stack_limit} entries')
        state.stack.append(state.stack[-arg])
    else:
        state.stack[-1], state.stack[-arg] = (state.stack[-arg], state.stack[-1])
    return 2


def _negative(state, opcode, arg):
    if arg != 0:
        raise ValueError('UNARY_NEGATIVE requires a zero operand')
    if not state.stack:
        raise ValueError('CPython operand stack underflow')
    if state.stack[-1] != TAG_INT:
        raise ValueError('negation requires an integer operand')
    return 2


def _binary(state, opcode, arg):
    if arg not in (0, 5, 10):
        raise ValueError('only BINARY_OP 0 (+), 5 (*) and 10 (-) are supported')
    if len(state.stack) < 2:
        raise ValueError('CPython operand stack underflow')
    if state.stack[-2:] != [TAG_INT, TAG_INT]:
        raise ValueError('binary arithmetic requires integer operands')
    if state.code[state.pc + 2:state.pc + 12] != bytes(10):
        raise ValueError('BINARY_OP requires five unspecialized CACHE entries')
    state.stack[-2:] = [TAG_INT]
    return 12


def _global(state, opcode, arg):
    index = arg >> 1
    if (state.globals_map is None or not arg & 1 or index >= len(state.globals_map) or
            not 0 <= state.globals_map[index] < state.function_count):
        raise ValueError('LOAD_GLOBAL requires a statically resolved Python function and NULL')
    if state.code[state.pc + 2:state.pc + 10] != bytes(8):
        raise ValueError('LOAD_GLOBAL requires four unspecialized CACHE entries')
    state.stack.extend((TAG_FUNCTION, TAG_NULL))
    return 10


def _call(state, opcode, arg):
    if arg != 2:
        raise ValueError('only CALL 2 with two positional integers is supported')
    if len(state.stack) < 4 or state.stack[-4:] != [TAG_FUNCTION, TAG_NULL, TAG_INT, TAG_INT]:
        raise ValueError('CALL requires function, NULL, and two integer arguments')
    if state.code[state.pc + 2:state.pc + 8] != bytes(6):
        raise ValueError('CALL requires three unspecialized CACHE entries')
    state.stack[-4:] = [TAG_INT]
    return 8


def _intrinsic1(state, opcode, arg):
    # arg is the pinned intrinsic selector. Selector 0 is invalid and values
    # above the highest defined selector are unknown; both are rejected.
    # Only selector 5 (INTRINSIC_UNARY_POSITIVE) is implemented in this
    # bounded integer subset: it is the identity on an integer operand, so
    # operand-stack depth is unchanged (one input, one result).
    if arg == 0:
        raise ValueError('CALL_INTRINSIC_1 selector 0 is invalid')
    if arg > 11:
        raise ValueError('CALL_INTRINSIC_1 selector is out of range')
    if len(state.stack) < 1:
        raise ValueError('CPython operand stack underflow')
    if state.stack[-1] != TAG_INT:
        raise ValueError('intrinsic requires an integer operand')
    if arg != 5:
        raise ValueError('only INTRINSIC_UNARY_POSITIVE (selector 5) is implemented')
    return 2


def _intrinsic2(state, opcode, arg):
    # arg is the pinned intrinsic selector. Selector 0 is invalid and values
    # above the highest defined selector are unknown; both are rejected.
    # CALL_INTRINSIC_2 serves exception-group and type-parameter metadata,
    # which require objects the bounded integer runtime does not provide, so
    # no selector is implemented here: selector 0 and every selector 1..5 are
    # rejected explicitly. Two integer inputs are required before any reject.
    if arg == 0:
        raise ValueError('CALL_INTRINSIC_2 selector 0 is invalid')
    if arg > 5:
        raise ValueError('CALL_INTRINSIC_2 selector is out of range')
    if len(state.stack) < 2:
        raise ValueError('CPython operand stack underflow')
    if state.stack[-2:] != [TAG_INT, TAG_INT]:
        raise ValueError('intrinsic requires two integer operands')
    raise ValueError('no CALL_INTRINSIC_2 selector is implemented in the integer subset')
    return 2


def _return(state, opcode, arg):
    if arg != 0 or state.stack != [TAG_INT] or state.pc + 2 != len(state.code):
        raise ValueError('RETURN_VALUE requires one value and must end the function')
    return 0


def _nop(state, opcode, arg):
    if arg != 0:
        _unsupported(state, opcode)
    return 2


def _unsupported(state, opcode):
    name = dis.opname[opcode]
    raise ValueError(f"unsupported CPython instruction {name} ({opcode}) at byte {state.pc}")


_VALIDATORS = {
    RESUME: _resume,
    LOAD_SMALL_INT: _small_int,
    LOAD_CONST: _const,
    LOAD_FAST: _local,
    LOAD_FAST_BORROW: _local,
    LOAD_PAIR: _pair,
    LOAD_PAIR_OWNED: _pair,
    STORE_FAST: _store,
    STORE_FAST_LOAD_FAST: _store,
    STORE_FAST_STORE_FAST: _store,
    COPY: _stack,
    SWAP: _stack,
    UNARY_NEGATIVE: _negative,
    BINARY_OP: _binary,
    LOAD_GLOBAL: _global,
    CALL: _call,
    CALL_INTRINSIC_1: _intrinsic1,
    CALL_INTRINSIC_2: _intrinsic2,
    RETURN_VALUE: _return,
    NOP: _nop,
}


def validate_code(code, globals_map=None, function_count=0, stack_limit=4, constants=None):
    if not 2 <= len(code) <= MAX_CODE_BYTES or len(code) % 2:
        raise ValueError("CPython code must contain 1 to 128 two-byte code units")
    state = _Validation(code, globals_map, function_count, stack_limit, constants)
    while state.pc < len(code):
        opcode, arg = code[state.pc:state.pc+2]
        handler = _VALIDATORS.get(opcode)
        if handler is None:
            _unsupported(state, opcode)
        advance = handler(state, opcode, arg)
        if advance == 0:
            return
        if len(state.stack) > stack_limit:
            raise ValueError(f"CPython operand stack exceeds {stack_limit} entries")
        state.pc += advance
    raise ValueError("CPython function has no supported RETURN_VALUE")
