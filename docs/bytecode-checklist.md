# CPython 3.14.4 bytecode and runtime checklist

This is the compatibility inventory for running Python on the FPGA, pinned to
**CPython 3.14.4**. It covers every name in that interpreter's `opcode.opmap`
and `opcode._specialized_opmap`, with execution instructions separated from
cache metadata, instrumentation, interpreter internals, and compiler pseudo-ops.
Other Python versions need their own inventory.

## How to read the checkboxes

- `[x]` means the current native exporter and RTL implement the instruction
  within the documented bounded integer subset. **Partial** explicitly means
  that full CPython semantics are still missing.
- `[ ]` means not implemented in the native FPGA path, or an unresolved
  compatibility decision where stated.
- Custom VM instructions such as `LT`, `JUMP`, and `PRINT_INT` do not count as
  native CPython support. They use a different instruction set.
- A checked opcode is not a claim of full Python compatibility. Objects, operand
  modes, exception behavior, ownership, and runtime services matter too.

The implemented decoder is in [`rtl/cpython_vm.v`](../rtl/cpython_vm.v); the
host image interface is in [`src/fpga_python/cpython.py`](../src/fpga_python/cpython.py),
with instruction-family validation in
[`src/fpga_python/_cpython_instructions.py`](../src/fpga_python/_cpython_instructions.py).
Current limits are two integer argument locals, 256 code bytes per function,
four bundled functions, four active frames, and four operand entries for a
single-function image or eight per bundled frame. Arithmetic overflow faults;
Python's arbitrary-precision integer behavior is not implemented.

## Inventory summary

| Inventory | Entries | Current implementation |
| --- | ---: | --- |
| Ordinary execution instructions | 118 | 17 instruction names, mostly partial |
| Inline cache marker | 1 | Partial layout support |
| Instrumented instructions | 21 | None |
| Internal/reserved entries | 3 | None; scope decisions required |
| Compiler pseudo-ops | 11 | Host compiler handles lowering; no FPGA implementation |
| Specialized instructions | 84 | None; optional for an unspecialized input contract |

These counts are an inventory, **not a percentage of Python compatibility**.
Unused numeric opcode slots are not instructions to implement.

## Ordinary execution instructions

All ordinary entries are listed in numeric opcode order. Missing entries need
full operand validation, stack effects, object semantics, exception behavior,
and differential tests against CPython, not just a decoder case.

