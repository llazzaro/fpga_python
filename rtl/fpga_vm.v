// Board-independent VM. Verilog-2001; synchronous instruction RAM reads.
module fpga_vm (
    input wire clk,
    input wire reset,
    input wire start,
    input wire load_we,
    input wire [7:0] load_addr,
    input wire [31:0] load_opcode,
    input wire [31:0] load_operand,
    input wire [8:0] program_length,
    input wire [31:0] instruction_budget,
    input wire out_ready,
    output reg out_valid,
    output reg signed [31:0] out_data,
    output reg busy,
    output reg done,
    output reg [3:0] status,
    output reg [31:0] instruction_count,
    output reg [31:0] cycle_count,
    output reg [8:0] pc
);
    localparam FETCH = 2'd0, EXECUTE = 2'd1, OUTPUT_WAIT = 2'd2, DECODE = 2'd3;
    localparam HALTED = 4'd0, OVERFLOW = 4'd1, INVALID_OPCODE = 4'd2,
               INVALID_ADDRESS = 4'd3, STACK_UNDERFLOW = 4'd4,
               STACK_OVERFLOW = 4'd5, UNINITIALIZED = 4'd6,
               TIMEOUT = 4'd7, INVALID_IMAGE = 4'd8;

    reg [31:0] opcode_memory [0:255];
    reg [31:0] operand_memory [0:255];
    reg [31:0] opcode, operand;
    reg [3:0] decoded_opcode, decoded_fault;
    reg [8:0] decoded_address;
    reg signed [31:0] decoded_value;
    reg decoded_branch;
    reg signed [31:0] stack [0:31];
    reg signed [31:0] variables [0:15];
    reg [15:0] initialized;
    reg [5:0] sp;
    reg [1:0] state;
    reg [8:0] length;
    reg [31:0] budget;

    wire [4:0] top_index = sp[4:0] - 5'd1;
    wire [4:0] left_index = sp[4:0] - 5'd2;
    // Read operands beside the synchronous instruction fetch. SP is stable
    // throughout FETCH, so DECODE sees the same operands without putting the
    // stack address/mux and 33-bit arithmetic carry chain on one timing path.
    reg signed [31:0] right_value, left_value;
    wire signed [32:0] sum = {left_value[31], left_value}
                          + {right_value[31], right_value};

    // A load while running is ignored. Program RAM survives core reset.
    always @(posedge clk) begin
        if (load_we && !busy && !reset && !start) begin
            opcode_memory[load_addr] <= load_opcode;
            operand_memory[load_addr] <= load_operand;
        end
        if (busy && state == FETCH && instruction_count < budget && pc < length) begin
            opcode <= opcode_memory[pc[7:0]];
            operand <= operand_memory[pc[7:0]];
            right_value <= stack[top_index];
            left_value <= stack[left_index];
        end
    end

    task finish;
        input [3:0] reason;
        begin
            busy <= 1'b0;
            done <= 1'b1;
            status <= reason;
            out_valid <= 1'b0;
        end
    endtask

    always @(posedge clk) begin
        if (reset) begin
            out_valid <= 1'b0;
            out_data <= 32'sd0;
            busy <= 1'b0;
            done <= 1'b0;
            status <= HALTED;
            instruction_count <= 32'd0;
            cycle_count <= 32'd0;
            pc <= 9'd0;
            sp <= 6'd0;
            initialized <= 16'd0;
            length <= 9'd0;
            budget <= 32'd0;
            state <= FETCH;
        end else if (start && !busy) begin
            out_valid <= 1'b0;
            out_data <= 32'sd0;
            busy <= 1'b1;
            done <= 1'b0;
            status <= HALTED;
            instruction_count <= 32'd0;
            cycle_count <= 32'd0;
            pc <= 9'd0;
            sp <= 6'd0;
            initialized <= 16'd0;
            length <= program_length;
            budget <= instruction_budget;
            state <= FETCH;
            if (program_length == 9'd0 || program_length > 9'd256)
                finish(INVALID_IMAGE);
        end else if (busy) begin
            // Start edge is excluded; all busy edges through completion count.
            // The 32-bit elapsed cycle counter wraps modulo 2**32.
            cycle_count <= cycle_count + 32'd1;
            case (state)
                FETCH: begin
                    if (instruction_count >= budget)
                        finish(TIMEOUT);
                    else if (pc >= length)
                        finish(INVALID_ADDRESS);
                    else
                        state <= DECODE;
                end
                // Register validation and results before the high-fanout stack
                // write enables. Neither instruction RAM output nor arithmetic
                // carry chains directly drive the 32-entry stack write gating.
                DECODE: begin
                    decoded_opcode <= opcode[3:0];
                    decoded_address <= operand[8:0];
                    decoded_branch <= right_value == 32'sd0;
                    decoded_value <= operand;
                    case (opcode)
                        32'd2: decoded_value <= variables[operand[3:0]];
                        32'd4: decoded_value <= sum[31:0];
                        32'd5: decoded_value <= left_value < right_value ? 32'sd1 : 32'sd0;
                        default: begin end
                    endcase
                    state <= EXECUTE;
                    if (opcode > 32'd8 ||
                        ((opcode == 32'd0 || opcode == 32'd4 ||
                          opcode == 32'd5 || opcode == 32'd8) && operand != 32'd0))
                        decoded_fault <= INVALID_OPCODE;
                    else if (((opcode == 32'd2 || opcode == 32'd3) && operand >= 32'd16) ||
                             ((opcode == 32'd6 || opcode == 32'd7) && operand >= {23'd0, length}))
                        decoded_fault <= INVALID_ADDRESS;
                    else if (((opcode == 32'd4 || opcode == 32'd5) && sp < 6'd2) ||
                             ((opcode == 32'd3 || opcode == 32'd7 || opcode == 32'd8) && sp == 6'd0))
                        decoded_fault <= STACK_UNDERFLOW;
                    else if ((opcode == 32'd1 || opcode == 32'd2) && sp == 6'd32)
                        decoded_fault <= STACK_OVERFLOW;
                    else if (opcode == 32'd2 && !initialized[operand[3:0]])
                        decoded_fault <= UNINITIALIZED;
                    else if (opcode == 32'd4 && sum[32] != sum[31])
                        decoded_fault <= OVERFLOW;
                    else decoded_fault <= HALTED;
                end
                EXECUTE: begin
                    instruction_count <= instruction_count + 32'd1;
                    if (decoded_fault != HALTED) finish(decoded_fault);
                    else begin
                        pc <= pc + 9'd1;
                        state <= FETCH;
                        case (decoded_opcode)
                            4'd0: begin
                                pc <= pc;
                                finish(HALTED);
                            end
                            4'd1: begin
                                stack[sp[4:0]] <= decoded_value;
                                sp <= sp + 6'd1;
                            end
                            4'd2: begin
                                stack[sp[4:0]] <= decoded_value;
                                sp <= sp + 6'd1;
                            end
                            4'd3: begin
                                variables[decoded_address[3:0]] <= right_value;
                                initialized[decoded_address[3:0]] <= 1'b1;
                                sp <= sp - 6'd1;
                            end
                            4'd4: begin
                                stack[left_index] <= decoded_value;
                                sp <= sp - 6'd1;
                            end
                            4'd5: begin
                                stack[left_index] <= decoded_value;
                                sp <= sp - 6'd1;
                            end
                            4'd6: pc <= decoded_address;
                            4'd7: begin
                                if (decoded_branch)
                                    pc <= decoded_address;
                                sp <= sp - 6'd1;
                            end
                            4'd8: begin
                                out_valid <= 1'b1;
                                out_data <= right_value;
                                sp <= sp - 6'd1;
                                pc <= pc;
                                state <= OUTPUT_WAIT;
                            end
                            default: finish(INVALID_OPCODE);
                        endcase
                    end
                end
                OUTPUT_WAIT: begin
                    if (out_ready) begin
                        out_valid <= 1'b0;
                        pc <= pc + 9'd1;
                        state <= FETCH;
                    end
                end
                default: finish(INVALID_IMAGE);
            endcase
        end
    end
endmodule
