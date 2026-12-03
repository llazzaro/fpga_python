# UART loader protocol version 1

This is the wire contract for issue #9, shared by the host transport and RTL loader.
The UART echo image is a separate bring-up image and does not implement this protocol.
UART is 115200 baud, 8 data bits, no parity, one stop bit, idle high. Disable
XON/XOFF and RTS/CTS on the host: every possible byte is binary data. One host
owns the connection and has at most one command awaiting its reply.

## Framing and integrity

A frame is `7e escaped(body) 7e`. Inside the body, replace each `7e` or `7d`
with `7d` followed by that byte XOR `20`. Values here are hexadecimal bytes.
Consecutive delimiters are empty idle frames. Every frame includes its own opening
and closing delimiter; sharing a closing delimiter with the next frame is optional.

The decoded body contains this little-endian header, payload, and checksum:

| Field | Bytes | Meaning |
| --- | --- | --- |
| version | 1 | `1` |
| type | 1 | Command, reply, or event below |
| sequence | 2 | Host-selected transaction identifier |
| payload_length | 2 | Exact payload size, excluding header and checksum |
| payload | 0–2060 | Command-specific data |
| checksum | 4 | CRC-32/ISO-HDLC over the six header bytes plus payload |

The header is Python `struct` format `<BBHH`. CRC is equivalent to
`zlib.crc32(header + payload) & 0xffffffff`, packed as `<I`. Its reflected
polynomial is `edb88320`, initial register `ffffffff`, final XOR `ffffffff`;
the CRC of ASCII `123456789` is `cbf43926`. A decoded frame is at most 2070 bytes.
A receiver must reject excess bytes rather than wrap its buffer index.

A delimiter ends the previous frame and arms the next one. Incomplete escapes,
wrong decoded size, and UART framing errors discard the entire frame. A receiver
abandons an incomplete frame after 100 ms without a byte, clears parser state,
and waits for a delimiter. The host can recover by waiting at least 100 ms and
sending an empty delimiter followed by a complete RESET frame. No command
executes until the closing delimiter and all validation have succeeded.

## Commands

| Type | Name | Payload | Success behavior |
| --- | --- | --- | --- |
| `01` | RESET | empty | Abort execution; clear runnable image, constant table, heap pool, output queue, runtime state and counters |
| `02` | UPLOAD | Complete image, described below | Commit a validated image, then acknowledge |
| `03` | RUN | `<I` instruction budget | Reset VM runtime state, begin loaded program, acknowledge before events |
| `04` | STATUS | empty | Return a consistent snapshot without changing execution |
| `05` | UPLOAD_CONSTANTS | Complete typed-constant envelope, described below | Publish a fully validated constant table, then acknowledge |
| `06` | HEAP_ALLOC | `<Bi` builtin type, initial value | Allocate the lowest free slot with that type header, born written; reply with its handle |
| `07` | HEAP_READ | `<I` handle | Reply with the live slot's payload |
| `08` | HEAP_WRITE | `<Ii` handle, value | Validate the handle, then store the value |
| `09` | HEAP_RELEASE | `<I` handle | Drop one owner: free the slot and bump its generation only when the final owner is released |
| `0A` | HEAP_TYPE | `<I` handle | Reply with the live slot's builtin type ID and slot index |
| `0B` | HEAP_BOX | `<i` value | Construct one fresh boxed-int32 object of the INTEGER type; reply with its handle |
| `0C` | HEAP_UNBOX | `<I` handle | Type-checked access: reply with a boxed INTEGER slot's int32 value |
| `0D` | HEAP_RETAIN | `<I` handle | Add one owner to the live slot's object; reply with the new owner count |

RUN accepts a zero budget, which completes with VM TIMEOUT before executing any
instruction. Each accepted RUN starts from PC zero with empty stack and
uninitialized variables; the loaded image is retained after completion. RESET
instead removes the loaded image and the published constant table. UPLOAD,
UPLOAD_CONSTANTS, RUN, and the heap commands during execution return BUSY.
RESET and STATUS remain available while running. The receiver must service RESET
even if VM output is stalled; unsent events from the interrupted run are discarded.
RESET is effective only after a correctly framed, checksummed command is received.

UPLOAD contains exactly the [version 1 program image](bytecode.md):
`<4sII` header (`FPVM`, image version `1`, instruction count `1..256`), followed by
that many `<II` opcode/operand pairs. Signed operands use their 32-bit two's
complement representation. The complete payload length is `12 + 8*count`.
Reject a wrong magic/version/count/length. Opcode, operand and address semantics
are checked by the executing VM, matching the bytecode contract and permitting
malformed-instruction fault fixtures. Do not silently truncate.