- [ ] `BINARY_SLICE` (1)
- [ ] `BUILD_TEMPLATE` (2)
- [ ] `CALL_FUNCTION_EX` (4)
- [ ] `CHECK_EG_MATCH` (5)
- [ ] `CHECK_EXC_MATCH` (6)
- [ ] `CLEANUP_THROW` (7)
- [ ] `DELETE_SUBSCR` (8)
- [ ] `END_FOR` (9)
- [ ] `END_SEND` (10)
- [ ] `EXIT_INIT_CHECK` (11)
- [ ] `FORMAT_SIMPLE` (12)
- [ ] `FORMAT_WITH_SPEC` (13)
- [ ] `GET_AITER` (14)
- [ ] `GET_ANEXT` (15)
- [ ] `GET_ITER` (16)
- [ ] `GET_LEN` (18)
- [ ] `GET_YIELD_FROM_ITER` (19)
- [ ] `LOAD_BUILD_CLASS` (21)
- [ ] `LOAD_LOCALS` (22)
- [ ] `MAKE_FUNCTION` (23)
- [ ] `MATCH_KEYS` (24)
- [ ] `MATCH_MAPPING` (25)
- [ ] `MATCH_SEQUENCE` (26)
- [x] `NOP` (27) — `NOP 0` is accepted as a no-op.
- [ ] `NOT_TAKEN` (28)
- [ ] `POP_EXCEPT` (29)
- [ ] `POP_ITER` (30)
- [ ] `POP_TOP` (31)
- [ ] `PUSH_EXC_INFO` (32)
- [ ] `PUSH_NULL` (33)
- [ ] `RETURN_GENERATOR` (34)
- [x] `RETURN_VALUE` (35) — Partial: one integer result; bounded frames, no general object return values.
- [ ] `SETUP_ANNOTATIONS` (36)
- [ ] `STORE_SLICE` (37)
- [ ] `STORE_SUBSCR` (38)
- [ ] `TO_BOOL` (39)
- [ ] `UNARY_INVERT` (40)
- [x] `UNARY_NEGATIVE` (41) — **Partial:** zero operand, signed 32-bit integers only; negating `INT_MIN` faults. Generic numeric dispatch and arbitrary-precision results are missing.
- [ ] `UNARY_NOT` (42)
- [ ] `WITH_EXCEPT_START` (43)
- [x] `BINARY_OP` (44) — Partial: arguments 0 (`+`), 5 (`*`) and 10 (`-`) on signed 32-bit integers only; overflow faults. Multiplication retains the full product across 32 extra cycles.
- [ ] `BUILD_INTERPOLATION` (45)
- [ ] `BUILD_LIST` (46)
- [ ] `BUILD_MAP` (47)
- [ ] `BUILD_SET` (48)
- [ ] `BUILD_SLICE` (49)
- [ ] `BUILD_STRING` (50)
- [ ] `BUILD_TUPLE` (51)
- [x] `CALL` (52) — Partial: `CALL 2`, two positional signed 32-bit integers, bundled Python functions only.
- [ ] `CALL_INTRINSIC_1` (53)
- [ ] `CALL_INTRINSIC_2` (54)
- [ ] `CALL_KW` (55)
- [ ] `COMPARE_OP` (56)
- [ ] `CONTAINS_OP` (57)
- [ ] `CONVERT_VALUE` (58)
- [x] `COPY` (59) — **Partial:** positive one-based depth, checked capacity and frame bounds; preserves INTEGER/FUNCTION/NULL tags, no generic object ownership.
- [ ] `COPY_FREE_VARS` (60)
- [ ] `DELETE_ATTR` (61)
- [ ] `DELETE_DEREF` (62)
- [ ] `DELETE_FAST` (63)
- [ ] `DELETE_GLOBAL` (64)
- [ ] `DELETE_NAME` (65)
- [ ] `DICT_MERGE` (66)
- [ ] `DICT_UPDATE` (67)
- [ ] `END_ASYNC_FOR` (68)
- [ ] `EXTENDED_ARG` (69)
- [ ] `FOR_ITER` (70)
- [ ] `GET_AWAITABLE` (71)
- [ ] `IMPORT_FROM` (72)
- [ ] `IMPORT_NAME` (73)
- [ ] `IS_OP` (74)
- [ ] `JUMP_BACKWARD` (75)
- [ ] `JUMP_BACKWARD_NO_INTERRUPT` (76)
- [ ] `JUMP_FORWARD` (77)
- [ ] `LIST_APPEND` (78)
- [ ] `LIST_EXTEND` (79)
- [ ] `LOAD_ATTR` (80)
- [ ] `LOAD_COMMON_CONSTANT` (81)
- [ ] `LOAD_CONST` (82)
- [ ] `LOAD_DEREF` (83)
- [x] `LOAD_FAST` (84) — Partial: loads signed 32-bit arguments from local slots 0 or 1.
- [ ] `LOAD_FAST_AND_CLEAR` (85)
- [x] `LOAD_FAST_BORROW` (86) — Partial: local slots 0 or 1; a general object ownership model is missing.
- [x] `LOAD_FAST_BORROW_LOAD_FAST_BORROW` (87) — Partial: fused integer loads from local slots 0 or 1; general borrowing is missing.
- [ ] `LOAD_FAST_CHECK` (88)
- [x] `LOAD_FAST_LOAD_FAST` (89) — Partial: fused integer loads from local slots 0 or 1.
- [ ] `LOAD_FROM_DICT_OR_DEREF` (90)
- [ ] `LOAD_FROM_DICT_OR_GLOBALS` (91)
- [x] `LOAD_GLOBAL` (92) — Partial: statically mapped bundled function references, with NULL call sentinel only.
- [ ] `LOAD_NAME` (93)
- [x] `LOAD_SMALL_INT` (94) — **Partial:** unsigned immediate 0..255 with INTEGER tag and checked stack capacity; no constant pool or general objects.
- [ ] `LOAD_SPECIAL` (95)
- [ ] `LOAD_SUPER_ATTR` (96)
- [ ] `MAKE_CELL` (97)
- [ ] `MAP_ADD` (98)
- [ ] `MATCH_CLASS` (99)
- [ ] `POP_JUMP_IF_FALSE` (100)
- [ ] `POP_JUMP_IF_NONE` (101)
- [ ] `POP_JUMP_IF_NOT_NONE` (102)
- [ ] `POP_JUMP_IF_TRUE` (103)
- [ ] `RAISE_VARARGS` (104)
- [ ] `RERAISE` (105)
- [ ] `SEND` (106)
- [ ] `SET_ADD` (107)
- [ ] `SET_FUNCTION_ATTRIBUTE` (108)
- [ ] `SET_UPDATE` (109)
- [ ] `STORE_ATTR` (110)
- [ ] `STORE_DEREF` (111)
- [x] `STORE_FAST` (112) — **Partial:** INTEGER stores to argument locals 0/1 only; checked depth/tags and CPython fused ordering, including aliases.
- [x] `STORE_FAST_LOAD_FAST` (113) — **Partial:** INTEGER stores to argument locals 0/1 only; checked depth/tags and CPython fused ordering, including aliases.
- [x] `STORE_FAST_STORE_FAST` (114) — **Partial:** INTEGER stores to argument locals 0/1 only; checked depth/tags and CPython fused ordering, including aliases.
- [ ] `STORE_GLOBAL` (115)
- [ ] `STORE_NAME` (116)
- [x] `SWAP` (117) — **Partial:** one-based depth at least two, checked frame bounds; atomically swaps values and INTEGER/FUNCTION/NULL tags.
- [ ] `UNPACK_EX` (118)
- [ ] `UNPACK_SEQUENCE` (119)
- [ ] `YIELD_VALUE` (120)
- [x] `RESUME` (128) — Partial: initial `RESUME 0` only; generator/coroutine resumption is missing.

