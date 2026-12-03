// Fixed-size bounded heap allocator with validated generation handles,
// builtin object headers and reference ownership (issues #159/#160/#162,
// epic #148/#149).
// SLOTS entries hold one signed 32-bit payload plus a 16-bit object header:
// bits 7..0 are the builtin type ID (registered in
// src/fpga_python/object_types.py: INTEGER, BOOL, NONE), bits 15..8 are the
// 8-bit owner count claimed by #162. Every allocation is born with exactly
// one owner, so a live slot's count is 1..255; RETAIN adds one owner and
// RELEASE drops one, freeing the slot only with the final owner, so a
// zero-owner live slot is unreachable.
// A handle names a slot plus that slot's 16-bit generation with twelve
// reserved zero bits, so a released or reset slot never accepts a stale
// handle. The single-cycle request port serves the framed heap service
// while the device is idle; variable-size payloads and collection are
// later children.
// Handle layout: bits 3..0 slot, bits 19..4 generation, bits 31..20 reserved
// zero. Generations wrap after 65536 releases or RESET commands of one slot.
// Hardware reset returns the pool to the power-on state (generation zero,
// clearing idempotently for any pulse length); the device RESET command
// instead frees every slot and bumps each generation so handles issued in
// the same power session can never survive it.
module heap #(parameter integer SLOTS = 16)(
    input wire clk, reset,
    input wire invalidate,
    input wire req,
    input wire [2:0] op,               // 0 ALLOC, 1 READ, 2 WRITE, 3 RELEASE, 4 TYPE
    input wire [31:0] handle,
    input wire [31:0] value,
    input wire [7:0] obj_type,         // ALLOC: requested builtin type ID
    output wire exhausted,             // ALLOC: no free slot in the pool
    output wire live_handle,           // READ/WRITE/RELEASE/TYPE/RETAIN: handle names a live slot
    output wire type_ok,               // ALLOC: requested type and payload fit the registry
    output wire stored_type_ok,         // READ/WRITE/TYPE/RETAIN: the addressed slot's header is well-formed
    output wire [31:0] result,         // ALLOC: the new handle; READ: the payload
    output wire [7:0] slot_type,        // TYPE: the live slot's type ID
    output wire [3:0] slot_index,       // TYPE: the live slot's index, its identity
    output wire [7:0] slot_owners,      // RETAIN: the addressed slot's current owner count
    output wire owner_overflow         // RETAIN: the live slot already has 255 owners
);
    localparam ALLOC = 3'd0, READ = 3'd1, WRITE = 3'd2, RELEASE = 3'd3,
               TYPE = 3'd4, RETAIN = 3'd5;
    localparam TYPE_INTEGER = 8'd0, TYPE_BOOL = 8'd1, TYPE_NONE = 8'd2;
    reg [SLOTS-1:0] allocated;
    reg [15:0] generation [0:SLOTS-1];
    // Object headers: [7:0] builtin type ID, [15:8] the 8-bit owner count
    // (#162): born one, RETAIN adds one, RELEASE drops one and frees at zero.
    reg [15:0] header [0:SLOTS-1];
    reg [31:0] payload [0:SLOTS-1];
    integer index, scan;
    // Deterministic startup for simulation; the synchronous resets below are
    // the runtime paths.
    initial begin
        allocated = {SLOTS{1'b0}};
        for (index = 0; index < SLOTS; index = index + 1) begin
            generation[index] = 16'd0;
            header[index] = 16'd0;
            payload[index] = 32'd0;
        end
    end

    // Allocation always takes the lowest free slot, so pool reuse is
    // deterministic and the framed service replies stay reproducible.
    reg [3:0] alloc_slot;
    always @* begin
        alloc_slot = 4'd0;
        for (scan = SLOTS-1; scan >= 0; scan = scan - 1)
            if (!allocated[scan[3:0]]) alloc_slot = scan[3:0];
    end

    wire no_free = &allocated;
    wire [3:0] req_slot = handle[3:0];
    wire reserved_zero = handle[31:20] == 12'd0;
    wire live = reserved_zero && allocated[req_slot] &&
                handle[19:4] == generation[req_slot];
    // The requested type must be registered and its payload must fit the
    // type's domain: BOOL accepts exactly int(True)/int(False) (0 or 1) and
    // NONE keeps its payload reserved zero. INTEGER admits any int32.
    wire type_registered = obj_type <= TYPE_NONE;
    wire payload_domain_ok = obj_type == TYPE_BOOL ?
            (value == 32'd0 || value == 32'd1) :
            obj_type == TYPE_NONE ? value == 32'd0 :
            obj_type == TYPE_INTEGER ? 1'b1 : 1'b0;
    // Header invariant for the addressed slot: a registered type and a
    // nonzero owner count. It holds by construction (allocation is born
    // with one owner and RELEASE frees at zero before the count could
    // reach it), and every payload or ownership access re-checks it so a
    // malformed header would be refused like a stale handle instead of
    // ever being served.
    wire [15:0] addressed_header = header[req_slot];
    wire [7:0] addressed_owners = addressed_header[15:8];
    wire addressed_ok = addressed_header[7:0] <= TYPE_NONE &&
                        addressed_owners != 8'd0;
    assign exhausted = no_free;
    assign live_handle = live;
    assign type_ok = type_registered && payload_domain_ok;
    assign stored_type_ok = addressed_ok;
    assign result = (op == ALLOC)
        ? {12'd0, generation[alloc_slot], alloc_slot}
        : payload[req_slot];
    assign slot_type = addressed_header[7:0];
    assign slot_index = req_slot;
    assign slot_owners = addressed_owners;
    // Ownership ceiling (issue #162): an object carries at most 255
    // simultaneous owners; the bounded count never wraps, and the refused
    // RETAIN commits nothing.
    assign owner_overflow = live && addressed_owners == 8'd255;

    always @(posedge clk) begin
        if (reset) begin
            allocated <= {SLOTS{1'b0}};
            for (index = 0; index < SLOTS; index = index + 1) begin
                generation[index] <= 16'd0;
                header[index] <= 16'd0;
                payload[index] <= 32'd0;
            end
        end else if (invalidate) begin
            allocated <= {SLOTS{1'b0}};
            for (index = 0; index < SLOTS; index = index + 1)
                generation[index] <= generation[index] + 16'd1;
        end else if (req) begin
            case (op)
                // Every allocation is born with exactly one owner (#162).
                ALLOC: if (!no_free && type_registered && payload_domain_ok) begin
                    allocated[alloc_slot] <= 1'b1;
                    header[alloc_slot] <= {8'd1,obj_type};
                    payload[alloc_slot] <= value;
                end
                READ: begin end
                // Payload writes validate the stored header first; release
                // frees without payload access, so it stays live-gated only,
                // and the ownership decrement trusts the born-one invariant.
                WRITE: if (live && addressed_ok) payload[req_slot] <= value;
                // RELEASE drops one owner: only the final owner's release
                // frees the slot and bumps its generation. The count never
                // underflows — reaching zero frees first, so any further
                // release meets a stale handle and is refused by live.
                RELEASE: if (live) begin
                    if (addressed_owners == 8'd1) begin
                        allocated[req_slot] <= 1'b0;
                        generation[req_slot] <= generation[req_slot] + 16'd1;
                    end else
                        header[req_slot] <= {addressed_owners - 8'd1,
                                            addressed_header[7:0]};
                end
                // RETAIN adds one owner to the addressed live slot; the
                // 255-owner ceiling is refused through owner_overflow.
                RETAIN: if (live && addressed_owners != 8'd255)
                    header[req_slot] <= {addressed_owners + 8'd1,
                                         addressed_header[7:0]};
                TYPE: begin end
                default: begin end
            endcase
        end
    end
endmodule
