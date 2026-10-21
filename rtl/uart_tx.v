// Byte accepted only on valid && ready. Idle high, 8N1, LSB first.
module uart_tx #(parameter integer CLOCK_HZ = 100000000,
                 parameter integer BAUD = 115200)(
    input wire clk, input wire reset,
    input wire [7:0] data, input wire valid, output wire ready,
    output reg tx
);
    localparam integer TICKS = (CLOCK_HZ + BAUD/2) / BAUD;
    reg [31:0] ticks;
    reg [3:0] bit_index;
    reg [9:0] frame;
    reg busy;
    assign ready = !busy;
    always @(posedge clk) begin
        if (reset) begin
            tx <= 1'b1; busy <= 0; ticks <= 0;
            bit_index <= 0; frame <= 10'h3ff;
        end else if (!busy) begin
            if (valid) begin
                frame <= {1'b1, data, 1'b0};
                tx <= 0; busy <= 1; ticks <= TICKS-1; bit_index <= 0;
            end
        end else if (ticks != 0) ticks <= ticks-1;
        else if (bit_index == 9) begin
            busy <= 0; tx <= 1;
        end else begin
            bit_index <= bit_index+1;
            tx <= frame[bit_index+1]; ticks <= TICKS-1;
        end
    end
endmodule