Once an idle receiver recognizes an UPLOAD command header, it invalidates the
previous runnable image before writing any instruction memory. It retains that
invalid state on CRC, length, image validation, framing, or timeout failures.
Only complete validation commits the new instruction count and image-valid bit.
Writes alone must never make a partial image runnable. A busy receiver rejects
UPLOAD without modifying the currently running image. Host tooling must wait for
the successful UPLOAD acknowledgment before issuing RUN.

## Constant tables (command 05)

UPLOAD_CONSTANTS carries the versioned typed-constant envelope from issue
#156 (`src/fpga_python/constants.py`): payload `<4sII` header (magic `CPCT`,
version `1`, record count `0..256`), then that many `<IBi` records
(index/extent, kind, signed int32 value). Only kind `KIND_INT32` (`0`) is supported; every other kind is
rejected. One frame carries at most (2060-12)/9 = 227 records, so a larger
table is refused host-side rather than silently truncated; no multi-frame
splitting exists in version 1.

The device validates each record as it arrives: the index must be below 256,
the kind must be `KIND_INT32`, and no two records may claim the same extent.
Validated records are written directly into the core's constant table while
the frame streams in, but recognition of an idle UPLOAD_CONSTANTS header
clears the published bit first, so no partially written table is ever
observable: a partial, corrupt (bad CRC), timed-out, or rejected upload leaves
the constant table unpublished. Only a complete, fully valid envelope sets the
published bit again; the reply then reports OK. A shorter replacement
publishes its own records; entries beyond the new extent keep stale values
that `LOAD_CONST` (82) cannot read, because the core drops its per-extent
validity bits on recognition and on RESET. RESET and hardware reset clear the
published bit like they clear the image. A busy receiver rejects
UPLOAD_CONSTANTS with BUSY without staging anything or invalidating the
published table. Rejections use INVALID_CONSTANTS (`0A`) and never disturb
the runnable image: RUN keeps working after any rejected constants upload.
On the custom-operand (non-CP14) bitstream this command stays unknown and
returns BAD_COMMAND. Executing `LOAD_CONST` against a missing or dropped
extent faults the run with the VM's INVALID_ADDRESS status; it never serves
a stale or unpublished value.

## Bounded heap (commands 06-0D)

