// BTNC is active high. Require 10 ms stable input before changing reset.
// FPGA initialization holds the design in reset until the first stable release.
module reset_conditioner #(parameter integer DEBOUNCE_TICKS=1000000)(
    input wire clk, input wire button, output reg reset
);
    (* ASYNC_REG = "TRUE" *) reg meta, synced;
    reg [31:0] stable;
    initial begin
        reset = 1'b1; meta = 1'b1; synced = 1'b1; stable = 0;
    end
    always @(posedge clk) begin
        meta <= button; synced <= meta;
        if (synced == reset) stable <= 0;
        else if (stable == DEBOUNCE_TICKS-1) begin reset <= synced; stable <= 0; end
        else stable <= stable+1;
    end
endmodule
