// Eight-byte elastic echo queue. Sticky faults make lost data visible.
module atlys_uart_echo #(parameter integer CLOCK_HZ=100000000,
                         parameter integer BAUD=115200)(
    input wire clk, input wire button, input wire uart_rx_pin,
    output wire uart_tx_pin, output wire [3:0] led
);
    wire reset, rx_valid, framing_error, tx_ready;
    wire [7:0] rx_data;
    reg [7:0] fifo [0:7];
    reg [2:0] read_ptr, write_ptr;
    reg [3:0] count;
    reg fault;
    reg [25:0] heartbeat;
    wire pop = (count != 0) && tx_ready;
    wire push = rx_valid && ((count < 8) || pop);
    reset_conditioner conditioning(clk, button, reset);
    uart_rx #(CLOCK_HZ, BAUD) receiver(clk, reset, uart_rx_pin,
                                      rx_data, rx_valid, framing_error);
    uart_tx #(CLOCK_HZ, BAUD) transmitter(clk, reset, fifo[read_ptr],
                                         count != 0, tx_ready, uart_tx_pin);
    always @(posedge clk) begin
        if (reset) begin
            read_ptr <= 0; write_ptr <= 0; count <= 0;
            fault <= 0; heartbeat <= 0;
        end else begin
            heartbeat <= heartbeat+1;
            if (framing_error || (rx_valid && !push)) fault <= 1;
            if (push) begin fifo[write_ptr] <= rx_data; write_ptr <= write_ptr+1; end
            if (pop) read_ptr <= read_ptr+1;
            case ({push,pop})
                2'b10: count <= count+1;
                2'b01: count <= count-1;
                default: count <= count;
            endcase
        end
    end
    assign led = {fault, count != 0, !reset, heartbeat[25]};
endmodule