## Inline cache metadata

- [x] `CACHE` (0) — **Partial:** zero-filled, unspecialized cache units are
  preserved and skipped for `BINARY_OP` (five units), `LOAD_GLOBAL` (four), and
  `CALL` (three). CACHE is not dispatched as a standalone instruction.
- [ ] Implement the cache layout of every additional supported instruction.
- [ ] Specify validation/deoptimization for adaptive cache data if specialized
  bytecode is ever accepted. Keep cache bytes distinct from executable opcodes.

## Operand families and semantic completion

Checking an instruction name above does not complete all of its operand modes.

### BINARY_OP modes

The argument selects the operation. Integer addition, multiplication and subtraction are checked
as partial; none of the generic Python numeric protocols are complete.

- [x] `NB_ADD` / `+` (argument 0) — **Partial:** signed 32-bit integers only.
- [ ] `NB_AND` / `&` (argument 1)
- [ ] `NB_FLOOR_DIVIDE` / `//` (argument 2)
- [ ] `NB_LSHIFT` / `<<` (argument 3)
- [ ] `NB_MATRIX_MULTIPLY` / `@` (argument 4)
- [x] `NB_MULTIPLY` / `*` (argument 5) — **Partial:** signed 32-bit integers only, with full-width overflow detection.
- [ ] `NB_REMAINDER` / `%` (argument 6)
- [ ] `NB_OR` / `|` (argument 7)
- [ ] `NB_POWER` / `**` (argument 8)
- [ ] `NB_RSHIFT` / `>>` (argument 9)
- [x] `NB_SUBTRACT` / `-` (argument 10) — **Partial:** signed 32-bit integers only.
- [ ] `NB_TRUE_DIVIDE` / `/` (argument 11)
- [ ] `NB_XOR` / `^` (argument 12)
- [ ] `NB_INPLACE_ADD` / `+=` (argument 13)
- [ ] `NB_INPLACE_AND` / `&=` (argument 14)
- [ ] `NB_INPLACE_FLOOR_DIVIDE` / `//=` (argument 15)
- [ ] `NB_INPLACE_LSHIFT` / `<<=` (argument 16)
- [ ] `NB_INPLACE_MATRIX_MULTIPLY` / `@=` (argument 17)
- [ ] `NB_INPLACE_MULTIPLY` / `*=` (argument 18)
- [ ] `NB_INPLACE_REMAINDER` / `%=` (argument 19)
- [ ] `NB_INPLACE_OR` / `|=` (argument 20)
- [ ] `NB_INPLACE_POWER` / `**=` (argument 21)
- [ ] `NB_INPLACE_RSHIFT` / `>>=` (argument 22)
- [ ] `NB_INPLACE_SUBTRACT` / `-=` (argument 23)
- [ ] `NB_INPLACE_TRUE_DIVIDE` / `/=` (argument 24)
- [ ] `NB_INPLACE_XOR` / `^=` (argument 25)
- [ ] `NB_SUBSCR` / `[]` (argument 26)

