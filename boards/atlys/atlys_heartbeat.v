module atlys_heartbeat(input wire clk, input wire button, output wire [3:0] led);
    wire reset;
    reg [25:0] heartbeat;
    reset_conditioner conditioning(clk, button, reset);
    always @(posedge clk) begin
        if (reset) heartbeat <= 0;
        else heartbeat <= heartbeat+1;
    end
    assign led = {2'b00, !reset, heartbeat[25]};
endmodule
