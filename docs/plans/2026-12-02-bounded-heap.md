# Bounded heap allocator implementation plan (#159)

Goal: implement GitHub issue #159 ("Runtime task: add a fixed-size bounded
heap allocator with validated handles"), the foundational child of epic #149
(heap allocation, ownership and garbage collection). No dependencies; the
native integer runtime is the baseline.

Deliverable: allocate, release and reuse one fixed-size object slot without
ever accepting a stale handle.

## Scope

In scope:
- `rtl/heap.v` (new): a sixteen-slot pool, one signed 32-bit payload per
  slot. A handle is bits 3..0 slot, bits 19..4 generation, bits 31..20
  reserved zero. Allocation deterministically takes the lowest free slot and
  is born written; READ/WRITE/RELEASE validate slot-allocation plus generation
  (and reserved-zero) before any payload access; RELEASE frees the slot and
  bumps its generation so the handle goes stale.
- Reset policy: hardware reset idempotently returns the pool to the power-on
  state (generation zero, any pulse length); the device RESET command
  (vm_reset) frees every slot and bumps every generation, so same-power-session
  handles cannot survive it. Generations are 16 bits and wrap after 65536
  releases or RESET commands per slot — a documented finite bound.
- Framed service on the native loader: commands 06 HEAP_ALLOC `<i`,
  07 HEAP_READ `<I`, 08 HEAP_WRITE `<Ii`, 09 HEAP_RELEASE `<I`; replies carry
  the handle or payload as four extra bytes. New transport statuses
  HEAP_EXHAUSTED (0B) and BAD_HANDLE (0C). BUSY during execution; exact
  payload lengths enforced; legacy bitstream keeps 06-09 unknown
  (BAD_COMMAND) with the heap module absent there.
- Contract docs: `docs/serial_protocol.md` (commands, statuses, ownership),
  `docs/bytecode-checklist.md` (admitted domain and exclusions).

Out of scope (per issue #159):
- Reference counting (issue #162), variable-size payloads (#163), container
  edges (#190), GC/finalizers (#195-#217), Python MemoryError objects.
- Any opcode consuming the heap; no co_code or existing-opcode changes.

## Verification

- Service-level bench (Verilated cpython_system): the concrete example
  (allocate, read/rewrite, release, refuse the stale handle, reuse under a new
  generation); the sixteen-slot capacity boundary and exhausted state;
  deterministic lowest-free reuse; double release; stale, never-allocated,
  future-generation and malformed handles; RESET generation bump observable
  in handles; BUSY during a run with the allocation surviving it; image and
  constants untouched; payload-length rejections without state change.
- Legacy regression (fpga_system): commands 06-09 stay BAD_COMMAND.
- Full suite, strict full-top Verilator lint, Verilog-2001 board elaboration,
  project-health. Physical verification recorded separately when hardware
  is available.
