# VM core interface

`rtl/fpga_vm.v` is a board-independent Verilog-2001 stack machine with synchronous instruction-memory reads. No device primitives or generated clocks are required. ISE synthesis and timing closure on the physical FPGA remain separate checks.

Drive all inputs relative to the rising edge of `clk`. Assert `reset` for a rising edge before use. Reset clears runtime state and completion flags but retains instruction RAM. The caller must load a valid program before running; the core has no image-valid bitmap or binary-header parser.

While idle, write each instruction by asserting `load_we` with `load_addr`, `load_opcode`, and `load_operand` for a rising edge. Writes are ignored while running, during reset, or on a start edge. The transport must validate the image structure before writing its instructions. A 256-instruction program uses addresses 0 through 255 and `program_length = 256`.

Pulse `start` while idle with `program_length` and `instruction_budget`. The core captures both values and resets the stack pointer, initialization flags, output state, counters, and PC. Slots and stack entries need no physical clearing because the initialization flags and stack pointer gate all reads. A length outside 1 through 256 finishes immediately with `INVALID_IMAGE`. Budget zero is valid and produces `TIMEOUT` before the first fetch. Starts while busy are ignored.

`busy` remains high until HALT or a fault. `done` and `status` hold until reset or another start. `pc` identifies the stopping instruction or invalid next fetch; `instruction_count` counts valid fetches attempted, including HALT and faults. Checks and numeric status values follow [bytecode.md](bytecode.md).

For output, the core raises `out_valid` with signed `out_data`. It holds both until a subsequent rising edge sees `out_valid && out_ready`. Each such edge emits one integer. The PC remains on PRINT_INT during the stall, and the instruction count increments only once. Output backpressure can stall indefinitely; use a host wall-clock timeout as well as an instruction budget.

`cycle_count` starts at zero on the accepted start edge and increments on every subsequent rising edge that starts with `busy = 1`, including the edge completing execution and all output stalls. It holds after completion and wraps modulo 2**32. A HALT-only image takes three cycles: fetch, decode, and execute. A PRINT_INT takes at least four cycles: fetch, decode, execute/offer, and acceptance. Instruction budget and fetch faults take one cycle at the fetch stage. Invalid image length completes on the start edge with zero cycles.

FETCH reads instruction memory and registers the two stack operands. DECODE registers validation results and computed values; EXECUTE applies the selected operation. This separates stack read multiplexers, arithmetic, and instruction checks from the stack write enables. Instruction counts and fault precedence are unchanged.

Instruction RAM survives reset and loading does not alter previously loaded words beyond the addresses written. The caller must supply the exact new length and prevent execution after a rejected or incomplete upload. The UART loader is responsible for length/checksum validation and image-valid state.

## Framed loader integration

`rtl/fpga_system.v` connects the core to `rtl/serial_loader.v` through a byte interface. Connect the synchronized UART receiver's data/valid/framing-error outputs to `rx_data`, `rx_valid`, and `rx_error`; connect `tx_data`, `tx_valid`, and `tx_ready` to the UART transmitter. The loader implements [serial_protocol.md](serial_protocol.md), including escaping, streaming CRC32 validation, structural image validation, upload acknowledgment, reset, status, ordered output, and completion events.

The loader buffers one decoded frame of at most 2070 bytes while independently transmitting a response or event. It retains the 18-byte transport/image header in registers, packs instruction bytes into a 256-by-64-bit staging block RAM, and accumulates the received checksum separately. After validation, a synchronous RAM read and write stage copy each instruction into VM memory. The host must obey the protocol's one-command-at-a-time rule. A valid upload is copied into instruction RAM only after complete validation. Recognizing an idle UPLOAD invalidates any previous image even if the new frame later fails. A busy UPLOAD leaves the running image intact; its busy state is captured at recognition so completion during the upload cannot make that command acceptable. A run remains active until its DONE event has been transmitted. The image-valid output becomes true only after the last instruction has been written.

The loader prioritizes a buffered command over the next VM event. A validated RESET immediately aborts the VM and suppresses subsequent events from that run, including when the serializer is stalled. Any already-offered outgoing frame finishes before the RESET reply; bytes accepted by the UART cannot be withdrawn. Holding `tx_ready` low stalls the serializer and eventually the VM output; the receiver still accepts a bounded command frame during that stall. Resetting execution does not require the transmitter to resume, but transmitting its acknowledgment does.

`FRAME_TIMEOUT_CYCLES` defaults to 10,000,000 cycles (100 ms at 100 MHz). Override it when using another system clock, and reduce it for simulation. Transport counters use the core's 32-bit counters zero-extended to the protocol's 64-bit fields. STATUS counters describe the last completed run and are cleared on successful RUN, UPLOAD, and RESET.

The core and byte-level integration pass Verilator differential and framed-transport simulations, including the two demo programs, malformed frames/images, output stalls, and reset/rerun. These checks do not establish ISE memory inference, resource utilization, timing closure, UART electrical behavior, or physical Atlys execution.
