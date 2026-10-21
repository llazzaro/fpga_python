`timescale 1ns/1ps
module echo_tb;
    localparam TICKS=16;
    reg clk=0, button=1, rx=1;
    wire tx;
    wire [3:0] led;
    integer i,k,q;
    reg [7:0] value;
    atlys_uart_echo #(TICKS*115200,115200) dut(clk,button,rx,tx,led);
    defparam dut.conditioning.DEBOUNCE_TICKS=8;
    always #5 clk=~clk;
    task send;
        input [7:0] data;
        integer b;
        begin
            rx=0; repeat(TICKS) @(negedge clk);
            for(b=0;b<8;b=b+1) begin rx=data[b]; repeat(TICKS) @(negedge clk); end
            rx=1; repeat(TICKS) @(negedge clk);
        end
    endtask
    initial begin
        repeat(12) @(negedge clk); button=0;
        repeat(20) @(negedge clk);
        if(!led[1]) $fatal(1,"reset did not release");
        for(q=0;q<256;q=q+1) send(q[7:0]);
    end
    initial begin
        for(i=0;i<256;i=i+1) begin
            @(negedge tx);
            repeat(TICKS/2) @(negedge clk);
            if(tx!==0) $fatal(1,"echo start");
            for(k=0;k<8;k=k+1) begin
                repeat(TICKS) @(negedge clk); value[k]=tx;
            end
            repeat(TICKS) @(negedge clk);
            if(tx!==1 || value!==i[7:0]) $fatal(1,"echo byte %d got %d",i,value);
        end
        repeat(TICKS*2) @(negedge clk);
        if(led[3]) $fatal(1,"echo overflow/framing fault");
        $display("PASS echo all bytes"); $finish;
    end
    initial begin #10000000; $fatal(1,"echo watchdog"); end
endmodule
