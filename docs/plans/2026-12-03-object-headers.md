# Builtin object headers and type IDs implementation plan (#160)

Goal: implement GitHub issue #160 ("Runtime task: store and validate builtin
object headers and type IDs"), a child of epic #148, on top of #155's value
tags and #159's bounded allocator (both done).

Deliverable: a live heap slot reports its type; a stale handle or unknown
type is rejected.

## Scope

In scope:
- `rtl/heap.v`: every slot gains a 16-bit object header — bits 7..0 builtin
  type ID, bits 15..8 reserved zero flags (later children, e.g. #162
  ownership, may claim them). The request port widens to five operations
  (ALLOC/READ/WRITE/RELEASE/TYPE). ALLOC takes the requested type, admits
  only registered IDs with in-domain payloads, and commits header plus
  payload in one step or nothing. READ/WRITE/TYPE validate liveness plus the
  stored header before any payload access; RELEASE stays live-gated only
  (it frees without payload access).
- Framed service: HEAP_ALLOC becomes `<Bi` (type, initial value; the #159
  `<i` shape is rejected as BAD_LENGTH, not silently reinterpreted), and a
  new command `0A HEAP_TYPE <I` replies with the live slot's type ID and
  slot index. New transport status BAD_TYPE (`0D`). BUSY during execution,
  exact lengths, and legacy BAD_COMMAND preserved for 06-0A.
- Host metadata: `src/fpga_python/object_types.py` pins the registry —
  INTEGER (0), BOOL (1), NONE (2), the object counterparts of the #155
  value domain under pinned CPython 3.14.4 — plus a `type_payload_domain`
  host-side mirror of the device's alloc validation. Later epic #148
  children append float/complex/bigint IDs.
- Contract docs: `docs/serial_protocol.md`, `docs/bytecode-checklist.md`.

Out of scope (per issue #160): user-defined classes, inheritance,
descriptors, numeric protocols; reference counting (#162), variable-size
payloads (#163); any opcode reading headers.

## Verification

- Service-level bench: the concrete example (a live slot reports its type;
  a stale handle is rejected), aliases sharing one identity with
  cross-alias writes visible, distinct equal slots never sharing identity,
  every registry type's domain including the int32 boundaries, unknown types
  and out-of-domain payloads rejected without state change (host mirror
  refusing the same inputs), the old untyped alloc shape rejected by
  length, reset invalidating typed handles, BUSY during a run, image and
  constants isolation, and the legacy BAD_COMMAND regression.
- Registry round-trip and domain unit tests (tests/test_object_types.py)
  pinning the IDs to the CPython 3.14.4 value domain.
- Full suite, strict full-top Verilator lint, Verilog-2001 board elaboration,
  project-health. Physical verification recorded separately when hardware
  is available.
