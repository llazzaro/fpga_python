// Direct decoder for unspecialized CPython 3.14.4 co_code, not custom VM ops.
// Opcode numbers: CPython v3.14.4 Include/opcode_ids.h. BINARY_OP owns five
// following CACHE code units (Python/bytecodes.c); they are not executed.
// Runtime domain: two signed int32 arguments, four stack entries, addition.
module cpython_vm (
    input wire clk, reset, start, load_we,
    input wire [7:0] load_addr,
    input wire [31:0] load_opcode, load_operand,
    input wire [8:0] program_length,
    input wire [31:0] instruction_budget,
    input wire signed [31:0] arg0, arg1,
    input wire out_ready,
    output reg out_valid,
    output reg signed [31:0] out_data,
    output reg busy, done,
    output reg [3:0] status,
    output reg [31:0] instruction_count, cycle_count,
    output reg [8:0] pc
);
    localparam FETCH=2'd0, DECODE=2'd1, EXECUTE=2'd2, RETURN_WAIT=2'd3;
    localparam HALTED=4'd0, OVERFLOW=4'd1, INVALID_OPCODE=4'd2,
               INVALID_ADDRESS=4'd3, STACK_UNDERFLOW=4'd4,
               STACK_OVERFLOW=4'd5, TIMEOUT=4'd7, INVALID_IMAGE=4'd8;
    localparam RESUME=8'd128, LOAD_FAST=8'd84, LOAD_FAST_BORROW=8'd86,
               LOAD_PAIR=8'd87, LOAD_PAIR_OWNED=8'd89,
               BINARY_OP=8'd44, RETURN_VALUE=8'd35, NOP=8'd27;
    (* ram_style = "block" *) reg [63:0] code_memory [0:31];
    reg [63:0] code_line;
    reg [15:0] instruction;
    reg [1:0] state;
    reg [8:0] length;
    reg [31:0] budget;
    reg signed [31:0] locals0, locals1;
    reg signed [31:0] stack [0:3];
    reg [2:0] sp;
    wire [1:0] top_index = sp[1:0] - 2'd1;
    wire [1:0] left_index = sp[1:0] - 2'd2;
    wire signed [32:0] sum = {stack[left_index][31],stack[left_index]} +
                            {stack[top_index][31],stack[top_index]};
    wire [7:0] opcode=instruction[7:0], operand=instruction[15:8];
    wire signed [31:0] first_local = operand[4] ? locals1 : locals0;
    wire signed [31:0] second_local = operand[0] ? locals1 : locals0;

    always @(posedge clk) begin
        if (load_we && !busy && !reset && !start && load_addr < 8'd32)
            code_memory[load_addr[4:0]] <= {load_operand,load_opcode};
        if (busy && state == FETCH && pc < length && instruction_count < budget)
            code_line <= code_memory[pc[7:3]];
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
            length <= 0; budget <= 0; locals0 <= 0; locals1 <= 0; state <= FETCH;
            instruction <= 0;
        end else if (start && !busy) begin
            busy <= 1; done <= 0; status <= HALTED; out_valid <= 0; out_data <= 0;
            instruction_count <= 0; cycle_count <= 0; pc <= 0; sp <= 0;
            length <= program_length; budget <= instruction_budget;
            locals0 <= arg0; locals1 <= arg1; state <= FETCH;
            if (program_length < 9'd2 || program_length > 9'd256 || program_length[0])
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
                    case (pc[2:1])
                        2'd0: instruction <= code_line[15:0];
                        2'd1: instruction <= code_line[31:16];
                        2'd2: instruction <= code_line[47:32];
                        2'd3: instruction <= code_line[63:48];
                    endcase
                    state <= EXECUTE;
                end
                EXECUTE: begin
                    instruction_count <= instruction_count + 32'd1;
                    pc <= pc + 9'd2; state <= FETCH;
                    case (opcode)
                        RESUME: if (pc != 0 || operand != 0) finish(INVALID_OPCODE);
                        NOP: if (operand != 0) finish(INVALID_OPCODE);
                        LOAD_FAST, LOAD_FAST_BORROW: begin
                            if (operand > 8'd1) finish(INVALID_ADDRESS);
                            else if (sp == 3'd4) finish(STACK_OVERFLOW);
                            else begin
                                stack[sp[1:0]] <= second_local;
                                sp <= sp + 3'd1;
                            end
                        end
                        LOAD_PAIR, LOAD_PAIR_OWNED: begin
                            if (operand[7:4] > 4'd1 || operand[3:0] > 4'd1) finish(INVALID_ADDRESS);
                            else if (sp > 3'd2) finish(STACK_OVERFLOW);
                            else begin
                                stack[sp[1:0]] <= first_local;
                                stack[sp[1:0]+2'd1] <= second_local;
                                sp <= sp + 3'd2;
                            end
                        end
                        BINARY_OP: begin
                            if (operand != 0) finish(INVALID_OPCODE);
                            else if (sp < 3'd2) finish(STACK_UNDERFLOW);
                            else if ({1'b0,pc} + 10'd12 >= {1'b0,length}) finish(INVALID_ADDRESS);
                            else if (sum[32] != sum[31]) finish(OVERFLOW);
                            else begin
                                stack[left_index] <= sum[31:0]; sp <= sp - 3'd1;
                                pc <= pc + 9'd12;
                            end
                        end
                        RETURN_VALUE: begin
                            if (operand != 0) finish(INVALID_OPCODE);
                            else if (sp == 0) finish(STACK_UNDERFLOW);
                            else begin
                                out_valid <= 1; out_data <= stack[top_index];
                                pc <= pc; state <= RETURN_WAIT;
                            end
                        end
                        default: finish(INVALID_OPCODE);
                    endcase
                end
                RETURN_WAIT: if (out_ready) finish(HALTED);
                default: finish(INVALID_IMAGE);
            endcase
        end
    end
endmodule
