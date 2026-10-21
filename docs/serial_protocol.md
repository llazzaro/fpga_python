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
| `01` | RESET | empty | Abort execution; clear runnable image, output queue, runtime state and counters |
| `02` | UPLOAD | Complete image, described below | Commit a validated image, then acknowledge |
| `03` | RUN | `<I` instruction budget | Reset VM runtime state, begin loaded program, acknowledge before events |
| `04` | STATUS | empty | Return a consistent snapshot without changing execution |

RUN accepts a zero budget, which completes with VM TIMEOUT before executing any
instruction. Each accepted RUN starts from PC zero with empty stack and
uninitialized variables; the loaded image is retained after completion. RESET
instead removes the loaded image. UPLOAD and RUN during execution return BUSY.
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

If corruption prevents reliable recovery of the command and sequence header, the
receiver discards the frame without a reply; the host times out. An error reply
is diagnostic and does not make corrupted header fields trustworthy.

Successful STATUS adds `<BBBBIQQ`:
state, image-valid flag, last VM status, reserved zero byte, loaded instruction
count, last attempted instruction count, last core cycle count. State values are
EMPTY=0, READY=1, RUNNING=2, DONE=3. Last VM status is `255` when no completed run
exists. Loaded instruction count is zero when no valid image exists. Last counters
are zero until completion and refer to the last completed run, not live execution;
accepting RUN clears them. Counters are unsigned 64-bit on the wire. The current
core zero-extends 32-bit counters; cycle counts wrap modulo 2**32. RESET clears
them and last VM status. Successful UPLOAD puts the system in READY and clears
last-run status/counters.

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
