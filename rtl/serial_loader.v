// Stop-and-wait framed byte transport. UART physical layer is external.
module serial_loader #(parameter integer FRAME_TIMEOUT_CYCLES = 10000000,
                       parameter integer CPYTHON = 0)(
    input wire clk, reset,
    input wire [7:0] rx_data,
    input wire rx_valid, rx_error,
    output reg [7:0] tx_data,
    output reg tx_valid,
    input wire tx_ready,
    output reg vm_reset, vm_start,
    output wire load_we,
    output wire [7:0] load_addr,
    output wire [31:0] load_opcode, load_operand,
    output reg [8:0] program_length,
    output reg [31:0] instruction_budget,
    output reg [31:0] vm_arg0, vm_arg1,
    output reg vm_bundle,
    output wire constant_load_we,
    output wire [7:0] constant_load_addr,
    output wire [31:0] constant_load_value,
    // Published-constant state for the core: constants_valid marks a fully
    // validated UPLOAD_CONSTANTS; constant_map_clear pulses for one cycle when
    // an idle one is recognized, so the core drops stale extent bits before
    // any new record is staged (issue #157/#79 ownership).
    output reg constants_valid,
    output wire constant_map_clear,
    // Bounded heap service (issues #159/#160/#162): one registered request
    // pulse per framed command while the device is idle; the combinational
    // status and result are judged in the following HEAP_SERVICE cycle.
    // heap_slot_owners/heap_owner_overflow serve RETAIN's owner count and
    // 255-owner ceiling.
    output reg heap_req,
    output reg [2:0] heap_op,
    output reg [31:0] heap_handle, heap_value,
    output reg [7:0] heap_type,
    input wire heap_exhausted,
    input wire heap_live_handle,
    input wire heap_type_ok, heap_stored_type_ok,
    input wire [31:0] heap_result,
    input wire [7:0] heap_slot_type,
    input wire [3:0] heap_slot_index,
    input wire [7:0] heap_slot_owners,
    input wire heap_owner_overflow,
    input wire vm_busy, vm_done,
    input wire [3:0] vm_status,
    input wire [31:0] instruction_count, cycle_count,
    input wire out_valid,
    input wire signed [31:0] out_data,
    output wire out_ready,
    output reg image_valid
);
    localparam IDLE=4'd0, UPLOAD=4'd1, CRC_BUILD=4'd2,
               TX_OPEN=4'd3, TX_BODY=4'd4, TX_ESCAPE=4'd5, TX_CLOSE=4'd6,
               UPLOAD_READ=4'd7, UPLOAD_VALIDATE=4'd8, UPLOAD_SETUP=4'd9,
               HEAP_SERVICE=4'd10;
    localparam UPLOAD_CONSTANTS = 8'd5;
    localparam KIND_INT32 = 8'd0;
    localparam CONSTANT_MAGIC = 32'h54435043;   // "CPCT" little-endian
    localparam CONSTANT_VERSION = 32'd1;
    localparam HEAP_ALLOC_CMD = 8'd6, HEAP_READ_CMD = 8'd7,
               HEAP_WRITE_CMD = 8'd8, HEAP_RELEASE_CMD = 8'd9,
               HEAP_TYPE_CMD = 8'd10, HEAP_BOX_CMD = 8'd11,
               HEAP_UNBOX_CMD = 8'd12, HEAP_RETAIN_CMD = 8'd13;
    localparam HEAP_OP_ALLOC = 3'd0, HEAP_OP_READ = 3'd1,
               HEAP_OP_WRITE = 3'd2, HEAP_OP_RELEASE = 3'd3,
               HEAP_OP_TYPE = 3'd4, HEAP_OP_RETAIN = 3'd5;
    localparam HEAP_EXHAUSTED_STATUS = 8'd11, BAD_HANDLE_STATUS = 8'd12,
               BAD_TYPE_STATUS = 8'd13, OWNER_OVERFLOW_STATUS = 8'd14;
    // The one boxed-int32 object type, mirroring object_types.py (#161).
    localparam OBJECT_INTEGER = 8'd0;
    reg [3:0] state;
    // Only the transport and image headers need random access. Instruction
    // bytes are packed during reception into a single-read-port staging RAM.
    reg [7:0] frame [0:17];
    (* ram_style = "block" *) reg [63:0] staging [0:255];
    reg [55:0] instruction_shift;
    reg [63:0] staging_read;
    reg [2:0] staging_byte;
    reg [7:0] staging_address;
    reg [31:0] rx_checksum, received_checksum;
    reg [11:0] rx_count, frame_count;
    reg [15:0] payload_length;
    reg [31:0] rx_crc, frame_crc, gap_count;
    reg rx_active, escaped, frame_pending, consume_frame;
    reg [7:0] rx_fault, frame_fault;
    reg upload_seen;
    reg rx_busy_upload, frame_busy_upload;
    // Typed-constant envelope upload state (see src/fpga_python/constants.py
    // and docs/serial_protocol.md). While an idle UPLOAD_CONSTANTS frame
    // streams in, each 9-byte record is written straight into the VM constant
    // table and checked: index below MAX_CONSTANTS, KIND_INT32 only, and no
    // duplicate extent. Recognition clears the published bit first, so a
    // partial, corrupt, or rejected upload is never observable; the bit is
    // set again only after the complete envelope validates. The table itself
    // lives in the VM; no opcode reads it yet (LOAD_CONST execution is
    // excluded, issue #157).
    reg constant_upload_active, constant_seen, constant_ok;
    reg [31:0] constant_index_accum;
    // The first value byte is the little-endian least significant one; the
    // register accumulates with each newer byte above the last, so after
    // three bytes the fourth completes the field on the wire below.
    reg [23:0] constant_value_accum;
    reg [7:0]  constant_kind_byte;
    reg [3:0]  constant_byte_pos;
    reg [7:0]  constant_stage_count;
    reg [255:0] constant_index_seen;
    // Which framed heap command initiated the current service request; the
    // reply echoes it (BOX shares the alloc op, UNBOX the read op).
    reg [7:0]  heap_cmd;
    wire [7:0] decoded = escaped ? (rx_data ^ 8'h20) : rx_data;

    reg [7:0] packet [0:63];
    reg [5:0] packet_length, packet_total, tx_index, crc_index;
    reg [31:0] tx_crc;
    reg [8:0] upload_index, upload_count;
    reg [8:0] upload_length;
    reg upload_bundle;
    reg [15:0] command_seq, run_seq;
    reg run_active;
    reg [7:0] last_status;
    reg [31:0] last_instructions, last_cycles;
    wire [15:0] incoming_seq = frame_count >= 12'd4 ? {frame[3],frame[2]} : 16'd0;
    wire [7:0] incoming_command = frame_count >= 12'd2 ? frame[1] : 8'd0;
    wire [15:0] incoming_length = {frame[5],frame[4]};

    // Blocking assignments are required for local combinational function work.
    /* verilator lint_off BLKSEQ */
    function [31:0] crc_byte;
        input [31:0] crc;
        input [7:0] data;
        reg [31:0] work;
        integer bit_number;
        begin
            work = crc ^ {24'd0,data};
            for (bit_number=0; bit_number<8; bit_number=bit_number+1)
                work = work[0] ? (work >> 1) ^ 32'hedb88320 : work >> 1;
            crc_byte = work;
        end
    endfunction
    /* verilator lint_on BLKSEQ */

    function [31:0] frame_word;
        input [4:0] offset;
        begin
            frame_word = {frame[offset+5'd3],frame[offset+5'd2],
                          frame[offset+5'd1],frame[offset]};
        end
    endfunction

    assign load_we = state == UPLOAD;
    assign load_addr = upload_index[7:0];
    assign load_opcode = staging_read[31:0];
    assign load_operand = staging_read[63:32];
    // Constant table write port: one record per completed 9-byte group during
    // an idle UPLOAD_CONSTANTS reception. Out-of-range indexes never write.
    assign constant_load_we = !reset && rx_valid && rx_active && !frame_pending &&
        rx_data != 8'h7e && !(rx_data == 8'h7d && !escaped) &&
        rx_count >= 12'd18 && rx_count < 12'd2066 &&
        {4'd0,rx_count} < 16'd6 + payload_length && constant_upload_active &&
        constant_byte_pos == 4'd8 && constant_index_accum[31:8] == 24'd0;
    assign constant_load_addr = constant_index_accum[7:0];
    // One-cycle recognition pulse: drops the core's per-extent validity bits
    // before the newly recognized frame can stage any record.
    assign constant_map_clear = constant_seen;    // Value fields are little-endian: after three bytes the register holds
    // them ordered, so the final (most significant) byte completes the value
    // combinationally here.
    assign constant_load_value = {decoded,constant_value_accum};
    wire staging_write = !reset && rx_valid && rx_active && !frame_pending &&
        rx_data != 8'h7e && !(rx_data == 8'h7d && !escaped) &&
        rx_count >= 12'd18 && rx_count < 12'd2066 &&
        {4'd0,rx_count} < 16'd6 + payload_length && !constant_upload_active &&
        staging_byte == 3'd7;
    // Separate clocked RAM process, no array reset or asynchronous read ports:
    // XST can infer Spartan-6 block RAM rather than thousands of FFs/muxes.
    always @(posedge clk) begin
        if (staging_write)
            staging[staging_address] <= {decoded,instruction_shift};
        staging_read <= staging[upload_index[7:0]];
    end
    assign out_ready = state == IDLE && !frame_pending && run_active && out_valid;

    // One complete receive frame can queue while a reply/event is transmitting.
    // A compliant host waits for REPLY before sending its next command.
    always @(posedge clk) begin
        if (reset) begin
            rx_count <= 0; frame_count <= 0; payload_length <= 0;
            rx_crc <= 32'hffffffff; frame_crc <= 0; gap_count <= 0;
            rx_checksum <= 0; received_checksum <= 0;
            instruction_shift <= 0; staging_byte <= 0; staging_address <= 0;
            rx_active <= 0; escaped <= 0; frame_pending <= 0;
            rx_fault <= 0; frame_fault <= 0; upload_seen <= 0;
            rx_busy_upload <= 0; frame_busy_upload <= 0;
            constant_upload_active <= 0; constant_seen <= 0; constant_ok <= 1'b1;
            constant_index_accum <= 0; constant_kind_byte <= 0;
            constant_value_accum <= 24'd0; constant_byte_pos <= 0;
            constant_stage_count <= 0; constant_index_seen <= 256'd0;
        end else begin
            upload_seen <= 0;
            constant_seen <= 0;
            if (consume_frame) frame_pending <= 0;
            if (rx_active && (rx_count != 0 || escaped || rx_fault != 0) && !frame_pending) begin
                if (gap_count >= FRAME_TIMEOUT_CYCLES-1) begin
                    frame_pending <= 1; frame_count <= rx_count;
                    frame_fault <= 8'd9; frame_crc <= rx_crc ^ 32'hffffffff;
                    received_checksum <= rx_checksum;
                    frame_busy_upload <= rx_busy_upload;
                    rx_active <= 0; rx_count <= 0; escaped <= 0;
                    constant_upload_active <= 0;
                    gap_count <= 0;
                end else gap_count <= gap_count + 32'd1;
            end
            if (rx_error && rx_active && !frame_pending) rx_fault <= 8'd1;
            if (rx_valid) begin
                gap_count <= 0;
                if (rx_data == 8'h7e) begin
                    if (rx_active && !frame_pending && (rx_count != 0 || rx_fault != 0)) begin
                        frame_pending <= 1;
                        frame_count <= rx_count;
                        frame_fault <= escaped ? 8'd1 : rx_fault;
                        frame_crc <= rx_crc ^ 32'hffffffff;
                        received_checksum <= rx_checksum;
                        frame_busy_upload <= rx_busy_upload;
                    end
                    rx_active <= 1; rx_count <= 0; escaped <= 0;
                    rx_crc <= 32'hffffffff; rx_fault <= 0; payload_length <= 0;
                    rx_busy_upload <= 0;
                    rx_checksum <= 0; instruction_shift <= 0;
                    staging_byte <= 0; staging_address <= 0;
                    // A delimiter ends any in-flight constant reception; the
                    // validation evidence (ok flag, record count, extent map)
                    // must survive until the completed frame is judged at IDLE,
                    // so only the active flag is cleared here. The evidence is
                    // reset by the first data byte of the next frame instead.
                    constant_upload_active <= 0;
                end else if (rx_active && !frame_pending) begin
                    if (rx_data == 8'h7d && !escaped) escaped <= 1;
                    else begin
                        if (escaped && rx_data != 8'h5d && rx_data != 8'h5e)
                            rx_fault <= 8'd1;
                        escaped <= 0;
                        if (rx_count < 12'd2070) begin
                            if (rx_count == 12'd0) begin
                                // First data byte of a new frame: fresh constant
                                // validation state for whatever follows.
                                constant_ok <= 1'b1;
                                constant_index_accum <= 0; constant_kind_byte <= 0;
                                constant_value_accum <= 24'd0; constant_byte_pos <= 0;
                                constant_stage_count <= 0; constant_index_seen <= 256'd0;
                            end
                            if (rx_count < 12'd18) frame[rx_count[4:0]] <= decoded;
                            if (rx_count >= 12'd18 && rx_count < 12'd2066 &&
                                {4'd0,rx_count} < 16'd6 + payload_length) begin
                                if (constant_upload_active) begin
                                    // Constant record bytes: index (4 LE) + kind (1) + value (4 LE).
                                    // The first byte lands in the LSB, so each field is complete
                                    // in little-endian order after its final byte.
                                    case (constant_byte_pos)
                                        4'd0,4'd1,4'd2,4'd3:
                                            constant_index_accum <= {decoded,constant_index_accum[31:8]};
                                        4'd4: constant_kind_byte <= decoded;
                                        default:
                                            constant_value_accum <= {decoded,constant_value_accum[23:8]};
                                    endcase
                                    constant_byte_pos <= constant_byte_pos + 4'd1;
                                    if (constant_byte_pos == 4'd8) begin
                                        // Record complete: the index must stay below
                                        // MAX_CONSTANTS, the kind must be KIND_INT32, and no
                                        // earlier record may claim the same extent. The
                                        // finished value is captured combinationally by
                                        // constant_load_we in the same cycle.
                                        constant_ok <= constant_ok &&
                                            constant_index_accum[31:8] == 24'd0 &&
                                            constant_kind_byte == KIND_INT32 &&
                                            !constant_index_seen[constant_index_accum[7:0]];
                                        constant_index_seen[constant_index_accum[7:0]] <= 1'b1;
                                        constant_index_accum <= 0;
                                        constant_kind_byte <= 0;
                                        constant_value_accum <= 24'd0;
                                        constant_byte_pos <= 0;
                                        constant_stage_count <= constant_stage_count + 8'd1;
                                    end
                                end else begin
                                    instruction_shift <= {decoded,instruction_shift[55:8]};
                                    staging_byte <= staging_byte + 3'd1;
                                    if (staging_byte == 3'd7) staging_address <= staging_address + 8'd1;
                                end
                            end
                            if ({4'd0,rx_count} >= 16'd6 + payload_length &&
                                {4'd0,rx_count} < 16'd10 + payload_length)
                                rx_checksum <= {decoded,rx_checksum[31:8]};
                            if (rx_count < 12'd6 || {4'd0,rx_count} < 16'd6 + payload_length)
                                rx_crc <= crc_byte(rx_crc,decoded);
                            if (rx_count == 12'd1 && decoded == 8'd2) begin
                                rx_busy_upload <= vm_busy || run_active;
                                if (!vm_busy && !run_active) upload_seen <= 1;
                            end
                            if (rx_count == 12'd1 && decoded == UPLOAD_CONSTANTS && CPYTHON != 0) begin
                                // Recognition mirrors UPLOAD: a busy device rejects without
                                // staging or invalidating; an idle one stages records and
                                // drops the previously published table first.
                                rx_busy_upload <= vm_busy || run_active;
                                if (!vm_busy && !run_active) begin
                                    constant_seen <= 1;
                                    constant_upload_active <= 1;
                                end
                            end
                            if (rx_count == 12'd4) payload_length[7:0] <= decoded;
                            if (rx_count == 12'd5) payload_length[15:8] <= decoded;
                            rx_count <= rx_count + 12'd1;
                        end else rx_fault <= 8'd4;
                    end
                end
            end
        end
    end

    task begin_packet;
        input [7:0] kind;
        input [15:0] sequence_number;
        input [5:0] payload_size;
        begin
            packet[0] <= 8'd1; packet[1] <= kind;
            packet[2] <= sequence_number[7:0]; packet[3] <= sequence_number[15:8];
            packet[4] <= {2'd0,payload_size}; packet[5] <= 0;
            packet_length <= payload_size + 6'd6;
            crc_index <= 0; tx_crc <= 32'hffffffff; state <= CRC_BUILD;
        end
    endtask

    task reply;
        input [7:0] command;
        input [15:0] sequence_number;
        input [7:0] transport_status;
        begin
            begin_packet(8'h81,sequence_number,6'd2);
            packet[6] <= command; packet[7] <= transport_status;
        end
    endtask

    task packet_word;
        input [5:0] offset;
        input [31:0] value;
        begin
            packet[offset] <= value[7:0]; packet[offset+6'd1] <= value[15:8];
            packet[offset+6'd2] <= value[23:16]; packet[offset+6'd3] <= value[31:24];
        end
    endtask

    always @* begin
        tx_valid = 1'b0; tx_data = 8'd0;
        case (state)
            TX_OPEN, TX_CLOSE: begin tx_valid = 1; tx_data = 8'h7e; end
            TX_BODY: begin
                tx_valid = 1;
                tx_data = (packet[tx_index] == 8'h7e || packet[tx_index] == 8'h7d)
                        ? 8'h7d : packet[tx_index];
            end
            TX_ESCAPE: begin tx_valid = 1; tx_data = packet[tx_index] ^ 8'h20; end
            default: begin end
        endcase
    end

    always @(posedge clk) begin
        if (reset) begin
            state <= IDLE; vm_reset <= 0; vm_start <= 0; consume_frame <= 0;
            program_length <= 0; instruction_budget <= 0; image_valid <= 0;
            vm_arg0 <= 0; vm_arg1 <= 0; upload_length <= 0;
            vm_bundle <= 0; upload_bundle <= 0;
            packet_length <= 0; packet_total <= 0; tx_index <= 0; crc_index <= 0;
            tx_crc <= 0; upload_index <= 0; upload_count <= 0;
            command_seq <= 0; run_seq <= 0; run_active <= 0;
            last_status <= 8'hff; last_instructions <= 0; last_cycles <= 0;
            constants_valid <= 0;
            heap_req <= 0; heap_op <= HEAP_OP_ALLOC; heap_cmd <= HEAP_ALLOC_CMD;
            heap_handle <= 0; heap_value <= 0; heap_type <= 8'd0;
        end else begin
            vm_reset <= 0; vm_start <= 0; consume_frame <= 0;
            heap_req <= 0;
            // The accepted start pulse reaches the core on this edge; ignore
            // a sticky done flag from the preceding run until it is cleared.
            if (run_active && vm_done && !vm_start) begin
                last_status <= {4'd0,vm_status};
                last_instructions <= instruction_count; last_cycles <= cycle_count;
            end
            case (state)
                IDLE: begin
                    if (frame_pending && !consume_frame) begin
                        consume_frame <= 1;
                        command_seq <= incoming_seq;
                        if (frame_fault != 0)
                            reply(incoming_command,incoming_seq,frame_fault);
                        else if (frame_count < 12'd10)
                            reply(incoming_command,incoming_seq,8'd1);
                        else if (incoming_length > 16'd2060 || {4'd0,frame_count} != 16'd10 + incoming_length)
                            reply(incoming_command,incoming_seq,8'd4);
                        else if (frame_crc != received_checksum)
                            reply(incoming_command,incoming_seq,8'd5);
                        else if (frame[0] != 8'd1)
                            reply(incoming_command,incoming_seq,8'd2);
                        else case (incoming_command)
                            8'd1: begin
                                if (incoming_length != 0) reply(8'd1,incoming_seq,8'd4);
                                else begin
                                    vm_reset <= 1; image_valid <= 0; program_length <= 0;
                                    constants_valid <= 0;
                                    vm_bundle <= 0;
                                    run_active <= 0; last_status <= 8'hff;
                                    last_instructions <= 0; last_cycles <= 0;
                                    reply(8'd1,incoming_seq,8'd0);
                                end
                            end
                            8'd2: begin
                                if (frame_busy_upload || vm_busy || run_active) reply(8'd2,incoming_seq,8'd6);
                                else begin
                                    consume_frame <= 0;
                                    state <= UPLOAD_VALIDATE;
                                end
                            end
                            UPLOAD_CONSTANTS: begin
                                // UPLOAD_CONSTANTS: publish the staged table only when the
                                // whole versioned typed-constant envelope validated. The
                                // custom-operand core has no constant table, so command 5
                                // stays unknown there (BAD_COMMAND, preserved legacy).
                                if (CPYTHON == 0) reply(8'd5,incoming_seq,8'd3);
                                else if (frame_busy_upload || vm_busy || run_active)
                                    reply(8'd5,incoming_seq,8'd6);
                                else if (incoming_length < 16'd12 ||
                                    frame_word(5'd6) != CONSTANT_MAGIC ||
                                    frame_word(5'd10) != CONSTANT_VERSION ||
                                    frame_word(5'd14) > 32'd256 ||
                                    {16'd0,incoming_length} != 32'd12 + frame_word(5'd14)*32'd9 ||
                                    !constant_ok ||
                                    {24'd0,constant_stage_count} != frame_word(5'd14))
                                    reply(8'd5,incoming_seq,8'd10);
                                else begin
                                    constants_valid <= 1;
                                    reply(8'd5,incoming_seq,8'd0);
                                end
                            end
                            HEAP_ALLOC_CMD: begin
                                // HEAP_ALLOC <Bi type,value>: the lowest free
                                // slot is born written with the requested
                                // builtin type header; a full pool reports
                                // HEAP_EXHAUSTED and an unregistered type or
                                // out-of-domain payload reports BAD_TYPE,
                                // both without changing any state.
                                if (CPYTHON == 0) reply(HEAP_ALLOC_CMD,incoming_seq,8'd3);
                                else if (incoming_length != 16'd5) reply(HEAP_ALLOC_CMD,incoming_seq,8'd4);
                                else if (vm_busy || run_active) reply(HEAP_ALLOC_CMD,incoming_seq,8'd6);
                                else begin
                                    heap_op <= HEAP_OP_ALLOC; heap_cmd <= HEAP_ALLOC_CMD;
                                    heap_handle <= 32'd0;
                                    heap_type <= frame[6];
                                    heap_value <= frame_word(5'd7);
                                    heap_req <= 1; state <= HEAP_SERVICE;
                                end
                            end
                            HEAP_READ_CMD: begin
                                // HEAP_READ <I handle>: payload of a live slot.
                                if (CPYTHON == 0) reply(HEAP_READ_CMD,incoming_seq,8'd3);
                                else if (incoming_length != 16'd4) reply(HEAP_READ_CMD,incoming_seq,8'd4);
                                else if (vm_busy || run_active) reply(HEAP_READ_CMD,incoming_seq,8'd6);
                                else begin
                                    heap_op <= HEAP_OP_READ; heap_cmd <= HEAP_READ_CMD;
                                    heap_handle <= frame_word(5'd6);
                                    heap_value <= 32'd0;
                                    heap_type <= 8'd0;
                                    heap_req <= 1; state <= HEAP_SERVICE;
                                end
                            end
                            HEAP_WRITE_CMD: begin
                                // HEAP_WRITE <Ii handle,value>: validated
                                // before any payload write.
                                if (CPYTHON == 0) reply(HEAP_WRITE_CMD,incoming_seq,8'd3);
                                else if (incoming_length != 16'd8) reply(HEAP_WRITE_CMD,incoming_seq,8'd4);
                                else if (vm_busy || run_active) reply(HEAP_WRITE_CMD,incoming_seq,8'd6);
                                else begin
                                    heap_op <= HEAP_OP_WRITE; heap_cmd <= HEAP_WRITE_CMD;
                                    heap_handle <= frame_word(5'd6);
                                    heap_value <= frame_word(5'd10);
                                    heap_type <= 8'd0;
                                    heap_req <= 1; state <= HEAP_SERVICE;
                                end
                            end
                            HEAP_RELEASE_CMD: begin
                                // HEAP_RELEASE <I handle>: frees the slot and
                                // bumps its generation, so the handle goes
                                // stale; a repeat release reports BAD_HANDLE.
                                if (CPYTHON == 0) reply(HEAP_RELEASE_CMD,incoming_seq,8'd3);
                                else if (incoming_length != 16'd4) reply(HEAP_RELEASE_CMD,incoming_seq,8'd4);
                                else if (vm_busy || run_active) reply(HEAP_RELEASE_CMD,incoming_seq,8'd6);
                                else begin
                                    heap_op <= HEAP_OP_RELEASE; heap_cmd <= HEAP_RELEASE_CMD;
                                    heap_handle <= frame_word(5'd6);
                                    heap_value <= 32'd0;
                                    heap_type <= 8'd0;
                                    heap_req <= 1; state <= HEAP_SERVICE;
                                end
                            end
                            HEAP_BOX_CMD: begin
                                // HEAP_BOX <i value>: construct one boxed
                                // int32 object of the INTEGER heap type. The
                                // value is checked against that type's domain
                                // (any int32) and the box is born written;
                                // every box is a fresh object with its own
                                // slot, never interned.
                                if (CPYTHON == 0) reply(HEAP_BOX_CMD,incoming_seq,8'd3);
                                else if (incoming_length != 16'd4) reply(HEAP_BOX_CMD,incoming_seq,8'd4);
                                else if (vm_busy || run_active) reply(HEAP_BOX_CMD,incoming_seq,8'd6);
                                else begin
                                    heap_op <= HEAP_OP_ALLOC; heap_cmd <= HEAP_BOX_CMD;
                                    heap_type <= OBJECT_INTEGER;
                                    heap_handle <= 32'd0;
                                    heap_value <= frame_word(5'd6);
                                    heap_req <= 1; state <= HEAP_SERVICE;
                                end
                            end
                            HEAP_UNBOX_CMD: begin
                                // HEAP_UNBOX <I handle>: type-checked access to
                                // a boxed int32; a stale handle reports
                                // BAD_HANDLE and a live non-INTEGER object
                                // reports BAD_TYPE, never its payload.
                                if (CPYTHON == 0) reply(HEAP_UNBOX_CMD,incoming_seq,8'd3);
                                else if (incoming_length != 16'd4) reply(HEAP_UNBOX_CMD,incoming_seq,8'd4);
                                else if (vm_busy || run_active) reply(HEAP_UNBOX_CMD,incoming_seq,8'd6);
                                else begin
                                    heap_op <= HEAP_OP_READ; heap_cmd <= HEAP_UNBOX_CMD;
                                    heap_handle <= frame_word(5'd6);
                                    heap_value <= 32'd0;
                                    heap_type <= 8'd0;
                                    heap_req <= 1; state <= HEAP_SERVICE;
                                end
                            end
                            HEAP_RETAIN_CMD: begin
                                // HEAP_RETAIN <I handle>: add one owner to the
                                // live slot's object (#162). The reply reports
                                // the new owner count; a live object already
                                // owned by 255 owners reports OWNER_OVERFLOW
                                // with nothing committed, so the bounded
                                // count never wraps.
                                if (CPYTHON == 0) reply(HEAP_RETAIN_CMD,incoming_seq,8'd3);
                                else if (incoming_length != 16'd4) reply(HEAP_RETAIN_CMD,incoming_seq,8'd4);
                                else if (vm_busy || run_active) reply(HEAP_RETAIN_CMD,incoming_seq,8'd6);
                                else begin
                                    heap_op <= HEAP_OP_RETAIN; heap_cmd <= HEAP_RETAIN_CMD;
                                    heap_handle <= frame_word(5'd6);
                                    heap_value <= 32'd0;
                                    heap_type <= 8'd0;
                                    heap_req <= 1; state <= HEAP_SERVICE;
                                end
                            end
                            HEAP_TYPE_CMD: begin
                                // HEAP_TYPE <I handle>: a live slot reports its
                                // builtin type ID and its slot index, so alias
                                // handles share one identity while distinct
                                // live slots never do.
                                if (CPYTHON == 0) reply(HEAP_TYPE_CMD,incoming_seq,8'd3);
                                else if (incoming_length != 16'd4) reply(HEAP_TYPE_CMD,incoming_seq,8'd4);
                                else if (vm_busy || run_active) reply(HEAP_TYPE_CMD,incoming_seq,8'd6);
                                else begin
                                    heap_op <= HEAP_OP_TYPE; heap_cmd <= HEAP_TYPE_CMD;
                                    heap_handle <= frame_word(5'd6);
                                    heap_value <= 32'd0;
                                    heap_type <= 8'd0;
                                    heap_req <= 1; state <= HEAP_SERVICE;
                                end
                            end
                            8'd3: begin
                                if (incoming_length != ((CPYTHON != 0) ? 16'd12 : 16'd4)) reply(8'd3,incoming_seq,8'd4);
                                else if (vm_busy || run_active) reply(8'd3,incoming_seq,8'd6);
                                else if (!image_valid) reply(8'd3,incoming_seq,8'd7);
                                else begin
                                    instruction_budget <= frame_word(5'd6); vm_start <= 1;
                                    if (CPYTHON != 0) begin
                                        vm_arg0 <= frame_word(5'd10); vm_arg1 <= frame_word(5'd14);
                                    end
                                    run_active <= 1; run_seq <= incoming_seq;
                                    last_status <= 8'hff; last_instructions <= 0; last_cycles <= 0;
                                    reply(8'd3,incoming_seq,8'd0);
                                end
                            end
                            8'd4: begin
                                if (incoming_length != 0) reply(8'd4,incoming_seq,8'd4);
                                else begin
                                    reply(8'd4,incoming_seq,8'd0);
                                    begin_packet(8'h81,incoming_seq,6'd26);
                                    packet[8] <= vm_busy ? 8'd2 : (last_status != 8'hff ? 8'd3 : (image_valid ? 8'd1 : 8'd0));
                                    packet[9] <= {6'd0,constants_valid,image_valid}; packet[10] <= last_status; packet[11] <= 0;
                                    packet_word(6'd12,{23'd0,program_length});
                                    packet_word(6'd16,last_instructions); packet_word(6'd20,32'd0);
                                    packet_word(6'd24,last_cycles); packet_word(6'd28,32'd0);
                                end
                            end
                            default: reply(incoming_command,incoming_seq,8'd3);
                        endcase
                    end else if (run_active && out_valid) begin
                        begin_packet(8'h82,run_seq,6'd4);
                        packet_word(6'd6,out_data);
                    end else if (run_active && vm_done) begin
                        begin_packet(8'h83,run_seq,6'd17);
                        packet[6] <= {4'd0,vm_status};
                        packet_word(6'd7,instruction_count); packet_word(6'd11,32'd0);
                        packet_word(6'd15,cycle_count); packet_word(6'd19,32'd0);
                    end
                end
                // Split structural validation from the RAM-copy controls so
                // header comparators do not drive the upload counter enables.
                UPLOAD_VALIDATE: begin
                    if (CPYTHON == 0 && (incoming_length < 16'd20 || frame_word(5'd6) != 32'h4d565046 ||
                        frame_word(5'd10) != 32'd1 || frame_word(5'd14) < 32'd1 || frame_word(5'd14) > 32'd256 ||
                        {16'd0,incoming_length} != 32'd12 + (frame_word(5'd14) << 3))) begin
                        consume_frame <= 1; reply(8'd2,command_seq,8'd8);
                    end else if (CPYTHON != 0 && (incoming_length < 16'd20 ||
                        (frame_word(5'd6) != 32'h34315043 && frame_word(5'd6) != 32'h34314643) ||
                        frame_word(5'd10) != 32'h00030e04)) begin
                        consume_frame <= 1; reply(8'd2,command_seq,8'd8);
                    end else if (CPYTHON != 0 && frame_word(5'd6) == 32'h34315043 &&
                        (frame_word(5'd14) < 32'd2 || frame_word(5'd14) > 32'd256 || frame[14][0] ||
                        {16'd0,incoming_length} != 32'd12 + ((frame_word(5'd14) + 32'd7) & 32'hfffffff8))) begin
                        consume_frame <= 1; reply(8'd2,command_seq,8'd8);
                    end else if (CPYTHON != 0 && frame_word(5'd6) == 32'h34314643 &&
                        (frame_word(5'd14) < 32'd5 || frame_word(5'd14) > 32'd256 ||
                        {16'd0,incoming_length} != 32'd12 + (frame_word(5'd14) << 3))) begin
                        consume_frame <= 1; reply(8'd2,command_seq,8'd8);
                    end else state <= UPLOAD_SETUP;
                end
                UPLOAD_SETUP: begin
                    upload_count <= (CPYTHON != 0 && frame_word(5'd6) == 32'h34315043) ?
                        (({frame[15][0],frame[14]} + 9'd7) >> 3) : {frame[15][0],frame[14]};
                    upload_length <= {frame[15][0],frame[14]};
                    upload_bundle <= CPYTHON != 0 && frame_word(5'd6) == 32'h34314643;
                    upload_index <= 0; state <= UPLOAD_READ;
                end
                UPLOAD_READ: state <= UPLOAD;
                UPLOAD: begin
                    if (upload_index + 9'd1 == upload_count) begin
                        image_valid <= 1; program_length <= upload_length;
                        vm_bundle <= upload_bundle;
                        consume_frame <= 1; last_status <= 8'hff;
                        last_instructions <= 0; last_cycles <= 0;
                        reply(8'd2,command_seq,8'd0);
                    end else begin
                        upload_index <= upload_index + 9'd1;
                        state <= UPLOAD_READ;
                    end
                end
                HEAP_SERVICE: begin
                    // The registered request pulses this cycle and the heap
                    // commits at its end; the combinational status below
                    // already describes that outcome, so the reply is built
                    // here exactly once, echoing the initiating command.
                    // ALLOC/BOX and READ/UNBOX return the handle or payload as
                    // four extra reply bytes, TYPE the type ID and slot index
                    // as two, RETAIN the new owner count as four. UNBOX
                    // re-checks the stored header's type: a live non-INTEGER
                    // object never yields its payload as an int32 value.
                    // RELEASE stays status-only: it drops one owner, and the
                    // slot is freed only with the final owner (#162), so a
                    // non-freeing release is indistinguishable here and its
                    // liveness stays observable through READ/TYPE.
                    if (heap_op == HEAP_OP_ALLOC && !heap_type_ok)
                        reply(heap_cmd,command_seq,BAD_TYPE_STATUS);
                    else if (heap_op == HEAP_OP_ALLOC && heap_exhausted)
                        reply(heap_cmd,command_seq,HEAP_EXHAUSTED_STATUS);
                    else if (heap_op == HEAP_OP_RELEASE && !heap_live_handle)
                        reply(heap_cmd,command_seq,BAD_HANDLE_STATUS);
                    else if (heap_op != HEAP_OP_ALLOC && heap_op != HEAP_OP_RELEASE &&
                             (!heap_live_handle || !heap_stored_type_ok))
                        reply(heap_cmd,command_seq,BAD_HANDLE_STATUS);
                    else if (heap_cmd == HEAP_UNBOX_CMD && heap_slot_type != OBJECT_INTEGER)
                        reply(HEAP_UNBOX_CMD,command_seq,BAD_TYPE_STATUS);
                    else if (heap_op == HEAP_OP_RETAIN && heap_owner_overflow)
                        reply(heap_cmd,command_seq,OWNER_OVERFLOW_STATUS);
                    else if (heap_op == HEAP_OP_RETAIN) begin
                        reply(heap_cmd,command_seq,8'd0);
                        begin_packet(8'h81,command_seq,6'd6);
                        packet[6] <= heap_cmd;
                        packet[7] <= 8'd0;
                        packet_word(6'd8,{24'd0,heap_slot_owners + 8'd1});
                    end
                    else if (heap_op == HEAP_OP_ALLOC || heap_op == HEAP_OP_READ) begin
                        reply(heap_cmd,command_seq,8'd0);
                        begin_packet(8'h81,command_seq,6'd6);
                        packet[6] <= heap_cmd;
                        packet[7] <= 8'd0;
                        packet_word(6'd8,heap_result);
                    end
                    else if (heap_op == HEAP_OP_TYPE) begin
                        reply(heap_cmd,command_seq,8'd0);
                        begin_packet(8'h81,command_seq,6'd4);
                        packet[6] <= heap_cmd;
                        packet[7] <= 8'd0;
                        packet[8] <= heap_slot_type;
                        packet[9] <= {4'd0,heap_slot_index};
                    end
                    else
                        reply(heap_cmd,command_seq,8'd0);
                end
                CRC_BUILD: begin
                    if (crc_index < packet_length) begin
                        tx_crc <= crc_byte(tx_crc,packet[crc_index]);
                        crc_index <= crc_index + 6'd1;
                    end else begin
                        packet_word(packet_length,tx_crc ^ 32'hffffffff);
                        packet_total <= packet_length + 6'd4;
                        tx_index <= 0; state <= TX_OPEN;
                    end
                end
                TX_OPEN: if (tx_ready) state <= TX_BODY;
                TX_BODY: if (tx_ready) begin
                    if (packet[tx_index] == 8'h7e || packet[tx_index] == 8'h7d) state <= TX_ESCAPE;
                    else if (tx_index + 6'd1 == packet_total) state <= TX_CLOSE;
                    else tx_index <= tx_index + 6'd1;
                end
                TX_ESCAPE: if (tx_ready) begin
                    if (tx_index + 6'd1 == packet_total) state <= TX_CLOSE;
                    else begin tx_index <= tx_index + 6'd1; state <= TX_BODY; end
                end
                TX_CLOSE: if (tx_ready) begin
                    state <= IDLE;
                    if (packet[1] == 8'h83) run_active <= 0;
                end
                default: state <= IDLE;
            endcase
            // Recognition invalidates stale code even for a partial/bad-CRC upload.
            if (upload_seen) begin image_valid <= 0; program_length <= 0; end
            // A recognized UPLOAD_CONSTANTS frame invalidates the previously
            // published table the same way, before any record is staged.
            if (constant_seen) constants_valid <= 0;
            // Abort execution as soon as a complete RESET is validated, even
            // when the UART is holding an already offered byte under backpressure.
            // Finish that in-flight frame before emitting the RESET reply.
            if (state != IDLE && frame_pending && !consume_frame && frame_fault == 0 &&
                frame_count == 12'd10 && incoming_length == 0 && frame[0] == 8'd1 &&
                incoming_command == 8'd1 && frame_crc == received_checksum) begin
                vm_reset <= 1; image_valid <= 0; program_length <= 0;
                constants_valid <= 0;
                vm_bundle <= 0;
                run_active <= 0; last_status <= 8'hff;
                last_instructions <= 0; last_cycles <= 0;
                if (state == CRC_BUILD && (packet[1] == 8'h82 || packet[1] == 8'h83))
                    state <= IDLE;
            end
        end
    end
endmodule