### Intrinsic selector checklist

All valid selectors are missing. Selector 0 is invalid and must be rejected
for both intrinsic-call instructions.

- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_PRINT` (selector 1)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_IMPORT_STAR` (selector 2)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_STOPITERATION_ERROR` (selector 3)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_ASYNC_GEN_WRAP` (selector 4)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_UNARY_POSITIVE` (selector 5)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_LIST_TO_TUPLE` (selector 6)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_TYPEVAR` (selector 7)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_PARAMSPEC` (selector 8)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_TYPEVARTUPLE` (selector 9)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_SUBSCRIPT_GENERIC` (selector 10)
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_TYPEALIAS` (selector 11)
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_PREP_RERAISE_STAR` (selector 1)
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_TYPEVAR_WITH_BOUND` (selector 2)
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_TYPEVAR_WITH_CONSTRAINTS` (selector 3)
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_SET_FUNCTION_TYPE_PARAMS` (selector 4)
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_SET_TYPEPARAM_DEFAULT` (selector 5)

### Other operand and object semantics

- [ ] `COMPARE_OP`: `<`, `<=`, `==`, `!=`, `>`, `>=`, rich comparison dispatch,
  result coercion flags, and non-boolean comparison results where allowed.
- [ ] `CONTAINS_OP` and `IS_OP`: normal and inverted forms.
- [ ] All valid operand flags and indexes for `LOAD_ATTR`, `LOAD_SUPER_ATTR`,
  `LOAD_GLOBAL`, and fused local load/store instructions.
- [ ] Arbitrary local counts, unbound locals, deletion, NULL locals, and
  borrowed/owned object lifetime semantics.
- [ ] `CALL`, `CALL_KW`, and `CALL_FUNCTION_EX`: arbitrary supported argument
  counts, keywords, `*args`, `**kwargs`, methods, callable objects, builtins,
  defaults, argument binding errors, and native call targets.
- [ ] All `CALL_INTRINSIC_1` and `CALL_INTRINSIC_2` intrinsic selectors from the
  pinned interpreter, including typing, generators, and exception-group helpers.
- [ ] All `SET_FUNCTION_ATTRIBUTE` modes: defaults, keyword defaults,
  annotations, closures, and deferred annotation functions.
- [ ] All `MAKE_FUNCTION`, `FORMAT_*`, `CONVERT_VALUE`, `BUILD_INTERPOLATION`,
  `BUILD_TEMPLATE`, `UNPACK_EX`, `RAISE_VARARGS`, and `YIELD_VALUE` modes.
