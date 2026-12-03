# Boxed integer ownership implementation plan (#162)

Goal: implement GitHub issue #162 ("Runtime task: implement ownership for
boxed integer references"), a child of epic #149, on top of #161's boxed
int32 objects (done).

Deliverable: duplicating then releasing a boxed integer frees it only
after the final owner is released.

## Scope

In scope:
- The 8-bit owner count claims the object header's reserved flag byte
  (bits 15..8, reserved for exactly this work since #160). Every heap
  object — HEAP_BOX and HEAP_ALLOC alike — is born with exactly one
  owner; a live slot's count is 1..255, so no opcode or service ever
  observes a zero-owner live object.
- One new framed command over the existing heap service (no new RTL
  state beyond the claimed header byte):
  - `0D HEAP_RETAIN <I handle` — add one owner: validated like every
    other handle operation (liveness plus stored header), replies with
    the new owner count as a four-byte word. A live object already
    owned by 255 owners reports the new status OWNER_OVERFLOW (`0E`)
    and commits nothing; the bounded count never wraps.
- `09 HEAP_RELEASE` becomes the single ownership drop path: it
  decrements the owner count, and only the final owner's release frees
  the slot and bumps its generation. The reply shape is unchanged
  (status only); liveness stays observable through READ/UNBOX/TYPE.
  Every pre-#162 observable behavior is preserved: objects released
  once still free immediately, double releases still report
  BAD_HANDLE, and pool reuse still requires the new generation.
- Ownership policies pinned: underflow is unreachable — reaching zero
  frees and stales the handle, so further releases report BAD_HANDLE,
  never a negative count; overflow reports OWNER_OVERFLOW without
  state change; failed or BUSY operations commit nothing; any alias
  copy of a handle retains and releases the same object; ownership
  applies to every registered type (INTEGER, BOOL, NONE) with the
  boxed INTEGER example the pinned path and the shared mechanism the
  extension point for later types.
- RESET invalidates ownership with the pool (generations bump);
  hardware reset returns to the power-on state. Commands 06-0D stay
  BAD_COMMAND on the custom-operand bitstream and BUSY during runs.
- Contract docs: `docs/serial_protocol.md`, `docs/bytecode-checklist.md`,
  and the host command registry in `src/fpga_python/transport.py`.

Out of scope (per issue #162): container edges, cycle collection, weak
references, user finalizers, any opcode consuming ownership, and any
Python-level refcount API beyond the framed service.

## Verification

- Service-level bench: the concrete example (box -7, retain to two
  owners, release and still read -7, release the final owner, stale
  read refused, slot reuse under a new generation); the 255-owner
  boundary with a refused 256th retain committing nothing; stale,
  never-allocated and malformed handles; cross-type retain/release on
  BOOL and NONE showing the extension point; ownership surviving runs
  with retain/release BUSY mid-run; reset invalidation; payload-length
  rejections without state change.
- Legacy regression: commands 06-0D stay BAD_COMMAND on the custom
  core; every pre-#162 heap test passes unchanged (single-owner release
  still frees, double release still BAD_HANDLE).
- Full suite, strict full-top Verilator lint, Verilog-2001 board
  elaboration, project-health. Physical verification recorded
  separately when hardware is available.
