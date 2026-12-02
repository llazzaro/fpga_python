// Fixed-size bounded heap allocator with validated generation handles.
// SLOTS entries hold one signed 32-bit payload each; a handle names a slot
// plus that slot's current generation, so a released or reset slot never
// accepts a stale handle. The single-cycle request port serves the framed
// heap service while the device is idle (issue #159, epic #149); reference
// ownership, variable-size payloads and collection are later children.
// Handle layout on the wire: bits 3..0 slot, bits 19..4 generation,
// bits 31..20 reserved and required zero. The generation is 16 bits and
// wraps after 65536 releases or RESET commands of one slot: a handle older
// than that finite window is not distinguishable, a documented bound.
// Hardware reset returns the pool to the power-on state (generation zero,
// clearing idempotently for any pulse length); the device RESET command
// instead frees every slot and bumps each generation so handles issued in
// the same power session can never survive it.
module heap #(parameter integer SLOTS = 16)(
    input wire clk, reset,
    input wire invalidate,
    input wire req,
    input wire [1:0] op,               // 0 ALLOC, 1 READ, 2 WRITE, 3 RELEASE
    input wire [31:0] handle,
    input wire [31:0] value,
    output wire exhausted,             // ALLOC: no free slot in the pool
    output wire live_handle,           // READ/WRITE/RELEASE: handle names a live slot
    output wire [31:0] result          // ALLOC: the new handle; READ: the payload
);
    localparam ALLOC = 2'd0, READ = 2'd1, WRITE = 2'd2, RELEASE = 2'd3;
    reg [SLOTS-1:0] allocated;
    reg [15:0] generation [0:SLOTS-1];
    reg [31:0] payload [0:SLOTS-1];
    integer index, scan;
    // Deterministic startup for simulation; the synchronous resets below are
    // the runtime paths.
    initial begin
        allocated = {SLOTS{1'b0}};
        for (index = 0; index < SLOTS; index = index + 1) begin
            generation[index] = 16'd0;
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
    assign exhausted = no_free;
    assign live_handle = live;
    assign result = (op == ALLOC)
        ? {12'd0, generation[alloc_slot], alloc_slot}
        : payload[req_slot];

    always @(posedge clk) begin
        if (reset) begin
            allocated <= {SLOTS{1'b0}};
            for (index = 0; index < SLOTS; index = index + 1) begin
                generation[index] <= 16'd0;
                payload[index] <= 32'd0;
            end
        end else if (invalidate) begin
            allocated <= {SLOTS{1'b0}};
            for (index = 0; index < SLOTS; index = index + 1)
                generation[index] <= generation[index] + 16'd1;
        end else if (req) begin
            case (op)
                ALLOC: if (!no_free) begin
                    allocated[alloc_slot] <= 1'b1;
                    payload[alloc_slot] <= value;
                end
                READ: begin end
                WRITE: if (live) payload[req_slot] <= value;
                RELEASE: if (live) begin
                    allocated[req_slot] <= 1'b0;
                    generation[req_slot] <= generation[req_slot] + 16'd1;
                end
            endcase
        end
    end
endmodule