- [ ] `LOAD_COMMON_CONSTANT` entries and `LOAD_SPECIAL` synchronous/asynchronous
  context-manager method selectors.
- [ ] All `RESUME` states, argument extension chains, jump offsets, cache-relative
  targets, and valid exception-table targets.

## Specialized instructions: optional execution strategy

The current input contract exports unspecialized `co_code` and rejects these
instructions. A complete unspecialized interpreter can run Python without
implementing CPython's adaptive optimization machinery. Choose and document
one strategy before treating these entries as mandatory:

- [ ] Keep the unspecialized input contract and demonstrate semantic equivalence
  without adaptive specialization.
- [ ] Or implement a validated deoptimization step back to base instructions,
  including cache layout and offset preservation.
- [ ] Or execute the specialized forms and their guards/deoptimization directly.

Every specialized name is listed below for inventory completeness. Unchecked
entries do not by themselves block an unspecialized compatibility claim.

- [ ] `BINARY_OP_INPLACE_ADD_UNICODE` (3)
- [ ] `BINARY_OP_ADD_FLOAT` (129)
- [ ] `BINARY_OP_ADD_INT` (130)
- [ ] `BINARY_OP_ADD_UNICODE` (131)
- [ ] `BINARY_OP_EXTEND` (132)
- [ ] `BINARY_OP_MULTIPLY_FLOAT` (133)
- [ ] `BINARY_OP_MULTIPLY_INT` (134)
- [ ] `BINARY_OP_SUBSCR_DICT` (135)
- [ ] `BINARY_OP_SUBSCR_GETITEM` (136)
- [ ] `BINARY_OP_SUBSCR_LIST_INT` (137)
- [ ] `BINARY_OP_SUBSCR_LIST_SLICE` (138)
- [ ] `BINARY_OP_SUBSCR_STR_INT` (139)
- [ ] `BINARY_OP_SUBSCR_TUPLE_INT` (140)
- [ ] `BINARY_OP_SUBTRACT_FLOAT` (141)
- [ ] `BINARY_OP_SUBTRACT_INT` (142)
- [ ] `CALL_ALLOC_AND_ENTER_INIT` (143)
- [ ] `CALL_BOUND_METHOD_EXACT_ARGS` (144)
- [ ] `CALL_BOUND_METHOD_GENERAL` (145)
- [ ] `CALL_BUILTIN_CLASS` (146)
- [ ] `CALL_BUILTIN_FAST` (147)
- [ ] `CALL_BUILTIN_FAST_WITH_KEYWORDS` (148)
- [ ] `CALL_BUILTIN_O` (149)
- [ ] `CALL_ISINSTANCE` (150)
- [ ] `CALL_KW_BOUND_METHOD` (151)
- [ ] `CALL_KW_NON_PY` (152)
- [ ] `CALL_KW_PY` (153)
- [ ] `CALL_LEN` (154)
- [ ] `CALL_LIST_APPEND` (155)
- [ ] `CALL_METHOD_DESCRIPTOR_FAST` (156)
- [ ] `CALL_METHOD_DESCRIPTOR_FAST_WITH_KEYWORDS` (157)
- [ ] `CALL_METHOD_DESCRIPTOR_NOARGS` (158)
- [ ] `CALL_METHOD_DESCRIPTOR_O` (159)
- [ ] `CALL_NON_PY_GENERAL` (160)
- [ ] `CALL_PY_EXACT_ARGS` (161)
- [ ] `CALL_PY_GENERAL` (162)
- [ ] `CALL_STR_1` (163)
- [ ] `CALL_TUPLE_1` (164)
- [ ] `CALL_TYPE_1` (165)
- [ ] `COMPARE_OP_FLOAT` (166)
- [ ] `COMPARE_OP_INT` (167)
- [ ] `COMPARE_OP_STR` (168)
- [ ] `CONTAINS_OP_DICT` (169)
- [ ] `CONTAINS_OP_SET` (170)
- [ ] `FOR_ITER_GEN` (171)
- [ ] `FOR_ITER_LIST` (172)
- [ ] `FOR_ITER_RANGE` (173)
- [ ] `FOR_ITER_TUPLE` (174)
- [ ] `JUMP_BACKWARD_JIT` (175)
- [ ] `JUMP_BACKWARD_NO_JIT` (176)
- [ ] `LOAD_ATTR_CLASS` (177)
- [ ] `LOAD_ATTR_CLASS_WITH_METACLASS_CHECK` (178)
- [ ] `LOAD_ATTR_GETATTRIBUTE_OVERRIDDEN` (179)
- [ ] `LOAD_ATTR_INSTANCE_VALUE` (180)
- [ ] `LOAD_ATTR_METHOD_LAZY_DICT` (181)
- [ ] `LOAD_ATTR_METHOD_NO_DICT` (182)
- [ ] `LOAD_ATTR_METHOD_WITH_VALUES` (183)
- [ ] `LOAD_ATTR_MODULE` (184)
- [ ] `LOAD_ATTR_NONDESCRIPTOR_NO_DICT` (185)
- [ ] `LOAD_ATTR_NONDESCRIPTOR_WITH_VALUES` (186)
- [ ] `LOAD_ATTR_PROPERTY` (187)
- [ ] `LOAD_ATTR_SLOT` (188)
- [ ] `LOAD_ATTR_WITH_HINT` (189)
- [ ] `LOAD_CONST_IMMORTAL` (190)
- [ ] `LOAD_CONST_MORTAL` (191)
- [ ] `LOAD_GLOBAL_BUILTIN` (192)
- [ ] `LOAD_GLOBAL_MODULE` (193)
- [ ] `LOAD_SUPER_ATTR_ATTR` (194)
- [ ] `LOAD_SUPER_ATTR_METHOD` (195)
- [ ] `RESUME_CHECK` (196)
- [ ] `SEND_GEN` (197)
- [ ] `STORE_ATTR_INSTANCE_VALUE` (198)
- [ ] `STORE_ATTR_SLOT` (199)
- [ ] `STORE_ATTR_WITH_HINT` (200)
- [ ] `STORE_SUBSCR_DICT` (201)
- [ ] `STORE_SUBSCR_LIST_INT` (202)
- [ ] `TO_BOOL_ALWAYS_TRUE` (203)
- [ ] `TO_BOOL_BOOL` (204)
- [ ] `TO_BOOL_INT` (205)
- [ ] `TO_BOOL_LIST` (206)
- [ ] `TO_BOOL_NONE` (207)
- [ ] `TO_BOOL_STR` (208)
- [ ] `UNPACK_SEQUENCE_LIST` (209)
- [ ] `UNPACK_SEQUENCE_TUPLE` (210)
- [ ] `UNPACK_SEQUENCE_TWO_TUPLE` (211)

