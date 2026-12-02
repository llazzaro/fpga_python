# Project health refactoring plan

Goal: resolve all 37 findings from the 2026-12-02 snapshot without suppressions,
threshold changes, loss of tests, or changes to bytecode/transport behavior.

Approach: sequential behavior-preserving refactors at existing responsibility
seams. Paired complexity/cognitive/god-node findings on one function share a
single verified change. Keep main, commit/push each completed refactor.

Constraints: CPython 3.14.4; CP14/CF14 and FPVM remain unchanged; preserve error
priority, instruction counts, output/backpressure semantics and CLI options.
Reports are snapshots, so rerun the default project-health scan after changes
and inspect all findings, including new ones introduced by decomposition.

- [x] Native instruction validator: opcode-specific validation behind validate_code.
- [x] Native bundle reader and compiler: separate directory/definition validation.
- [x] Software VM: separate operand validation, execution, and run control.
- [x] Compiler: dispatch AST forms into focused compilation helpers.
- [x] Decoder: separate delimiters, escaping, and body accumulation.
- [x] CLI: separate parser construction and command handlers/result presentation.
- [x] Python simulation tools: separate action serialization/build freshness and replies.
- [x] C++ system harness: separate script actions, TX checks, and report writing.
- [x] C++ VM harness: separate loading, output handshake, and execution/reporting.
- [x] Physical verification tool: split regression phases, retain hardware requirements.
- [x] Archived verification timeout: record the expected timeout explicitly.
- [x] Tests: organize large suites by behavior, extract UART stimulus helpers,
  simplify negation outcome assertions; keep every existing test discoverable in CI.
- [x] Final default scan: no findings, full suite, strict lint, independent review, CI.

Validation: existing public-behavior regressions guard every refactor; add
regressions for uncovered behavior before altering it. Full suite and strict
RTL lint at final integration. Physical checks are not claimed without a board.

## Results

The default thresholds, providers and source scope were retained. The final
comparison against `c917784` is comparable and reports zero current findings,
with all 37 original findings resolved: 17 complexity, 12 cognitive complexity,
7 god-node candidates and 1 empty-except candidate. No findings were suppressed.

All 127 tests pass (the original 126 plus the RTL-backed physical-verifier
regression). Strict native full-top Verilator 5.054 lint passes. Independent
review found no actionable regressions and confirmed every existing native and
system test method remains discoverable, including all renamed CI classes.

The native validator now dispatches instruction families internally while
CPythonImage.validate remains the public interface. Bundle parsing, software
execution, source compilation, transport framing, CLI commands and simulation
harnesses each keep validation and behavior at focused seams. Large test suites
are grouped by runtime contract, opcode family, loader behavior and reset.
The archived expected-timeout check now records diagnostic evidence.

Physical-board verification and new synthesis/timing measurements were not run.
The physical verification phases were executed against the framed RTL loader.
