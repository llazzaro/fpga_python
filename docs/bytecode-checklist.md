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

The 101 missing ordinary instructions, 24 missing `BINARY_OP` modes and
16 intrinsic selectors each have an implementation issue linked below.
[Browse the native-bytecode backlog](https://github.com/llazzaro/fpga_python/issues?q=is%3Aissue%20is%3Aopen%20label%3Anative-bytecode).
Each issue records runtime prerequisites and validation requirements. Specialized
forms, monitoring forms, reserved/internal entries and compiler pseudo-ops retain
the separate scope decisions described in their sections; they are not included
in this ordinary-instruction implementation backlog.

## Ordinary execution instructions

All ordinary entries are listed in numeric opcode order. Missing entries need
full operand validation, stack effects, object semantics, exception behavior,
and differential tests against CPython, not just a decoder case.

- [ ] `BINARY_SLICE` (1) — [implementation issue #7](https://github.com/llazzaro/fpga_python/issues/7).
- [ ] `BUILD_TEMPLATE` (2) — [implementation issue #8](https://github.com/llazzaro/fpga_python/issues/8).
- [ ] `CALL_FUNCTION_EX` (4) — [implementation issue #9](https://github.com/llazzaro/fpga_python/issues/9).
- [ ] `CHECK_EG_MATCH` (5) — [implementation issue #10](https://github.com/llazzaro/fpga_python/issues/10).
- [ ] `CHECK_EXC_MATCH` (6) — [implementation issue #11](https://github.com/llazzaro/fpga_python/issues/11).
- [ ] `CLEANUP_THROW` (7) — [implementation issue #12](https://github.com/llazzaro/fpga_python/issues/12).
- [ ] `DELETE_SUBSCR` (8) — [implementation issue #13](https://github.com/llazzaro/fpga_python/issues/13).
- [ ] `END_FOR` (9) — [implementation issue #14](https://github.com/llazzaro/fpga_python/issues/14).
- [ ] `END_SEND` (10) — [implementation issue #15](https://github.com/llazzaro/fpga_python/issues/15).
- [ ] `EXIT_INIT_CHECK` (11) — [implementation issue #16](https://github.com/llazzaro/fpga_python/issues/16).
- [ ] `FORMAT_SIMPLE` (12) — [implementation issue #17](https://github.com/llazzaro/fpga_python/issues/17).
- [ ] `FORMAT_WITH_SPEC` (13) — [implementation issue #18](https://github.com/llazzaro/fpga_python/issues/18).
- [ ] `GET_AITER` (14) — [implementation issue #19](https://github.com/llazzaro/fpga_python/issues/19).
- [ ] `GET_ANEXT` (15) — [implementation issue #20](https://github.com/llazzaro/fpga_python/issues/20).
- [ ] `GET_ITER` (16) — [implementation issue #21](https://github.com/llazzaro/fpga_python/issues/21).
- [ ] `GET_LEN` (18) — [implementation issue #22](https://github.com/llazzaro/fpga_python/issues/22).
- [ ] `GET_YIELD_FROM_ITER` (19) — [implementation issue #23](https://github.com/llazzaro/fpga_python/issues/23).
- [ ] `LOAD_BUILD_CLASS` (21) — [implementation issue #24](https://github.com/llazzaro/fpga_python/issues/24).
- [ ] `LOAD_LOCALS` (22) — [implementation issue #25](https://github.com/llazzaro/fpga_python/issues/25).
- [ ] `MAKE_FUNCTION` (23) — [implementation issue #26](https://github.com/llazzaro/fpga_python/issues/26).
- [ ] `MATCH_KEYS` (24) — [implementation issue #27](https://github.com/llazzaro/fpga_python/issues/27).
- [ ] `MATCH_MAPPING` (25) — [implementation issue #28](https://github.com/llazzaro/fpga_python/issues/28).
- [ ] `MATCH_SEQUENCE` (26) — [implementation issue #29](https://github.com/llazzaro/fpga_python/issues/29).
- [x] `NOP` (27) — `NOP 0` is accepted as a no-op.
- [ ] `NOT_TAKEN` (28) — [implementation issue #30](https://github.com/llazzaro/fpga_python/issues/30).
- [ ] `POP_EXCEPT` (29) — [implementation issue #31](https://github.com/llazzaro/fpga_python/issues/31).
- [ ] `POP_ITER` (30) — [implementation issue #32](https://github.com/llazzaro/fpga_python/issues/32).
- [ ] `POP_TOP` (31) — [implementation issue #33](https://github.com/llazzaro/fpga_python/issues/33).
- [ ] `PUSH_EXC_INFO` (32) — [implementation issue #34](https://github.com/llazzaro/fpga_python/issues/34).
- [ ] `PUSH_NULL` (33) — [implementation issue #35](https://github.com/llazzaro/fpga_python/issues/35).
- [ ] `RETURN_GENERATOR` (34) — [implementation issue #36](https://github.com/llazzaro/fpga_python/issues/36).
- [x] `RETURN_VALUE` (35) — Partial: one integer result; bounded frames, no general object return values.
- [ ] `SETUP_ANNOTATIONS` (36) — [implementation issue #37](https://github.com/llazzaro/fpga_python/issues/37).
- [ ] `STORE_SLICE` (37) — [implementation issue #38](https://github.com/llazzaro/fpga_python/issues/38).
- [ ] `STORE_SUBSCR` (38) — [implementation issue #39](https://github.com/llazzaro/fpga_python/issues/39).
- [ ] `TO_BOOL` (39) — [implementation issue #40](https://github.com/llazzaro/fpga_python/issues/40).
- [ ] `UNARY_INVERT` (40) — [implementation issue #41](https://github.com/llazzaro/fpga_python/issues/41).
- [x] `UNARY_NEGATIVE` (41) — **Partial:** zero operand, signed 32-bit integers only; negating `INT_MIN` faults. Generic numeric dispatch and arbitrary-precision results are missing.
- [ ] `UNARY_NOT` (42) — [implementation issue #42](https://github.com/llazzaro/fpga_python/issues/42).
- [ ] `WITH_EXCEPT_START` (43) — [implementation issue #43](https://github.com/llazzaro/fpga_python/issues/43).
- [x] `BINARY_OP` (44) — Partial: arguments 0 (`+`), 5 (`*`) and 10 (`-`) on signed 32-bit integers only; overflow faults. Multiplication retains the full product across 32 extra cycles.
- [ ] `BUILD_INTERPOLATION` (45) — [implementation issue #44](https://github.com/llazzaro/fpga_python/issues/44).
- [ ] `BUILD_LIST` (46) — [implementation issue #45](https://github.com/llazzaro/fpga_python/issues/45).
- [ ] `BUILD_MAP` (47) — [implementation issue #46](https://github.com/llazzaro/fpga_python/issues/46).
- [ ] `BUILD_SET` (48) — [implementation issue #47](https://github.com/llazzaro/fpga_python/issues/47).
- [ ] `BUILD_SLICE` (49) — [implementation issue #48](https://github.com/llazzaro/fpga_python/issues/48).
- [ ] `BUILD_STRING` (50) — [implementation issue #49](https://github.com/llazzaro/fpga_python/issues/49).
- [ ] `BUILD_TUPLE` (51) — [implementation issue #50](https://github.com/llazzaro/fpga_python/issues/50).
- [x] `CALL` (52) — Partial: `CALL 2`, two positional signed 32-bit integers, bundled Python functions only.
- [x] `CALL_INTRINSIC_1` (53) — [implementation issue #51](https://github.com/llazzaro/fpga_python/issues/51). Dispatch rejects selector 0 and out-of-range selectors; selector 5 (`INTRINSIC_UNARY_POSITIVE`, identity on integers) is implemented.
- [x] `CALL_INTRINSIC_2` (54) — [implementation issue #52](https://github.com/llazzaro/fpga_python/issues/52). Dispatch rejects selector 0 and selectors above the defined range; no selector works within the bounded integer subset (CALL_INTRINSIC_2 serves exception-group and type-parameter metadata), so every selector 1..5 is rejected explicitly as unsupported.
- [ ] `CALL_KW` (55) — [implementation issue #53](https://github.com/llazzaro/fpga_python/issues/53).
- [ ] `COMPARE_OP` (56) — [implementation issue #54](https://github.com/llazzaro/fpga_python/issues/54).
- [ ] `CONTAINS_OP` (57) — [implementation issue #55](https://github.com/llazzaro/fpga_python/issues/55).
- [ ] `CONVERT_VALUE` (58) — [implementation issue #56](https://github.com/llazzaro/fpga_python/issues/56).
- [x] `COPY` (59) — **Partial:** positive one-based depth, checked capacity and frame bounds; preserves INTEGER/FUNCTION/NULL tags, no generic object ownership.
- [ ] `COPY_FREE_VARS` (60) — [implementation issue #57](https://github.com/llazzaro/fpga_python/issues/57).
- [ ] `DELETE_ATTR` (61) — [implementation issue #58](https://github.com/llazzaro/fpga_python/issues/58).
- [ ] `DELETE_DEREF` (62) — [implementation issue #59](https://github.com/llazzaro/fpga_python/issues/59).
- [ ] `DELETE_FAST` (63) — [implementation issue #60](https://github.com/llazzaro/fpga_python/issues/60).
- [ ] `DELETE_GLOBAL` (64) — [implementation issue #61](https://github.com/llazzaro/fpga_python/issues/61).
- [ ] `DELETE_NAME` (65) — [implementation issue #62](https://github.com/llazzaro/fpga_python/issues/62).
- [ ] `DICT_MERGE` (66) — [implementation issue #63](https://github.com/llazzaro/fpga_python/issues/63).
- [ ] `DICT_UPDATE` (67) — [implementation issue #64](https://github.com/llazzaro/fpga_python/issues/64).
- [ ] `END_ASYNC_FOR` (68) — [implementation issue #65](https://github.com/llazzaro/fpga_python/issues/65).
- [ ] `EXTENDED_ARG` (69) — [implementation issue #66](https://github.com/llazzaro/fpga_python/issues/66).
- [ ] `FOR_ITER` (70) — [implementation issue #67](https://github.com/llazzaro/fpga_python/issues/67).
- [ ] `GET_AWAITABLE` (71) — [implementation issue #68](https://github.com/llazzaro/fpga_python/issues/68).
- [ ] `IMPORT_FROM` (72) — [implementation issue #69](https://github.com/llazzaro/fpga_python/issues/69).
- [ ] `IMPORT_NAME` (73) — [implementation issue #70](https://github.com/llazzaro/fpga_python/issues/70).
- [ ] `IS_OP` (74) — [implementation issue #71](https://github.com/llazzaro/fpga_python/issues/71).
- [ ] `JUMP_BACKWARD` (75) — [implementation issue #72](https://github.com/llazzaro/fpga_python/issues/72).
- [ ] `JUMP_BACKWARD_NO_INTERRUPT` (76) — [implementation issue #73](https://github.com/llazzaro/fpga_python/issues/73).
- [ ] `JUMP_FORWARD` (77) — [implementation issue #74](https://github.com/llazzaro/fpga_python/issues/74).
- [ ] `LIST_APPEND` (78) — [implementation issue #75](https://github.com/llazzaro/fpga_python/issues/75).
- [ ] `LIST_EXTEND` (79) — [implementation issue #76](https://github.com/llazzaro/fpga_python/issues/76).
- [ ] `LOAD_ATTR` (80) — [implementation issue #77](https://github.com/llazzaro/fpga_python/issues/77).
- [ ] `LOAD_COMMON_CONSTANT` (81) — [implementation issue #78](https://github.com/llazzaro/fpga_python/issues/78).
- [x] `LOAD_CONST` (82) — **Partial:** pushes a signed-int32 constant from the
  device table (uploaded transactionally as `UPLOAD_CONSTANTS`, issue #157);
  the operand is a plain co_consts index with zero inline cache units. Only
  int32 constants are admitted: None/bool/float/string/aggregate constants
  are rejected on the host, and an unpublished table, a missing extent, or a
  stale entry from a shorter replacement faults as `INVALID_ADDRESS` on the
  device, never serving a wrong value silently. CF14 bundles share one device
  table, so LOAD_CONST stays single-image until per-function tables exist.
  First milestone of issue #79; other constant kinds stay excluded.
- [ ] `LOAD_DEREF` (83) — [implementation issue #80](https://github.com/llazzaro/fpga_python/issues/80).
- [x] `LOAD_FAST` (84) — Partial: loads signed 32-bit arguments from local slots 0 or 1.
- [ ] `LOAD_FAST_AND_CLEAR` (85) — [implementation issue #81](https://github.com/llazzaro/fpga_python/issues/81).
- [x] `LOAD_FAST_BORROW` (86) — Partial: local slots 0 or 1; a general object ownership model is missing.
- [x] `LOAD_FAST_BORROW_LOAD_FAST_BORROW` (87) — Partial: fused integer loads from local slots 0 or 1; general borrowing is missing.
- [ ] `LOAD_FAST_CHECK` (88) — [implementation issue #82](https://github.com/llazzaro/fpga_python/issues/82).
- [x] `LOAD_FAST_LOAD_FAST` (89) — Partial: fused integer loads from local slots 0 or 1.
- [ ] `LOAD_FROM_DICT_OR_DEREF` (90) — [implementation issue #83](https://github.com/llazzaro/fpga_python/issues/83).
- [ ] `LOAD_FROM_DICT_OR_GLOBALS` (91) — [implementation issue #84](https://github.com/llazzaro/fpga_python/issues/84).
- [x] `LOAD_GLOBAL` (92) — Partial: statically mapped bundled function references, with NULL call sentinel only.
- [ ] `LOAD_NAME` (93) — [implementation issue #85](https://github.com/llazzaro/fpga_python/issues/85).
- [x] `LOAD_SMALL_INT` (94) — **Partial:** unsigned immediate 0..255 with INTEGER tag and checked stack capacity; no constant pool or general objects.
- [ ] `LOAD_SPECIAL` (95) — [implementation issue #86](https://github.com/llazzaro/fpga_python/issues/86).
- [ ] `LOAD_SUPER_ATTR` (96) — [implementation issue #87](https://github.com/llazzaro/fpga_python/issues/87).
- [ ] `MAKE_CELL` (97) — [implementation issue #88](https://github.com/llazzaro/fpga_python/issues/88).
- [ ] `MAP_ADD` (98) — [implementation issue #89](https://github.com/llazzaro/fpga_python/issues/89).
- [ ] `MATCH_CLASS` (99) — [implementation issue #90](https://github.com/llazzaro/fpga_python/issues/90).
- [ ] `POP_JUMP_IF_FALSE` (100) — [implementation issue #91](https://github.com/llazzaro/fpga_python/issues/91).
- [ ] `POP_JUMP_IF_NONE` (101) — [implementation issue #92](https://github.com/llazzaro/fpga_python/issues/92).
- [ ] `POP_JUMP_IF_NOT_NONE` (102) — [implementation issue #93](https://github.com/llazzaro/fpga_python/issues/93).
- [ ] `POP_JUMP_IF_TRUE` (103) — [implementation issue #94](https://github.com/llazzaro/fpga_python/issues/94).
- [ ] `RAISE_VARARGS` (104) — [implementation issue #95](https://github.com/llazzaro/fpga_python/issues/95).
- [ ] `RERAISE` (105) — [implementation issue #96](https://github.com/llazzaro/fpga_python/issues/96).
- [ ] `SEND` (106) — [implementation issue #97](https://github.com/llazzaro/fpga_python/issues/97).
- [ ] `SET_ADD` (107) — [implementation issue #98](https://github.com/llazzaro/fpga_python/issues/98).
- [ ] `SET_FUNCTION_ATTRIBUTE` (108) — [implementation issue #99](https://github.com/llazzaro/fpga_python/issues/99).
- [ ] `SET_UPDATE` (109) — [implementation issue #100](https://github.com/llazzaro/fpga_python/issues/100).
- [ ] `STORE_ATTR` (110) — [implementation issue #101](https://github.com/llazzaro/fpga_python/issues/101).
- [ ] `STORE_DEREF` (111) — [implementation issue #102](https://github.com/llazzaro/fpga_python/issues/102).
- [x] `STORE_FAST` (112) — **Partial:** INTEGER stores to argument locals 0/1 only; checked depth/tags and CPython fused ordering, including aliases.
- [x] `STORE_FAST_LOAD_FAST` (113) — **Partial:** INTEGER stores to argument locals 0/1 only; checked depth/tags and CPython fused ordering, including aliases.
- [x] `STORE_FAST_STORE_FAST` (114) — **Partial:** INTEGER stores to argument locals 0/1 only; checked depth/tags and CPython fused ordering, including aliases.
- [ ] `STORE_GLOBAL` (115) — [implementation issue #103](https://github.com/llazzaro/fpga_python/issues/103).
- [ ] `STORE_NAME` (116) — [implementation issue #104](https://github.com/llazzaro/fpga_python/issues/104).
- [x] `SWAP` (117) — **Partial:** one-based depth at least two, checked frame bounds; atomically swaps values and INTEGER/FUNCTION/NULL tags.
- [ ] `UNPACK_EX` (118) — [implementation issue #105](https://github.com/llazzaro/fpga_python/issues/105).
- [ ] `UNPACK_SEQUENCE` (119) — [implementation issue #106](https://github.com/llazzaro/fpga_python/issues/106).
- [ ] `YIELD_VALUE` (120) — [implementation issue #107](https://github.com/llazzaro/fpga_python/issues/107).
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
- [ ] `NB_AND` / `&` (argument 1) — [implementation issue #108](https://github.com/llazzaro/fpga_python/issues/108).
- [ ] `NB_FLOOR_DIVIDE` / `//` (argument 2) — [implementation issue #109](https://github.com/llazzaro/fpga_python/issues/109).
- [ ] `NB_LSHIFT` / `<<` (argument 3) — [implementation issue #110](https://github.com/llazzaro/fpga_python/issues/110).
- [ ] `NB_MATRIX_MULTIPLY` / `@` (argument 4) — [implementation issue #111](https://github.com/llazzaro/fpga_python/issues/111).
- [x] `NB_MULTIPLY` / `*` (argument 5) — **Partial:** signed 32-bit integers only, with full-width overflow detection.
- [ ] `NB_REMAINDER` / `%` (argument 6) — [implementation issue #112](https://github.com/llazzaro/fpga_python/issues/112).
- [ ] `NB_OR` / `|` (argument 7) — [implementation issue #113](https://github.com/llazzaro/fpga_python/issues/113).
- [ ] `NB_POWER` / `**` (argument 8) — [implementation issue #114](https://github.com/llazzaro/fpga_python/issues/114).
- [ ] `NB_RSHIFT` / `>>` (argument 9) — [implementation issue #115](https://github.com/llazzaro/fpga_python/issues/115).
- [x] `NB_SUBTRACT` / `-` (argument 10) — **Partial:** signed 32-bit integers only.
- [ ] `NB_TRUE_DIVIDE` / `/` (argument 11) — [implementation issue #116](https://github.com/llazzaro/fpga_python/issues/116).
- [ ] `NB_XOR` / `^` (argument 12) — [implementation issue #117](https://github.com/llazzaro/fpga_python/issues/117).
- [ ] `NB_INPLACE_ADD` / `+=` (argument 13) — [implementation issue #118](https://github.com/llazzaro/fpga_python/issues/118).
- [ ] `NB_INPLACE_AND` / `&=` (argument 14) — [implementation issue #119](https://github.com/llazzaro/fpga_python/issues/119).
- [ ] `NB_INPLACE_FLOOR_DIVIDE` / `//=` (argument 15) — [implementation issue #120](https://github.com/llazzaro/fpga_python/issues/120).
- [ ] `NB_INPLACE_LSHIFT` / `<<=` (argument 16) — [implementation issue #121](https://github.com/llazzaro/fpga_python/issues/121).
- [ ] `NB_INPLACE_MATRIX_MULTIPLY` / `@=` (argument 17) — [implementation issue #122](https://github.com/llazzaro/fpga_python/issues/122).
- [ ] `NB_INPLACE_MULTIPLY` / `*=` (argument 18) — [implementation issue #123](https://github.com/llazzaro/fpga_python/issues/123).
- [ ] `NB_INPLACE_REMAINDER` / `%=` (argument 19) — [implementation issue #124](https://github.com/llazzaro/fpga_python/issues/124).
- [ ] `NB_INPLACE_OR` / `|=` (argument 20) — [implementation issue #125](https://github.com/llazzaro/fpga_python/issues/125).
- [ ] `NB_INPLACE_POWER` / `**=` (argument 21) — [implementation issue #126](https://github.com/llazzaro/fpga_python/issues/126).
- [ ] `NB_INPLACE_RSHIFT` / `>>=` (argument 22) — [implementation issue #127](https://github.com/llazzaro/fpga_python/issues/127).
- [ ] `NB_INPLACE_SUBTRACT` / `-=` (argument 23) — [implementation issue #128](https://github.com/llazzaro/fpga_python/issues/128).
- [ ] `NB_INPLACE_TRUE_DIVIDE` / `/=` (argument 24) — [implementation issue #129](https://github.com/llazzaro/fpga_python/issues/129).
- [ ] `NB_INPLACE_XOR` / `^=` (argument 25) — [implementation issue #130](https://github.com/llazzaro/fpga_python/issues/130).
- [ ] `NB_SUBSCR` / `[]` (argument 26) — [implementation issue #131](https://github.com/llazzaro/fpga_python/issues/131).

### Intrinsic selector checklist

All valid selectors are missing. Selector 0 is invalid and must be rejected
for both intrinsic-call instructions.

- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_PRINT` (selector 1) — [implementation issue #132](https://github.com/llazzaro/fpga_python/issues/132).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_IMPORT_STAR` (selector 2) — [implementation issue #133](https://github.com/llazzaro/fpga_python/issues/133).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_STOPITERATION_ERROR` (selector 3) — [implementation issue #134](https://github.com/llazzaro/fpga_python/issues/134).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_ASYNC_GEN_WRAP` (selector 4) — [implementation issue #135](https://github.com/llazzaro/fpga_python/issues/135).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_UNARY_POSITIVE` (selector 5) — [implementation issue #136](https://github.com/llazzaro/fpga_python/issues/136).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_LIST_TO_TUPLE` (selector 6) — [implementation issue #137](https://github.com/llazzaro/fpga_python/issues/137).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_TYPEVAR` (selector 7) — [implementation issue #138](https://github.com/llazzaro/fpga_python/issues/138).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_PARAMSPEC` (selector 8) — [implementation issue #139](https://github.com/llazzaro/fpga_python/issues/139).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_TYPEVARTUPLE` (selector 9) — [implementation issue #140](https://github.com/llazzaro/fpga_python/issues/140).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_SUBSCRIPT_GENERIC` (selector 10) — [implementation issue #141](https://github.com/llazzaro/fpga_python/issues/141).
- [ ] `CALL_INTRINSIC_1` / `INTRINSIC_TYPEALIAS` (selector 11) — [implementation issue #142](https://github.com/llazzaro/fpga_python/issues/142).
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_PREP_RERAISE_STAR` (selector 1) — [implementation issue #143](https://github.com/llazzaro/fpga_python/issues/143).
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_TYPEVAR_WITH_BOUND` (selector 2) — [implementation issue #144](https://github.com/llazzaro/fpga_python/issues/144).
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_TYPEVAR_WITH_CONSTRAINTS` (selector 3) — [implementation issue #145](https://github.com/llazzaro/fpga_python/issues/145).
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_SET_FUNCTION_TYPE_PARAMS` (selector 4) — [implementation issue #146](https://github.com/llazzaro/fpga_python/issues/146).
- [ ] `CALL_INTRINSIC_2` / `INTRINSIC_SET_TYPEPARAM_DEFAULT` (selector 5) — [implementation issue #147](https://github.com/llazzaro/fpga_python/issues/147).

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
- [x] Load signed-int32 constant tables transactionally on device (issue
  #157's bounds; complete code-object metadata remains open below).
- [ ] Load complete code-object metadata: names, variable names, flags,
  cells/free variables, exception tables, and source/line positions.

Constants can be transported in a versioned typed-constant envelope
(`src/fpga_python/constants.py`) that is separate from and leaves unchanged a
function's `co_code` and inline caches. The envelope is versioned (magic
"CPCT", version 1); each record carries an index/extent, a kind tag, and a
signed int32 value. Only `KIND_INT32` constants are supported in this domain;
bool, None, floats, strings and other CPython constant kinds are rejected.
Bounds: record count and index within [0, MAX_CONSTANTS), value within signed
int32, and at most 227 records per upload frame. Unknown versions, bad magic,
truncated records, extra trailing bytes, out-of-range indexes/values/kinds,
and duplicate extents (indexes) are rejected explicitly, by the host codec and
by the device (transport status INVALID_CONSTANTS).

Device loading (`UPLOAD_CONSTANTS`, command 05, specified in
docs/serial_protocol.md) writes each validated record straight into the native
core's 256-entry constant table while the frame streams in, but the published
bit is cleared on recognition and set only after the whole envelope validates,
so partial, corrupt, timed-out, or rejected uploads never publish. RESET and
hardware reset invalidate the table; a shorter replacement republishes with
its own extents, and the core's per-extent validity bits (dropped on
recognition and reset) keep stale entries unreadable. A busy device rejects
the command without staging or invalidating, and the runnable image is
unaffected by any constants rejection. The custom-operand (non-CP14)
bitstream keeps command 05 unknown. `LOAD_CONST` (82) now executes against
this table for signed-int32 constants (issue #79's first milestone); heap
constants, arbitrary-precision integers, a device-observable record count,
and an object-return UART format remain excluded (see issues #156 and #157).

The native core tracks initialized/unbound state for the two argument locals
with per-frame initialized bits (`local_init`). Both slots are marked
initialized when arguments are provided on every run start and on every CALL;
a STORE_FAST/STORE_FAST_LOAD_FAST/STORE_FAST_STORE_FAST write marks its target
slot initialized. Initialized bits are saved and restored across CALL/RETURN
frame boundaries and cleared on reset. An unbound slot (bit clear) is distinct
from call-NULL (a stack `NULL_VALUE` tag). No opcode in this task faults on an
uninitialized load (that requires LOAD_FAST_CHECK, explicitly excluded here);
the bits are tracked so a future check can consume them. Additional local
slots beyond the existing two are not added (see issue #158).

- [ ] Execute module bodies, classes, comprehensions, lambdas, and dynamic
  `compile`, `eval`, and `exec` within the declared compatibility scope.
- [ ] Provide general frames/stacks, traceback metadata, recursion handling,
  and well-defined memory/resource exhaustion exceptions.

### Objects and memory

- [x] Represent signed 32-bit integer operands and detect addition/subtraction/multiplication/negation overflow.
- [x] Add a fixed-size bounded heap allocator with validated handles (issue
  #159's bounded domain; general heap work remains open below).
- [x] Store and validate builtin object headers and type IDs (issue #160's
  bounded domain; general object work remains open below).
- [x] Box and unbox signed-int32 values in one heap object type (issue
  #161's bounded domain; big integers and dispatch remain open below).
- [x] Implement ownership for boxed integer references (issue #162's
  bounded domain; container edges, cycles, weak references and finalizers
  remain open below).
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

The native device keeps a bounded heap: sixteen fixed-size slots, each holding
one signed 32-bit payload, exposed through the framed service commands
HEAP_ALLOC/HEAP_READ/HEAP_WRITE/HEAP_RELEASE (06-09, specified in
docs/serial_protocol.md). A handle names a slot plus that slot's 16-bit
generation with twelve reserved zero bits; allocation always takes the lowest
free slot, is born written, and reports HEAP_EXHAUSTED when the pool is full
without changing state. READ, WRITE, and RELEASE validate the handle before
any payload access: a released, double-released, never-allocated, malformed,
or generation-mismatched handle reports BAD_HANDLE, and a reused slot is
reachable only through its new generation. The pool is device-global state
that persists across runs and leaves the image, constants, and execution
results untouched; heap commands during execution return BUSY. The RESET
command frees every slot and bumps every generation so same-session handles
cannot survive it, while hardware reset idempotently returns the pool to the
power-on state; generations wrap after 65536 releases or RESET commands per
slot, a documented finite bound. Variable-size payloads, cyclic garbage
collection, weak references, finalizers, and Python MemoryError objects are
excluded (see issues #159/#162; larger payloads are issue #163).

Every live heap slot carries a 16-bit object header: bits 7..0 are its
builtin type ID and bits 15..8 are its 8-bit owner count, claimed by the
ownership work of #162 and born one at every allocation. The builtin type
registry is pinned host-side (`src/fpga_python/object_types.py`) and mirrored
by the device: INTEGER (0), BOOL (1), NONE (2) — the object counterparts of
the #155 value domain under pinned CPython 3.14.4, with later epic #148
children appending float, complex and arbitrary-precision integer IDs.
HEAP_ALLOC `<Bi` (the #159 alloc gained the type byte) admits only
registered types with in-domain payloads (BOOL exactly `int(True)`/`int(False)`,
NONE reserved zero, INTEGER any int32) and reports the BAD_TYPE transport
status otherwise, committing nothing. READ, WRITE, and the new HEAP_TYPE
command validate liveness plus the stored header before any payload access,
so a stale handle or a malformed header is never served; HEAP_TYPE replies
with the slot's type ID and slot index, making identity observable: alias
handles (copies of one handle) share one object — same slot, type, and
payload, with writes through an alias visible through the original — while
distinct live slots never share identity even with equal type and payload.
User-defined classes, inheritance, descriptors, and numeric protocols are
excluded (see issue #160); no opcode reads headers yet.

Boxed signed-int32 values use exactly one heap object type: INTEGER
(issue #161). HEAP_BOX (0B) is checked construction — any int32 value
(boundaries included) becomes a fresh boxed object, born written, in its own
slot; HEAP_UNBOX (0C) is checked access — liveness first, then the stored
header's type, so a stale handle faults BAD_HANDLE and a live BOOL or NONE
object faults BAD_TYPE without ever yielding its payload as an int32.
Identity is explicit: every box is a distinct object, equal value at best,
and no CPython int-interning compatibility is claimed for any value, even
where pinned CPython 3.14.4 reuses one object (observed `int("5") is 5`);
alias copies of one handle preserve that one box's identity with writes and
unboxing interchangeable through either. Allocation failure is the existing
bounded HEAP_EXHAUSTED with nothing committed; immediate integer execution
(argument arithmetic, constant loading) is unchanged and boxes survive runs.
Big integers, arithmetic dispatch on boxes, and any opcode producing or
consuming them remain excluded (see issue #161; arbitrary-precision payloads
are issue #164).

Boxed integer references carry ownership (issue #162): the object header's
high byte is an 8-bit owner count and every heap object is born with exactly
one owner, so a live slot's count is 1..255. HEAP_RETAIN (0D) `<I` adds one
owner to the addressed live object and replies with the new count; a live
object already owned by 255 owners reports the new OWNER_OVERFLOW transport
status with nothing committed, so the bounded count never wraps. HEAP_RELEASE
(09) is the single ownership drop path: it removes one owner, and only the
final owner's release frees the slot and bumps its generation — the reply
shape is unchanged, so a release that leaves other owners is acknowledged
with zero status while the object stays reachable through READ/UNBOX/TYPE.
The count never underflows: reaching zero frees the slot and stales the
handle first, so further releases report BAD_HANDLE, never a negative
count. Any alias copy of a handle retains and releases the same object,
failed or BUSY ownership commands commit nothing, and RESET invalidates
owners with the pool. Ownership applies to every registered type — the
boxed INTEGER example is the pinned path and the shared header mechanism
is the extension point for later types. Container edges, cyclic
collection, weak references, user finalizers, and any opcode consuming
ownership remain excluded (see issue #162; container edges are issues
#184/#190 and later).

The operand-stack value-tag domain distinguishes five tags: `INTEGER`
(arguments, constants, loaded locals, arithmetic results), `FUNCTION`
(a `LOAD_GLOBAL` reference), `NULL_VALUE` (the call-NULL sentinel), `BOOL`
(`True`/`False`) and `NONE` (the `None` singleton). `COPY` and `SWAP` move
the value and its tag atomically, so all five tags retain their identity;
integer arithmetic, stores and returns require `INTEGER` tags and fault on
BOOL/NONE/FUNCTION/NULL_VALUE operands. No supported opcode produces BOOL or
NONE values yet, and generic types, truth-conversion opcodes
and an object-return UART format remain out of scope (see issue #155).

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
- [ ] Expand beyond the current 127-test bounded-subset suite to applicable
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
