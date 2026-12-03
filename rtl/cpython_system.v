// Same framed UART protocol, with CP14 images and two run-time integer args.
module cpython_system #(parameter integer FRAME_TIMEOUT_CYCLES = 10000000)(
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
    wire vm_reset, vm_start, load_we, out_valid, out_ready;
    wire bundle_image;
    wire constant_load_we, constants_valid, constant_map_clear;
    wire [7:0] load_addr, constant_load_addr;
    wire [31:0] load_opcode, load_operand, instruction_budget, arg0, arg1;
    wire [31:0] instruction_count, cycle_count;
    wire [31:0] constant_load_value;
    wire heap_req, heap_exhausted, heap_live_handle, heap_type_ok,
         heap_stored_type_ok, heap_owner_overflow;
    wire [2:0] heap_op;
    wire [31:0] heap_handle, heap_value, heap_result;
    wire [7:0] heap_type, heap_slot_type, heap_slot_owners;
    wire [3:0] heap_slot_index;
    wire [8:0] program_length, unused_pc;
    wire signed [31:0] out_data;
    serial_loader #(.FRAME_TIMEOUT_CYCLES(FRAME_TIMEOUT_CYCLES),.CPYTHON(1)) loader(
        .clk(clk),.reset(reset),.rx_data(rx_data),.rx_valid(rx_valid),.rx_error(rx_error),
        .tx_data(tx_data),.tx_valid(tx_valid),.tx_ready(tx_ready),
        .vm_reset(vm_reset),.vm_start(vm_start),.load_we(load_we),.load_addr(load_addr),
        .load_opcode(load_opcode),.load_operand(load_operand),.program_length(program_length),
        .instruction_budget(instruction_budget),.vm_arg0(arg0),.vm_arg1(arg1),
        .vm_bundle(bundle_image),
        .constant_load_we(constant_load_we),.constant_load_addr(constant_load_addr),
        .constant_load_value(constant_load_value),
        .constants_valid(constants_valid),.constant_map_clear(constant_map_clear),
        .heap_req(heap_req),.heap_op(heap_op),
        .heap_handle(heap_handle),.heap_value(heap_value),.heap_type(heap_type),
        .heap_exhausted(heap_exhausted),.heap_live_handle(heap_live_handle),
        .heap_type_ok(heap_type_ok),.heap_stored_type_ok(heap_stored_type_ok),
        .heap_result(heap_result),.heap_slot_type(heap_slot_type),
        .heap_slot_index(heap_slot_index),
        .heap_slot_owners(heap_slot_owners),.heap_owner_overflow(heap_owner_overflow),
        .vm_busy(busy),.vm_done(done),.vm_status(status),
        .instruction_count(instruction_count),.cycle_count(cycle_count),
        .out_valid(out_valid),.out_data(out_data),.out_ready(out_ready),.image_valid(image_valid));
    cpython_vm core(
        .clk(clk),.reset(reset|vm_reset),.start(vm_start),.load_we(load_we),.load_addr(load_addr),
        .load_opcode(load_opcode),.load_operand(load_operand),.program_length(program_length),
        .instruction_budget(instruction_budget),.arg0(arg0),.arg1(arg1),
        .bundle_image(bundle_image),
        .constant_load_we(constant_load_we),.constant_load_addr(constant_load_addr),
        .constant_load_value(constant_load_value),
        .constants_valid(constants_valid),.constant_map_clear(constant_map_clear),
        .out_ready(out_ready),.out_valid(out_valid),.out_data(out_data),
        .busy(busy),.done(done),.status(status),.instruction_count(instruction_count),
        .cycle_count(cycle_count),.pc(unused_pc));
    // Bounded heap pool (issues #159/#160/#162): hardware reset returns it
    // to the power-on state; the device RESET command (vm_reset) frees every
    // slot and bumps each generation, so same-session handles go stale.
    heap pool(.clk(clk),.reset(reset),.invalidate(vm_reset),.req(heap_req),
        .op(heap_op),.handle(heap_handle),.value(heap_value),.obj_type(heap_type),
        .exhausted(heap_exhausted),.live_handle(heap_live_handle),
        .type_ok(heap_type_ok),.stored_type_ok(heap_stored_type_ok),
        .result(heap_result),.slot_type(heap_slot_type),
        .slot_index(heap_slot_index),
        .slot_owners(heap_slot_owners),.owner_overflow(heap_owner_overflow));
endmodule