## Instrumentation: tracing and monitoring scope

These entries serve CPython monitoring/tracing. They are not additional Python
syntax features. Decide whether to implement these forms directly or provide
compatible tracing through another mechanism; do not silently claim monitoring
compatibility while omitting its behavior.

- [ ] `INSTRUMENTED_END_FOR` (234)
- [ ] `INSTRUMENTED_POP_ITER` (235)
- [ ] `INSTRUMENTED_END_SEND` (236)
- [ ] `INSTRUMENTED_FOR_ITER` (237)
- [ ] `INSTRUMENTED_INSTRUCTION` (238)
- [ ] `INSTRUMENTED_JUMP_FORWARD` (239)
- [ ] `INSTRUMENTED_NOT_TAKEN` (240)
- [ ] `INSTRUMENTED_POP_JUMP_IF_TRUE` (241)
- [ ] `INSTRUMENTED_POP_JUMP_IF_FALSE` (242)
- [ ] `INSTRUMENTED_POP_JUMP_IF_NONE` (243)
- [ ] `INSTRUMENTED_POP_JUMP_IF_NOT_NONE` (244)
- [ ] `INSTRUMENTED_RESUME` (245)
- [ ] `INSTRUMENTED_RETURN_VALUE` (246)
- [ ] `INSTRUMENTED_YIELD_VALUE` (247)
- [ ] `INSTRUMENTED_END_ASYNC_FOR` (248)
- [ ] `INSTRUMENTED_LOAD_SUPER_ATTR` (249)
- [ ] `INSTRUMENTED_CALL` (250)
- [ ] `INSTRUMENTED_CALL_KW` (251)
- [ ] `INSTRUMENTED_CALL_FUNCTION_EX` (252)
- [ ] `INSTRUMENTED_JUMP_BACKWARD` (253)
- [ ] `INSTRUMENTED_LINE` (254)