Boxed signed-int32 values (commands 0B/0C, issue #161): INTEGER is the one
heap object type that boxes an int32. HEAP_BOX `<i` is checked construction —
the value is validated against the INTEGER domain (every int32 qualifies,
boundaries included) and the box is born written as a fresh object in its own
slot; HEAP_UNBOX `<I` is checked access — it validates liveness first and
then the stored header's type, so a stale handle reports BAD_HANDLE and a
live BOOL or NONE object reports BAD_TYPE, never its payload. Every box is a
distinct object with equal value at best: two boxes of the same int32 share
no identity, and this runtime makes no CPython int-interning compatibility
claim for any value, even where pinned CPython 3.14.4 reuses one object
(observed: `int("5") is 5`). Alias handles preserve one box's identity:
copies of a handle name the same slot, type and payload, with writes and
unboxing through either alias interchangeable. Allocation failure reports
HEAP_EXHAUSTED and commits nothing; reusing a released slot requires the new
generation's handle. Boxing never disturbs immediate integer execution:
argument arithmetic, constant loading and their results are unchanged, and
boxes survive runs. On the custom-operand bitstream commands 0B-0D stay
unknown and return BAD_COMMAND.

Reference ownership (commands 09/0D, issue #162): the object header's high
byte is an 8-bit owner count, and every heap object — HEAP_BOX and
HEAP_ALLOC alike — is born with exactly one owner, so a live slot's count is
1..255. HEAP_RETAIN `<I` adds one owner to the addressed live object and
replies with the new count as a four-byte word; a live object already owned
by 255 owners reports OWNER_OVERFLOW and commits nothing, so the bounded
count never wraps. HEAP_RELEASE `<I` is the single ownership drop path: it
removes one owner, and only the final owner's release frees the slot and
bumps its generation. A release that leaves other owners is still acknowledged
with zero status — the reply shape is unchanged — and the object stays
reachable through READ/UNBOX/TYPE, so a duplicated then released object
frees only after its final owner is released. The count never underflows:
reaching zero frees the slot and stales the handle first, so any further
release reports BAD_HANDLE, never a negative count. Any alias copy of a
handle retains and releases the same object; ownership applies to every
registered type, with the boxed INTEGER example the pinned path and the
shared mechanism the extension point for later types. Failed retains
(stale, malformed or overflowing) and BUSY ownership commands commit
nothing. Container edges, cyclic collection, weak references and user
finalizers are excluded (see issue #162); no opcode consumes ownership yet.

The native device keeps a fixed pool of sixteen object slots, each holding a
16-bit object header plus one signed 32-bit payload. The header's low byte is
the slot's builtin type ID; its high byte is the 8-bit owner count claimed
by issue #162 and born one at every allocation. The builtin type registry is
pinned in `src/fpga_python/object_types.py`
and mirrored by the device: `INTEGER` (0), `BOOL` (1), `NONE` (2), the object
counterparts of the value domain from issue #155. Later epic #148 children
append float, complex and arbitrary-precision integer types with the next
free IDs; no other type byte is accepted.

A handle is a 32-bit word: bits 3..0 name the slot, bits 19..4 hold the
slot's generation, and bits 31..20 are reserved and must be zero; a handle
with any other shape is malformed and refused. HEAP_ALLOC `<Bi` always takes
the lowest free slot and stores the requested header plus initial payload in
one step. An unregistered type, or a payload that violates its type's domain
(BOOL accepts exactly 0 or 1 as `int(True)`/`int(False)`, NONE keeps its
payload reserved zero, INTEGER admits any int32), reports BAD_TYPE and
commits nothing; a full pool reports HEAP_EXHAUSTED, also changing no state.

Every READ, WRITE, RELEASE, TYPE, and RETAIN validates the handle before any
payload or ownership access: the slot must be allocated and the handle's
generation must equal
the slot's current generation, and payload access additionally re-checks the
stored header (registered type, nonzero owner count) so a malformed header would be
refused like a stale handle instead of ever being served. Releasing the
final owner frees the slot and bumps its generation, so the handle goes stale: a
repeat release, read, or write through it reports BAD_HANDLE, as does any handle
for a never-allocated slot. A reallocated slot is reached only through its
new-generation handle. HEAP_TYPE `<I` replies with the live slot's type ID
and slot index: two copies of one handle are aliases naming the same object
(the same slot, type, and payload, with writes through one visible through
the other), while two distinct live slots never share identity even with
equal type and payload. The 16-bit generation wraps after 65536 releases or
RESET commands of one slot; handles older than that finite window are not
distinguishable.

The pool is device-global state that persists across runs and does not
disturb the image or the constant table. Heap commands during execution
return BUSY without touching the pool. The RESET command frees every slot
and bumps every generation, so no handle issued in the same power session
survives it; hardware reset returns the pool to the power-on state
(generation zero, headers cleared) instead, idempotent for any button press
length. On the custom-operand (non-CP14) bitstream commands 06-0D stay
unknown and return BAD_COMMAND. Container edges, variable-size payloads,
cycle collection, weak references, finalizers, user-defined classes,
inheritance, descriptors, numeric protocols, and Python MemoryError objects
do not exist in this service; allocating is bounded by the fixed pool and
never blocks or partially mutates.

## Replies and events

REPLY (`81`) uses the command's sequence number and payload `<BB`:
original command type, transport status, then the optional STATUS data below.
Only successful STATUS replies have additional data. Failed requests otherwise
have no additional data. A host can discard any event belonging to an old sequence.

| Status | Value | Meaning |
| --- | --- | --- |
| OK | 0 | Accepted |
| BAD_FRAME | 1 | Invalid escaping or incomplete frame |
| BAD_VERSION | 2 | Unsupported wire version |
| BAD_COMMAND | 3 | Unknown command |
| BAD_LENGTH | 4 | Payload/decoded frame size mismatch or limit exceeded |
| BAD_CRC | 5 | Checksum mismatch |
| BUSY | 6 | RUN or UPLOAD while execution is active |
| NO_IMAGE | 7 | RUN without committed image |
| INVALID_IMAGE | 8 | Invalid FPVM program |
| TIMEOUT | 9 | Incomplete frame exceeded inter-byte timeout |
| INVALID_CONSTANTS | `0A` | Invalid typed-constant envelope (magic, version, count, length, index, kind, or duplicate extent) |
| HEAP_EXHAUSTED | `0B` | HEAP_ALLOC with all sixteen slots already live |
| BAD_HANDLE | `0C` | Heap handle is stale, double-released, never allocated, or malformed |
| BAD_TYPE | `0D` | HEAP_ALLOC type is not in the builtin registry, or the payload violates the type's domain |
| OWNER_OVERFLOW | `0E` | HEAP_RETAIN on a live object already owned by 255 owners; nothing is committed |

If corruption prevents reliable recovery of the command and sequence header, the
receiver discards the frame without a reply; the host times out. An error reply
is diagnostic and does not make corrupted header fields trustworthy.

Successful STATUS adds `<BBBBIQQ`:
state, flags byte, last VM status, reserved zero byte, loaded instruction
count, last attempted instruction count, last core cycle count. State values are
EMPTY=0, READY=1, RUNNING=2, DONE=3. The flags byte carries bit 0: valid
runnable image, bit 1: published constant table; all other bits are zero.
Last VM status is `255` when no completed run
exists. Loaded instruction count is zero when no valid image exists. Last counters
are zero until completion and refer to the last completed run, not live execution;
accepting RUN clears them. Counters are unsigned 64-bit on the wire. The current
core zero-extends 32-bit counters; cycle counts wrap modulo 2**32. RESET clears
them and last VM status. Successful UPLOAD puts the system in READY and clears
last-run status/counters. A successful UPLOAD_CONSTANTS publishes the constant
table without touching the image or last-run counters.

OUTPUT (`82`) payload is `<i` (one signed integer). DONE (`83`) is `<BQQ`:
VM status, attempted instruction count, core cycle count. Both carry the RUN
sequence number. After the RUN reply, emit output in program order and exactly
one DONE, including on faults. Do not send DONE ahead of pending output. VM
valid/ready must stall execution when output cannot be buffered. A successful
RESET suppresses future events from the aborted run; bytes already transmitted
cannot be recalled. Host decimal formatting turns OUTPUT value 55 into `55\n`.

VM status values are HALTED=0, OVERFLOW=1, INVALID_OPCODE=2, INVALID_ADDRESS=3,
STACK_UNDERFLOW=4, STACK_OVERFLOW=5, UNINITIALIZED=6, TIMEOUT=7, INVALID_IMAGE=8.
These are separate from transport status values.

## Host deadlines and retry behavior

The host defaults to a configurable 10-second deadline after each request is
written. The maximum image occupies at most 4142 encoded bytes, about
360 ms on the wire at 115200 baud; a host must allow time for that write as well.
The 100 ms receiver timeout is an inter-byte gap, not total frame duration.
The RUN acknowledgment and all its execution events share one wall-clock
deadline. Instruction budgets limit attempted VM instructions, not serial transfer
or output wait time. After a deadline, the host raises an error reporting unknown
board state and does not automatically retry or reset. The operator must reset
the board or explicitly issue RESET before a deliberate fresh run.

Sequence numbers correlate replies; version 1 does not cache or deduplicate
requests. Never blindly retry RUN after a lost acknowledgment: use STATUS to
inspect execution, or RESET and re-upload before a deliberate fresh run. RESET
can be retried. A timed-out UPLOAD must be resent in full after parser recovery.
STATUS polling must tolerate OUTPUT and DONE arriving before its own reply.

## Required loader verification

Verify escaped payload bytes, every checksum failure path, partial/bad/oversized
images, frame timeout and recovery, repeat uploads, budget zero, RESET during RUN,
BUSY rejection, output backpressure, and STATUS snapshots. A rejected upload
followed by RUN must return NO_IMAGE. Demonstrate both `55` and `15` through the
same programmed FPGA configuration before closing hardware integration issue #11.
For constant tables (issue #157), verify the signed int32 example constants
(-1, 256, INT_MIN, INT_MAX) with unchanged code bytes, every INVALID_CONSTANTS
rejection (bad magic/version/count/length, out-of-range or duplicate extents,
unsupported kinds), the one-frame capacity boundary, RESET invalidation, shorter
replacement, and that a busy or rejected upload never disturbs the runnable image.
For the heap service (issues #159/#160/#161), verify the allocate/release/reuse
example, the sixteen-slot capacity boundary, double release, stale and
malformed handles, the RESET generation bump, BUSY during execution, and that
heap commands never disturb the image, constants, or execution results; for
the object headers, also verify each builtin type's domain, unknown types,
the type/identity replies, and that a rejected allocation commits nothing;
for boxed int32, also verify the box/unbox round trip with alias handles,
fresh identity per box (no interning claim), the int32 boundaries, wrong-type
unboxing, allocation failure, and unchanged immediate integer execution;
for ownership (#162), also verify the duplicate-then-release example (the
object frees only with its final owner), the 255-owner OWNER_OVERFLOW
boundary with nothing committed, that stale or malformed retains and BUSY
ownership commands change no state, that reset invalidates owners with the
pool, and that ownership applies to BOOL/NONE objects through the same
mechanism.
