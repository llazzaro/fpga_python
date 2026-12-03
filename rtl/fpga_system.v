// Board-independent byte transport + processor integration.
module fpga_system #(parameter integer FRAME_TIMEOUT_CYCLES = 10000000)(
    input wire clk, reset,
    input wire [7:0] rx_data,
    input wire rx_valid, rx_error,
    output wire [7:0] tx_data,
    output wire tx_valid,
    input wire tx_ready,
    output wire busy, done,
    output wire [3:0] status,
    output wire image_valid
);
    wire vm_reset, vm_start, load_we;
    wire [7:0] load_addr;
    wire [31:0] load_opcode, load_operand, instruction_budget;
    wire [8:0] program_length, unused_pc;
    wire out_valid, out_ready;
    wire signed [31:0] out_data;
    wire [31:0] instruction_count, cycle_count;
    wire [31:0] unused_arg0, unused_arg1;
    wire unused_bundle;
    // The custom-operand core has no constant table and no heap pool:
    // UPLOAD_CONSTANTS and the heap commands stay unknown on this top, so the
    // loader's heap status inputs are tied off (it never issues a request).
    wire unused_constant_we, unused_constants_valid, unused_constant_map_clear;
    wire unused_heap_req, unused_heap_type_ok, unused_heap_stored_type_ok;
    wire [2:0] unused_heap_op;
    wire [7:0] unused_constant_addr, unused_heap_type, unused_heap_slot_type;
    wire [3:0] unused_heap_slot_index;
    wire [31:0] unused_constant_value, unused_heap_handle, unused_heap_value;
    serial_loader #(.FRAME_TIMEOUT_CYCLES(FRAME_TIMEOUT_CYCLES)) loader(
        .clk(clk),.reset(reset),.rx_data(rx_data),.rx_valid(rx_valid),.rx_error(rx_error),
        .tx_data(tx_data),.tx_valid(tx_valid),.tx_ready(tx_ready),
        .vm_reset(vm_reset),.vm_start(vm_start),.load_we(load_we),.load_addr(load_addr),
        .load_opcode(load_opcode),.load_operand(load_operand),.program_length(program_length),
        .instruction_budget(instruction_budget),.vm_busy(busy),.vm_done(done),.vm_status(status),
        .vm_arg0(unused_arg0),.vm_arg1(unused_arg1),
        .vm_bundle(unused_bundle),
        .constant_load_we(unused_constant_we),
        .constant_load_addr(unused_constant_addr),
        .constant_load_value(unused_constant_value),
        .constants_valid(unused_constants_valid),
        .constant_map_clear(unused_constant_map_clear),
        .heap_req(unused_heap_req),.heap_op(unused_heap_op),
        .heap_handle(unused_heap_handle),.heap_value(unused_heap_value),
        .heap_type(unused_heap_type),
        .heap_exhausted(1'b0),.heap_live_handle(1'b0),.heap_result(32'd0),
        .heap_type_ok(1'b0),.heap_stored_type_ok(1'b0),
        .heap_slot_type(8'd0),.heap_slot_index(4'd0),
        .heap_slot_owners(8'd0),.heap_owner_overflow(1'b0),
        .instruction_count(instruction_count),.cycle_count(cycle_count),
        .out_valid(out_valid),.out_data(out_data),.out_ready(out_ready),.image_valid(image_valid));
    fpga_vm core(
        .clk(clk),.reset(reset | vm_reset),.start(vm_start),.load_we(load_we),.load_addr(load_addr),
        .load_opcode(load_opcode),.load_operand(load_operand),.program_length(program_length),
        .instruction_budget(instruction_budget),.out_ready(out_ready),.out_valid(out_valid),
        .out_data(out_data),.busy(busy),.done(done),.status(status),
        .instruction_count(instruction_count),.cycle_count(cycle_count),.pc(unused_pc));
endmodule