## Internal and reserved entries

These are not all ordinary compiler-emitted instructions. A reserved value must
remain invalid rather than become a meaningful language operation. Executor
and interpreter-entry/exit behavior depends on the chosen runtime architecture.

- [ ] `RESERVED` (17) — Keep reserved; reject as executable input.
- [ ] `INTERPRETER_EXIT` (20) — Define the corresponding runtime boundary; direct opcode support is architecture-dependent.
- [ ] `ENTER_EXECUTOR` (255) — Tier-2 executor/JIT mechanism; optional if executing unspecialized bytecode without JIT.

## Compiler pseudo-ops: no direct FPGA decoder required

These values exceed 255 and cannot fit in an opcode byte. CPython's host
compiler lowers/removes them before producing executable `co_code`. They are
listed to make the upstream inventory complete, not as missing RTL instructions.
If compilation moves onto the FPGA, equivalent compiler behavior will be needed.

- [ ] `ANNOTATIONS_PLACEHOLDER` (256) — compiler-side only.
- [ ] `JUMP` (257) — compiler-side only.
- [ ] `JUMP_IF_FALSE` (258) — compiler-side only.
- [ ] `JUMP_IF_TRUE` (259) — compiler-side only.
- [ ] `JUMP_NO_INTERRUPT` (260) — compiler-side only.
- [ ] `LOAD_CLOSURE` (261) — compiler-side only.
- [ ] `POP_BLOCK` (262) — compiler-side only.
- [ ] `SETUP_CLEANUP` (263) — compiler-side only.
- [ ] `SETUP_FINALLY` (264) — compiler-side only.
- [ ] `SETUP_WITH` (265) — compiler-side only.
- [ ] `STORE_FAST_MAYBE_NULL` (266) — compiler-side only.

## Runtime checklist beyond bytecodes

Full Python compatibility requires a runtime as well as instruction execution.
“100%” must name a Python version, supported platform, resource limits, and
which standard-library, OS, and extension interfaces are in scope. Finite FPGA
memory imposes limits just as a CPU system has finite resources; the current
small fixed capacities are much narrower than a general runtime.

### Code loading and frames

- [x] Preserve supported functions' exact `co_code`, including inline caches.
- [x] Upload a single function or a bounded function bundle and invoke it with
  different runtime integer arguments.
- [x] Save and restore bounded call frames, locals, operands, and return PCs.
- [ ] Load complete code-object metadata: constants, names, variable names,
  flags, cells/free variables, exception tables, and source/line positions.
- [ ] Execute module bodies, classes, comprehensions, lambdas, and dynamic
  `compile`, `eval`, and `exec` within the declared compatibility scope.
- [ ] Provide general frames/stacks, traceback metadata, recursion handling,
  and well-defined memory/resource exhaustion exceptions.

### Objects and memory

- [x] Represent signed 32-bit integer operands and detect addition/subtraction/multiplication/negation overflow.
- [ ] Implement general object values and type identity, including `None`,
  booleans, arbitrary-precision integers, floats, complex values, Unicode,
  bytes/bytearray, tuples, lists, dictionaries, sets/frozensets, slices,
  ranges, memory views, and template/interpolation objects.
