// Atlys Rev C transport wrapper. All logic runs in one oscillator clock domain.
module atlys_vm #(parameter integer CLOCK_HZ=100000000,
                 parameter integer BAUD=115200)(
    input wire clk, input wire button, input wire uart_rx_pin,
    output wire uart_tx_pin, output wire [3:0] led
);
    wire reset;
    wire [7:0] rx_data, tx_data;
    wire rx_valid, rx_error, tx_valid, tx_ready;
    wire busy, done, image_valid;
    wire [3:0] status;
    reset_conditioner conditioning(.clk(clk), .button(button), .reset(reset));
    uart_rx #(.CLOCK_HZ(CLOCK_HZ), .BAUD(BAUD)) receiver(
        .clk(clk), .reset(reset), .rx(uart_rx_pin), .data(rx_data),
        .valid(rx_valid), .framing_error(rx_error));
    uart_tx #(.CLOCK_HZ(CLOCK_HZ), .BAUD(BAUD)) transmitter(
        .clk(clk), .reset(reset), .data(tx_data), .valid(tx_valid),
        .ready(tx_ready), .tx(uart_tx_pin));
    fpga_system #(.FRAME_TIMEOUT_CYCLES(CLOCK_HZ/10)) system(
        .clk(clk), .reset(reset), .rx_data(rx_data), .rx_valid(rx_valid),
        .rx_error(rx_error), .tx_data(tx_data), .tx_valid(tx_valid),
        .tx_ready(tx_ready), .busy(busy), .done(done), .status(status),
        .image_valid(image_valid));
    // LD0 ready, LD1 executing, LD2 completion, LD3 completed VM fault.
    assign led = {!reset && done && (status != 0), !reset && done,
                  !reset && busy, !reset && image_valid && !busy};
endmodule
