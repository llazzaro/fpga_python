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

- [ ] Native instruction validator: opcode-specific validation behind validate_code.
- [ ] Native bundle reader and compiler: separate directory/definition validation.
- [ ] Software VM: separate operand validation, execution, and run control.
- [ ] Compiler: dispatch AST forms into focused compilation helpers.
- [ ] Decoder: separate delimiters, escaping, and body accumulation.
- [ ] CLI: separate parser construction and command handlers/result presentation.
- [ ] Python simulation tools: separate action serialization/build freshness and replies.
- [ ] C++ system harness: separate script actions, TX checks, and report writing.
- [ ] C++ VM harness: separate loading, output handshake, and execution/reporting.
- [ ] Physical verification tool: split regression phases, retain hardware requirements.
- [ ] Archived verification timeout: record the expected timeout explicitly.
- [ ] Tests: organize large suites by behavior, extract UART stimulus helpers,
  simplify negation outcome assertions; keep every existing test discoverable in CI.
- [ ] Final default scan: no findings, full suite, strict lint, independent review, CI.

Validation: existing public-behavior regressions guard every refactor; add
regressions for uncovered behavior before altering it. Full suite and strict
RTL lint at final integration. Physical checks are not claimed without a board.
