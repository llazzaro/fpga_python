# Open architectural problem: native Python extensions

Status: **open; no native-extension execution architecture has been selected or
validated on Atlys**.

## Problem and impact

The FPGA currently executes a bounded subset of genuine CPython 3.14.4 bytecode
for integer functions. It does not implement CPython's object runtime, native
extension loading, C API or a general-purpose machine-code execution path.
Adding bytecode instructions alone does not provide those capabilities.

Pydantic has both Python code and the Rust-based `pydantic-core` native
extension. The Python portion requires substantial additional runtime features,
including classes, dictionaries, strings, imports and calls. The extension
contains compiled machine instructions and uses Python runtime interfaces; our
bytecode decoder cannot execute it as Python bytecode. These are separate gaps.
See [Pydantic's dependencies](https://pydantic.dev/docs/validation/latest/get-started/install/),
its [native extension build configuration](https://github.com/pydantic/pydantic/blob/main/pydantic-core/Cargo.toml),
and [CPython's extension interface](https://docs.python.org/3.14/extending/extending.html).

This blocks a claim that unchanged Pydantic, and therefore the intended modern
FastAPI stack, can run entirely on Atlys. The successful integer-bytecode demo
does not establish compatibility with either library. Reimplementing selected
validation rules in RTL would not demonstrate execution of Pydantic itself.

## Decisions and evidence needed

- Select a way to execute native code entirely on Atlys. A soft CPU in the FPGA
  is a candidate, with ISA/compiler support, resource use and timing still to
  be checked. No CPU or operating system is assumed to be available today.
- Define the required Python object representation, allocation/lifetime rules,
  errors and ownership across the bytecode/native boundary. An integer-only
  device command is not a CPython extension ABI.
- Establish which CPython C API/ABI the native runtime will support and how
  compiled modules will be loaded, linked or statically integrated.
- Verify the chosen CPU target can build and run the required C/Rust/Python
  bindings. Building an extension for the host computer does not establish
  Atlys compatibility; support for `pydantic-core` remains unproven.

Resolution requires a documented, reproducible tiny compiled extension invoked
from Python on the board, with correct arguments, returned objects, error and
lifetime behavior, plus regression tests. The computer may build/upload the
program and collect output; native function execution must remain on Atlys.
That proof resolves the initial execution-boundary question, not all of
Pydantic's additional dependencies or runtime requirements.

## Independent incremental bytecode work

Keep this architectural problem separate from the next small implementation:
one Python function calls another using CPython's real `CALL` instruction.
That work establishes function lookup, arguments, bounded call frames and return
values. It must continue to preserve actual compiler-generated instruction bytes
and explicitly reject unsupported features.

Python-to-Python calls do not require solving native extensions first and do not
close this problem. Add regression tests for nested/repeated calls, argument and
return handling, frame/stack limits and explicit rejection paths. Later, a tiny
compiled-extension feasibility test can investigate the boundary above before
attempting Pydantic. Full Pydantic/FastAPI compatibility requires separate proof.
