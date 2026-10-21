// Two-flop input synchronizer; samples bit centers. Pulses valid or framing_error.
// No receive backpressure: consumer must accept every valid pulse.
module uart_rx #(parameter integer CLOCK_HZ = 100000000,
                 parameter integer BAUD = 115200)(
    input wire clk, input wire reset, input wire rx,
    output reg [7:0] data, output reg valid, output reg framing_error
);
    localparam integer TICKS = (CLOCK_HZ + BAUD/2) / BAUD;
    localparam IDLE=0, START=1, DATA=2, STOP=3, RECOVER=4;
    (* ASYNC_REG = "TRUE" *) reg rx_meta, rx_sync;
    reg [2:0] state;
    reg [31:0] ticks;
    reg [2:0] bit_index;
    reg [7:0] shift;
    always @(posedge clk) begin
        if (reset) begin rx_meta <= 1; rx_sync <= 1; end
        else begin rx_meta <= rx; rx_sync <= rx_meta; end
    end
    always @(posedge clk) begin
        if (reset) begin
            data <= 0; valid <= 0; framing_error <= 0;
            state <= IDLE; ticks <= 0; bit_index <= 0; shift <= 0;
        end else begin
            valid <= 0; framing_error <= 0;
            case (state)
                IDLE: if (!rx_sync) begin state <= START; ticks <= TICKS/2-1; end
                START: if (ticks != 0) ticks <= ticks-1;
                    else if (rx_sync) state <= IDLE;
                    else begin state <= DATA; ticks <= TICKS-1; bit_index <= 0; end
                DATA: if (ticks != 0) ticks <= ticks-1;
                    else begin
                        shift[bit_index] <= rx_sync; ticks <= TICKS-1;
                        if (bit_index == 7) state <= STOP;
                        else bit_index <= bit_index+1;
                    end
                STOP: if (ticks != 0) ticks <= ticks-1;
                    else if (rx_sync) begin data <= shift; valid <= 1; state <= IDLE; end
                    else begin framing_error <= 1; state <= RECOVER; end
                RECOVER: if (rx_sync) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