- [ ] Implement heap allocation, reference ownership, cyclic garbage collection,
  weak references, finalization, identity, hashing, and equality rules.
- [ ] Implement type objects, instance dictionaries/slots, attribute lookup,
  descriptors, properties, MRO, metaclasses, and special-method dispatch.
- [ ] Implement numeric, sequence, mapping, buffer, iterator, and callable
  protocols, including reflected/in-place operators and `NotImplemented`.

### Exceptions and execution features

- [ ] Implement Python exception objects, raising, matching, chaining,
  traceback propagation, `try`/`except`/`finally`, and exception groups.
- [ ] Implement generators, `yield from`, coroutines, asynchronous generators,
  awaitables, and synchronous/asynchronous context managers.
- [ ] Implement structural pattern matching and deferred annotations/type
  parameters, including their runtime helper behavior.
- [ ] Implement builtin functions/types and dynamic global/builtin namespaces.
- [ ] Implement Python-visible tracing, profiling, monitoring, and inspection
  within the explicitly declared compatibility target.

### Imports, libraries, and the outside world

- [ ] Implement import machinery, module/package state, initialization order,
  relative imports, and import hooks.
- [ ] Supply the standard library and required platform services: files,
  filesystem, clocks, randomness, networking, processes/threads, signals,
  synchronization, and asynchronous I/O where in scope.
- [ ] Choose a native execution path and provide the required CPython C API/ABI
  for C/Rust extensions; bytecode support alone cannot run those binaries.
  See the [native-extension gap](native-extension-gap.md).
- [ ] Define whether the target includes GIL/free-threaded behavior, subinterpreters,
  shared extension state, and platform-dependent APIs; test the chosen contract.
- [ ] If “entirely on the FPGA” includes source compilation, supply a tokenizer,
  parser, compiler, and code loader on-device. The current exporter runs on a host.

## Evidence required to complete an item

- [ ] Validate exporter/loader acceptance and all valid operands for each opcode.
- [ ] Compare results, side effects, exceptions, and stack/frame behavior with
  the pinned CPython interpreter across normal and error cases.
- [ ] Exercise the implementation in RTL and the integrated loader/UART path;
  obtain physical evidence for hardware-specific changes.
- [ ] Expand beyond the current 107-test bounded-subset suite to applicable
  CPython regression tests, recording skips and platform exclusions explicitly.
- [ ] Update this checklist and runtime contracts whenever a supported subset
  changes; never mark generic semantics complete from a single integer example.

## Inventory provenance and maintenance

The names and numeric values above were enumerated from the project's local
CPython **3.14.4**, using `opcode.opmap`, `opcode._specialized_opmap`, and
`dis._nb_ops`. Those private inventory APIs are version-specific. No upstream
opcode implementation is copied here. Status was checked against the current
native validator, RTL decoder, and documented regression coverage.

The authoritative pinned references are
[opcode IDs](https://github.com/python/cpython/blob/v3.14.4/Include/opcode_ids.h),
[opcode metadata](https://github.com/python/cpython/blob/v3.14.4/Lib/_opcode_metadata.py),
[instruction semantics](https://github.com/python/cpython/blob/v3.14.4/Python/bytecodes.c),
and [intrinsic selectors](https://github.com/python/cpython/blob/v3.14.4/Include/internal/pycore_intrinsics.h).
The [dis documentation](https://docs.python.org/3.14/library/dis.html) explains
bytecode, caches, specialization, and pseudo-instructions; the live 3.14 docs
may describe a newer patch release, so the pinned source defines this inventory.

To refresh the name inventory, use the exact pinned interpreter:

```sh
.venv/bin/python - <<'PYCODE'
import opcode
import sys
assert sys.version_info[:3] == (3, 14, 4)
for mapping in (opcode.opmap, opcode._specialized_opmap):
    for name, number in sorted(mapping.items(), key=lambda item: item[1]):
        print(number, name)
PYCODE
```
