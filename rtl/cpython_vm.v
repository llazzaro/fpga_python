// Direct decoder for unspecialized CPython 3.14.4 co_code, not custom VM ops.
// Opcode numbers: CPython v3.14.4 Include/opcode_ids.h. BINARY_OP owns five
// following CACHE code units (Python/bytecodes.c); they are not executed.
// Runtime domain: two int32 arguments, up to four functions/active frames.
module cpython_vm (
    input wire clk, reset, start, load_we,
    input wire [7:0] load_addr,
    input wire [31:0] load_opcode, load_operand,
    input wire [8:0] program_length,
    input wire [31:0] instruction_budget,
    input wire bundle_image,
    input wire signed [31:0] arg0, arg1,
    input wire out_ready,
    output reg out_valid,
    output reg signed [31:0] out_data,
    output reg busy, done,
    output reg [3:0] status,
    output reg [31:0] instruction_count, cycle_count,
    output reg [8:0] pc,
    input wire constant_load_we,
    input wire [7:0] constant_load_addr,
    input wire [31:0] constant_load_value,
    input wire constants_valid,
    input wire constant_map_clear
);
    localparam FETCH=3'd0, DECODE=3'd1, EXECUTE=3'd2, RETURN_WAIT=3'd3, MULTIPLY=3'd4;
    localparam HALTED=4'd0, OVERFLOW=4'd1, INVALID_OPCODE=4'd2,
               INVALID_ADDRESS=4'd3, STACK_UNDERFLOW=4'd4,
               STACK_OVERFLOW=4'd5, TIMEOUT=4'd7, INVALID_IMAGE=4'd8;
    localparam RESUME=8'd128, LOAD_FAST=8'd84, LOAD_FAST_BORROW=8'd86,
               LOAD_PAIR=8'd87, LOAD_PAIR_OWNED=8'd89,
               BINARY_OP=8'd44, RETURN_VALUE=8'd35, NOP=8'd27,
               LOAD_GLOBAL=8'd92, CALL=8'd52, CALL_INTRINSIC_1=8'd53,
               CALL_INTRINSIC_2=8'd54, UNARY_NEGATIVE=8'd41, LOAD_SMALL_INT=8'd94,
               LOAD_CONST=8'd82,
               STORE_FAST=8'd112, STORE_FAST_LOAD_FAST=8'd113, STORE_FAST_STORE_FAST=8'd114,
               COPY=8'd59, SWAP=8'd117;
    // Tagged operand stack: each entry pairs a 32-bit value with a 3-bit type
    // tag. INTEGER/FUNCTION/NULL_VALUE are the original CP14/CF14 tags; tag
    // values 3 (BOOL) and 4 (NONE) extend the domain so True/1, None and the
    // call-NULL sentinel remain distinct through COPY/SWAP, while integer
    // arithmetic rejects them. Any tag above NONE is invalid.
    localparam INTEGER=3'd0, FUNCTION=3'd1, NULL_VALUE=3'd2, NONE=3'd4;
    (* ram_style = "block" *) reg [63:0] code_memory [0:255];
    // Signed int32 constant table, one entry per envelope record extent. The
    // loader writes it while a validated UPLOAD_CONSTANTS frame streams in.
    // constant_valid marks exactly the extents of the last reception: the
    // loader's constant_map_clear pulse drops it on recognition and RESET
    // clears it, so a shorter or rejected replacement can never serve a
    // stale entry through LOAD_CONST (#157, #79).
    (* ram_style = "block" *) reg [31:0] constant_table [0:255];
    reg [255:0] constant_valid;
    // Registered DECODE-stage read of the addressed constant, mirroring the
    // FETCH-stage code_line read so the table keeps a synchronous BRAM port.
    reg [31:0] constant_line;
    reg [63:0] code_line;
    reg [7:0] opcode;
    reg [2:0] state;
    reg [8:0] length;
    reg [31:0] budget;
    reg signed [31:0] locals0, locals1;
    // Per-frame local initialization state: one bit per argument slot. Bit N
    // is set when slot N has been written (arguments count as initialized on
    // every run start). Distinguishes an assigned local from an unbound one;
    // call-NULL remains a stack tag (NULL_VALUE), not a local state.
    reg [1:0] local_init;
    reg signed [31:0] stack [0:31];
    reg [2:0] stack_type [0:31];
    reg [3:0] sp;
    reg [1:0] frame_level, current_function;
    reg bundle_active;
    reg [7:0] code_base_line;
    reg [11:0] bundle_bytes;
    reg [31:0] bundle_header;
    reg bundle_reserved_ok;
    reg [15:0] function_start [0:3];
    reg [15:0] function_length [0:3];
    reg [31:0] function_globals [0:3];
    reg signed [31:0] saved_local0 [0:2], saved_local1 [0:2];
    reg [1:0] saved_local_init [0:2];
    reg [8:0] saved_pc [0:2];
    reg [3:0] saved_sp [0:2];
    reg [1:0] saved_function [0:2];
    wire [2:0] top_slot = sp[2:0] - 3'd1;
    wire [2:0] left_slot = sp[2:0] - 3'd2;
    wire [2:0] null_slot = sp[2:0] - 3'd3;
    wire [2:0] callable_slot = sp[2:0] - 3'd4;
    wire [4:0] top_index = {frame_level,top_slot};
    wire [4:0] left_index = {frame_level,left_slot};
    wire [4:0] push_index = {frame_level,sp[2:0]};
    wire [4:0] pair_index = {frame_level,sp[2:0]+3'd1};
    wire [1:0] caller_frame = frame_level - 2'd1;
    wire [4:0] caller_result_index = {caller_frame,saved_sp[caller_frame][2:0]};
    wire [3:0] stack_limit = bundle_active ? 4'd8 : 4'd4;
    wire [7:0] fetch_line_address = code_base_line + {3'd0,pc[7:3]};
    wire [1:0] directory_load_index = load_addr[1:0] - 2'd1;
    reg signed [31:0] left_value, right_value, callable_value;
    reg [2:0] left_type, right_type, callable_type, self_type;
    wire signed [32:0] sum = {left_value[31],left_value} + {right_value[31],right_value};
    wire signed [32:0] negative = -$signed({right_value[31],right_value});
    reg [31:0] globals_map;
    wire [15:0] fetched_instruction = pc[2:1] == 2'd0 ? code_line[15:0] :
                                     pc[2:1] == 2'd1 ? code_line[31:16] :
                                     pc[2:1] == 2'd2 ? code_line[47:32] : code_line[63:48];
    wire [7:0] fetched_operand = fetched_instruction[15:8];
    wire signed [32:0] difference = {left_value[31],left_value} - {right_value[31],right_value};
    wire signed [32:0] binary_result = fetched_operand == 8'd10 ? difference : sum;
    wire [7:0] fetched_global = fetched_operand[2:1] == 2'd0 ? globals_map[7:0] :
                               fetched_operand[2:1] == 2'd1 ? globals_map[15:8] :
                               fetched_operand[2:1] == 2'd2 ? globals_map[23:16] : globals_map[31:24];
    reg [7:0] global_target, call_base_line;
    reg [8:0] call_length;
    reg [1:0] call_function_id;
    reg [3:0] decoded_fault;
    reg signed [31:0] first_local, second_local, decoded_binary, decoded_negative;
    reg decoded_multiply;
    reg [7:0] decoded_immediate;
    reg signed [31:0] decoded_store_load;
    // Reduce only the slot bits; never borrow into another frame's address.
    wire [2:0] indexed_slot = sp[2:0] - fetched_operand[2:0];
    wire [4:0] indexed_stack = {frame_level,indexed_slot};
    reg [4:0] decoded_stack_index;
    reg signed [31:0] decoded_stack_value;
    reg [2:0] decoded_stack_type;
    reg [63:0] product, multiplicand;
    reg [31:0] multiplier;
    reg [4:0] multiply_bit;
    // Bits 0..30 add their shifted contribution; bit 31 has negative weight
    // in the signed multiplier. Keep every product bit until overflow checks.
    wire [63:0] next_product = !multiplier[0] ? product :
                              multiply_bit == 5'd31 ? product - multiplicand : product + multiplicand;

    function valid_function;
        input [1:0] identifier;
        input [11:0] limit_bytes;
        begin
            valid_function = {6'd0,identifier} < bundle_header[7:0] &&
                function_start[identifier] >= 16'd40 && function_start[identifier][2:0] == 0 &&
                function_length[identifier] >= 16'd2 && function_length[identifier] <= 16'd256 &&
                !function_length[identifier][0] &&
                {1'b0,function_start[identifier]} + {1'b0,function_length[identifier]} <= {5'd0,limit_bytes};
        end
    endfunction

    always @(posedge clk) begin
        if (load_we && !busy && !reset && !start) begin
            code_memory[load_addr] <= {load_operand,load_opcode};
            if (load_addr == 0) begin
                bundle_header <= load_opcode; bundle_reserved_ok <= load_operand == 0;
            end
            if (load_addr >= 8'd1 && load_addr <= 8'd4) begin
                function_start[directory_load_index] <= load_opcode[15:0];
                function_length[directory_load_index] <= load_opcode[31:16];
                function_globals[directory_load_index] <= load_operand;
            end
        end
        if (reset) constant_valid <= 256'd0;
        else if (constant_map_clear) constant_valid <= 256'd0;
        else if (constant_load_we && !busy && !start) begin
            constant_table[constant_load_addr] <= constant_load_value;
            constant_valid[constant_load_addr] <= 1'b1;
        end
        if (busy && state == DECODE)
            constant_line <= constant_table[fetched_operand];
        if (busy && state == FETCH && pc < length && instruction_count < budget) begin
            code_line <= code_memory[fetch_line_address];
            left_value <= stack[left_index]; right_value <= stack[top_index];
            left_type <= stack_type[left_index]; right_type <= stack_type[top_index];
            callable_value <= stack[{frame_level,callable_slot}];
            callable_type <= stack_type[{frame_level,callable_slot}];
            self_type <= stack_type[{frame_level,null_slot}];
            globals_map <= function_globals[current_function];
        end
    end

    task finish;
        input [3:0] reason;
        begin
            busy <= 0; done <= 1; status <= reason; out_valid <= 0;
        end
    endtask

    always @(posedge clk) begin
        if (reset) begin
            busy <= 0; done <= 0; status <= HALTED; out_valid <= 0; out_data <= 0;
            instruction_count <= 0; cycle_count <= 0; pc <= 0; sp <= 0;
            length <= 0; budget <= 0; locals0 <= 0; locals1 <= 0; local_init <= 2'b00; state <= FETCH;
            opcode <= 0;
            product <= 0; multiplicand <= 0; multiplier <= 0; multiply_bit <= 0;
            decoded_multiply <= 0;
            frame_level <= 0; current_function <= 0; bundle_active <= 0;
            code_base_line <= 0; bundle_bytes <= 0;
        end else if (start && !busy) begin
            busy <= 1; done <= 0; status <= HALTED; out_valid <= 0; out_data <= 0;
            instruction_count <= 0; cycle_count <= 0; pc <= 0; sp <= 0;
            length <= program_length; budget <= instruction_budget;
            locals0 <= arg0; locals1 <= arg1; local_init <= 2'b11; state <= FETCH;
            frame_level <= 0; bundle_active <= bundle_image;
            current_function <= 0; code_base_line <= 0; bundle_bytes <= {program_length,3'b000};
            if (bundle_image) begin
                current_function <= bundle_header[9:8];
                code_base_line <= function_start[bundle_header[9:8]][10:3];
                length <= function_length[bundle_header[9:8]][8:0];
                if (program_length < 9'd5 || program_length > 9'd256 ||
                    bundle_header[7:0] < 8'd1 || bundle_header[7:0] > 8'd4 ||
                    bundle_header[15:8] >= bundle_header[7:0] || bundle_header[15:8] > 8'd3 ||
                    bundle_header[31:16] != 16'h0802 || !bundle_reserved_ok ||
                    !valid_function(bundle_header[9:8],{program_length,3'b000}))
                    finish(INVALID_IMAGE);
            end else if (program_length < 9'd2 || program_length > 9'd256 || program_length[0])
                finish(INVALID_IMAGE);
        end else if (busy) begin
            cycle_count <= cycle_count + 32'd1;
            case (state)
                FETCH: begin
                    if (instruction_count >= budget) finish(TIMEOUT);
                    else if (pc >= length) finish(INVALID_ADDRESS);
                    else state <= DECODE;
                end
                DECODE: begin
                    opcode <= fetched_instruction[7:0];
                    global_target <= fetched_global;
                    first_local <= fetched_operand[4] ? locals1 : locals0;
                    second_local <= fetched_operand[0] ? locals1 : locals0;
                    decoded_binary <= binary_result[31:0];
                    decoded_negative <= negative[31:0];
                    decoded_immediate <= fetched_operand;
                    decoded_stack_index <= indexed_stack;
                    decoded_stack_value <= stack[indexed_stack];
                    decoded_stack_type <= stack_type[indexed_stack];
                    // STORE_FAST_LOAD_FAST reads the local after storing, including aliases.
                    decoded_store_load <= fetched_operand[7:4] == fetched_operand[3:0] ?
                                          right_value : (fetched_operand[0] ? locals1 : locals0);
                    decoded_multiply <= fetched_operand == 8'd5;
                    call_function_id <= callable_value[1:0];
                    call_base_line <= function_start[callable_value[1:0]][10:3];
                    call_length <= function_length[callable_value[1:0]][8:0];
                    // Validation and selected values end at registers before
                    // they can drive the high-fanout operand-stack writes.
                    decoded_fault <= HALTED;
                    case (fetched_instruction[7:0])
                        RESUME: if (pc != 0 || fetched_operand != 0) decoded_fault <= INVALID_OPCODE;
                        NOP: if (fetched_operand != 0) decoded_fault <= INVALID_OPCODE;
                        LOAD_SMALL_INT: begin
                            if (sp == stack_limit) decoded_fault <= STACK_OVERFLOW;
                        end
                        LOAD_CONST: begin
                            // The operand is a plain co_consts index in pinned
                            // 3.14.4 and the opcode owns zero cache units, so
                            // every one-byte index fits the 256-entry table.
                            // An unpublished table or a missing extent is a bad
                            // index: never serve a stale entry silently.
                            if (!constants_valid || !constant_valid[fetched_operand])
                                decoded_fault <= INVALID_ADDRESS;
                            else if (sp == stack_limit) decoded_fault <= STACK_OVERFLOW;
                        end
                        LOAD_FAST, LOAD_FAST_BORROW: begin
                            if (fetched_operand > 8'd1) decoded_fault <= INVALID_ADDRESS;
                            else if (sp == stack_limit) decoded_fault <= STACK_OVERFLOW;
                        end
                        LOAD_PAIR, LOAD_PAIR_OWNED: begin
                            if (fetched_operand[7:4] > 4'd1 || fetched_operand[3:0] > 4'd1)
                                decoded_fault <= INVALID_ADDRESS;
                            else if (sp + 4'd2 > stack_limit) decoded_fault <= STACK_OVERFLOW;
                        end
                        STORE_FAST, STORE_FAST_LOAD_FAST, STORE_FAST_STORE_FAST: begin
                            if ((fetched_instruction[7:0] == STORE_FAST && fetched_operand > 8'd1) ||
                                (fetched_instruction[7:0] != STORE_FAST &&
                                 (fetched_operand[7:4] > 4'd1 || fetched_operand[3:0] > 4'd1)))
                                decoded_fault <= INVALID_ADDRESS;
                            else if (sp < (fetched_instruction[7:0] == STORE_FAST_STORE_FAST ? 4'd2 : 4'd1))
                                decoded_fault <= STACK_UNDERFLOW;
                            else if (right_type != INTEGER ||
                                     (fetched_instruction[7:0] == STORE_FAST_STORE_FAST && left_type != INTEGER))
                                decoded_fault <= INVALID_OPCODE;
                        end
                        COPY, SWAP: begin
                            if (fetched_operand < (fetched_instruction[7:0] == COPY ? 8'd1 : 8'd2))
                                decoded_fault <= INVALID_ADDRESS;
                            else if (fetched_operand > {4'd0,sp}) decoded_fault <= STACK_UNDERFLOW;
                            else if (fetched_instruction[7:0] == COPY && sp == stack_limit)
                                decoded_fault <= STACK_OVERFLOW;
                            else if (stack_type[indexed_stack] > NONE ||
                                     (fetched_instruction[7:0] == SWAP && right_type > NONE))
                                decoded_fault <= INVALID_OPCODE;
                        end
                        UNARY_NEGATIVE: begin
                            if (fetched_operand != 0) decoded_fault <= INVALID_OPCODE;
                            else if (sp == 0) decoded_fault <= STACK_UNDERFLOW;
                            else if (right_type != INTEGER) decoded_fault <= INVALID_OPCODE;
                            else if (negative[32] != negative[31]) decoded_fault <= OVERFLOW;
                        end
                        BINARY_OP: begin
                            if (fetched_operand != 0 && fetched_operand != 8'd5 && fetched_operand != 8'd10)
                                decoded_fault <= INVALID_OPCODE;
                            else if (sp < 4'd2) decoded_fault <= STACK_UNDERFLOW;
                            else if (left_type != INTEGER || right_type != INTEGER) decoded_fault <= INVALID_OPCODE;
                            else if ({1'b0,pc} + 10'd12 >= {1'b0,length}) decoded_fault <= INVALID_ADDRESS;
                            else if (fetched_operand != 8'd5 && binary_result[32] != binary_result[31])
                                decoded_fault <= OVERFLOW;
                        end
                        LOAD_GLOBAL: begin
                            if (!bundle_active || !fetched_operand[0]) decoded_fault <= INVALID_OPCODE;
                            else if (fetched_operand > 8'd7 || fetched_global > 8'd3 || fetched_global >= bundle_header[7:0])
                                decoded_fault <= INVALID_ADDRESS;
                            else if (sp + 4'd2 > stack_limit) decoded_fault <= STACK_OVERFLOW;
                            else if ({1'b0,pc} + 10'd10 >= {1'b0,length}) decoded_fault <= INVALID_ADDRESS;
                        end
                        CALL: begin
                            if (!bundle_active || fetched_operand != 8'd2) decoded_fault <= INVALID_OPCODE;
                            else if (sp < 4'd4) decoded_fault <= STACK_UNDERFLOW;
                            else if (callable_type != FUNCTION || self_type != NULL_VALUE ||
                                     left_type != INTEGER || right_type != INTEGER) decoded_fault <= INVALID_OPCODE;
                            else if (callable_value < 0 || callable_value > 3 ||
                                     !valid_function(callable_value[1:0],bundle_bytes)) decoded_fault <= INVALID_IMAGE;
                            else if ({1'b0,pc} + 10'd8 >= {1'b0,length}) decoded_fault <= INVALID_ADDRESS;
                            else if (frame_level == 2'd3) decoded_fault <= STACK_OVERFLOW;
                        end
                        CALL_INTRINSIC_1: begin
                            // Selector 0 is invalid; selectors above the highest
                            // defined selector are unknown. One integer input is
                            // required and only selector 5 is implemented here.
                            if (fetched_operand == 8'd0) decoded_fault <= INVALID_OPCODE;
                            else if (fetched_operand > 8'd11) decoded_fault <= INVALID_OPCODE;
                            else if (sp == 0) decoded_fault <= STACK_UNDERFLOW;
                            else if (right_type != INTEGER) decoded_fault <= INVALID_OPCODE;
                            else if (fetched_operand != 8'd5) decoded_fault <= INVALID_OPCODE;
                        end
                        CALL_INTRINSIC_2: begin
                            // Selector 0 is invalid; selectors above the highest
                            // defined selector are unknown. Two integer inputs are
                            // required; no selector is implemented in the bounded
                            // integer subset, so every selector is rejected here.
                            if (fetched_operand == 8'd0) decoded_fault <= INVALID_OPCODE;
                            else if (fetched_operand > 8'd5) decoded_fault <= INVALID_OPCODE;
                            else if (sp < 4'd2) decoded_fault <= STACK_UNDERFLOW;
                            else if (left_type != INTEGER || right_type != INTEGER)
                                decoded_fault <= INVALID_OPCODE;
                            else decoded_fault <= INVALID_OPCODE;
                        end
                        RETURN_VALUE: begin
                            if (fetched_operand != 0) decoded_fault <= INVALID_OPCODE;
                            else if (sp == 0) decoded_fault <= STACK_UNDERFLOW;
                            else if (sp != 1 || right_type != INTEGER) decoded_fault <= INVALID_IMAGE;
                        end
                        default: decoded_fault <= INVALID_OPCODE;
                    endcase
                    state <= EXECUTE;
                end
                EXECUTE: begin
                    instruction_count <= instruction_count + 32'd1;
                    pc <= pc + 9'd2; state <= FETCH;
                    if (decoded_fault != HALTED) finish(decoded_fault);
                    else case (opcode)
                        RESUME, NOP: begin end
                        LOAD_SMALL_INT: begin
                            stack[push_index] <= {24'd0,decoded_immediate};
                            stack_type[push_index] <= INTEGER; sp <= sp + 4'd1;
                        end
                        LOAD_CONST: begin
                            stack[push_index] <= constant_line;
                            stack_type[push_index] <= INTEGER; sp <= sp + 4'd1;
                        end
                        LOAD_FAST, LOAD_FAST_BORROW: begin
                            stack[push_index] <= second_local; stack_type[push_index] <= INTEGER;
                            sp <= sp + 4'd1;
                        end
                        LOAD_PAIR, LOAD_PAIR_OWNED: begin
                            stack[push_index] <= first_local; stack_type[push_index] <= INTEGER;
                            stack[pair_index] <= second_local; stack_type[pair_index] <= INTEGER;
                            sp <= sp + 4'd2;
                        end
                        STORE_FAST: begin
                            if (decoded_immediate[0]) locals1 <= right_value;
                            else locals0 <= right_value;
                            local_init[decoded_immediate[0]] <= 1'b1;
                            sp <= sp - 4'd1;
                        end
                        STORE_FAST_LOAD_FAST: begin
                            if (decoded_immediate[4]) locals1 <= right_value;
                            else locals0 <= right_value;
                            local_init[decoded_immediate[4]] <= 1'b1;
                            stack[top_index] <= decoded_store_load; stack_type[top_index] <= INTEGER;
                        end
                        STORE_FAST_STORE_FAST: begin
                            // High nibble stores TOS first; low nibble stores TOS1 last.
                            // Explicit priority preserves the second store when slots alias.
                            if (!decoded_immediate[0]) locals0 <= left_value;
                            else if (!decoded_immediate[4]) locals0 <= right_value;
                            if (decoded_immediate[0]) locals1 <= left_value;
                            else if (decoded_immediate[4]) locals1 <= right_value;
                            local_init <= 2'b11;
                            sp <= sp - 4'd2;
                        end
                        COPY: begin
                            stack[push_index] <= decoded_stack_value;
                            stack_type[push_index] <= decoded_stack_type;
                            sp <= sp + 4'd1;
                        end
                        SWAP: begin
                            stack[top_index] <= decoded_stack_value;
                            stack_type[top_index] <= decoded_stack_type;
                            stack[decoded_stack_index] <= right_value;
                            stack_type[decoded_stack_index] <= right_type;
                        end
                        UNARY_NEGATIVE: begin
                            stack[top_index] <= decoded_negative;
                            stack_type[top_index] <= INTEGER;
                        end
                        BINARY_OP: begin
                            pc <= pc + 9'd12;
                            if (decoded_multiply) begin
                                product <= 0; multiplicand <= {{32{left_value[31]}},left_value};
                                multiplier <= right_value; multiply_bit <= 0;
                                state <= MULTIPLY;
                            end else begin
                                stack[left_index] <= decoded_binary; stack_type[left_index] <= INTEGER;
                                sp <= sp - 4'd1;
                            end
                        end
                        LOAD_GLOBAL: begin
                            stack[push_index] <= {24'd0,global_target}; stack_type[push_index] <= FUNCTION;
                            stack[pair_index] <= 0; stack_type[pair_index] <= NULL_VALUE;
                            sp <= sp + 4'd2; pc <= pc + 9'd10;
                        end
                        CALL: begin
                            saved_local0[frame_level] <= locals0; saved_local1[frame_level] <= locals1;
                            saved_local_init[frame_level] <= local_init;
                            saved_pc[frame_level] <= pc + 9'd8; saved_sp[frame_level] <= sp - 4'd4;
                            saved_function[frame_level] <= current_function;
                            frame_level <= frame_level + 2'd1; sp <= 0; pc <= 0;
                            locals0 <= left_value; locals1 <= right_value;
                            local_init <= 2'b11;
                            current_function <= call_function_id;
                            code_base_line <= call_base_line; length <= call_length;
                        end
                        CALL_INTRINSIC_1: begin end
                        CALL_INTRINSIC_2: begin end
                        RETURN_VALUE: begin
                            if (frame_level == 0) begin
                                out_valid <= 1; out_data <= right_value;
                                pc <= pc; state <= RETURN_WAIT;
                            end else begin
                                stack[caller_result_index] <= right_value;
                                stack_type[caller_result_index] <= INTEGER;
                                frame_level <= caller_frame; sp <= saved_sp[caller_frame] + 4'd1;
                                pc <= saved_pc[caller_frame]; current_function <= saved_function[caller_frame];
                                code_base_line <= function_start[saved_function[caller_frame]][10:3];
                                length <= function_length[saved_function[caller_frame]][8:0];
                                locals0 <= saved_local0[caller_frame]; locals1 <= saved_local1[caller_frame];
                                local_init <= saved_local_init[caller_frame];
                            end
                        end
                        default: finish(INVALID_OPCODE);
                    endcase
                end
                MULTIPLY: begin
                    if (multiply_bit == 5'd31) begin
                        if (next_product[63:31] != {33{next_product[31]}}) finish(OVERFLOW);
                        else begin
                            stack[left_index] <= next_product[31:0]; stack_type[left_index] <= INTEGER;
                            sp <= sp - 4'd1; state <= FETCH;
                        end
                    end else begin
                        product <= next_product;
                        multiplicand <= multiplicand << 1;
                        multiplier <= multiplier >> 1;
                        multiply_bit <= multiply_bit + 5'd1;
                    end
                end
                RETURN_WAIT: if (out_ready) finish(HALTED);
                default: finish(INVALID_IMAGE);
            endcase
        end
    end
endmodule
