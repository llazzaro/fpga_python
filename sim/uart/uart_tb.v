`timescale 1ns/1ps
`ifndef BIT_TICKS
`define BIT_TICKS 16
`endif
module uart_tb;
    localparam integer TICKS=`BIT_TICKS;
    reg clk=0;
    always #5 clk=~clk;
    reg reset=1, rx=1, tx_valid=0;
    reg [7:0] tx_data=0;
    wire [7:0] rx_data;
    wire rx_valid, framing_error, tx_ready, tx;
    integer received=0, errors=0, expected=0, i, j;
    uart_rx #(TICKS*115200,115200) receiver(clk,reset,rx,rx_data,rx_valid,framing_error);
    uart_tx #(TICKS*115200,115200) transmitter(clk,reset,tx_data,tx_valid,tx_ready,tx);
    always @(posedge clk) if (!reset) begin
        if (rx_valid) begin
            if (rx_data !== expected[7:0]) $fatal(1,"RX expected %d got %d",expected,rx_data);
            received=received+1;
            expected=expected+1;
        end
        if (framing_error) errors=errors+1;
    end
    task bit_value;
        input value;
        begin rx=value; repeat(TICKS) @(negedge clk); end
    endtask
    task send_byte;
        input [7:0] value;
        input stop;
        integer k;
        begin
            bit_value(0);
            for(k=0;k<8;k=k+1) bit_value(value[k]);
            bit_value(stop);
        end
    endtask
    initial begin
        repeat(4) @(negedge clk); reset=0;
        repeat(4) @(negedge clk);
        // A short noise spike must fail start-bit validation.
        rx=0; repeat(TICKS/4) @(negedge clk); rx=1;
        repeat(TICKS*2) @(negedge clk);
        if(received!=0 || errors!=0) $fatal(1,"false start accepted");
        // Every byte, including XON/XOFF and framing marker bytes; no gaps.
        for(i=0;i<256;i=i+1) send_byte(i[7:0],1);
        repeat(TICKS) @(negedge clk);
        if(received!=256) $fatal(1,"lost back-to-back RX bytes");
        send_byte(8'h80,0);
        repeat(TICKS*3) @(negedge clk);
        if(errors!=1 || received!=256) $fatal(1,"framing/break detection failed");
        rx=1; repeat(TICKS*2) @(negedge clk);
        expected=42; send_byte(42,1);
        repeat(TICKS) @(negedge clk);
        if(received!=257) $fatal(1,"framing recovery failed");
        // Independently inspect actual TX levels at centers of all ten bits.
        for(j=0;j<256;j=j+1) begin
            while(!tx_ready) @(negedge clk);
            tx_data=j[7:0]; tx_valid=1;
            @(negedge clk); tx_valid=0;
            if(tx!==0 || tx_ready!==0) $fatal(1,"TX did not start");
            repeat(TICKS/2) @(negedge clk);
            if(tx!==0) $fatal(1,"TX start bit too short");
            for(i=0;i<8;i=i+1) begin
                repeat(TICKS) @(negedge clk);
                if(tx!==tx_data[i]) $fatal(1,"TX data bit mismatch");
            end
            repeat(TICKS) @(negedge clk);
            if(tx!==1 || tx_ready!==0) $fatal(1,"TX stop bit missing");
        end
        reset=1; @(negedge clk);
        if(tx!==1 || !tx_ready) $fatal(1,"reset must abort TX");
        $display("PASS UART ticks=%0d all bytes, back-to-back, noise, framing, recovery, reset",TICKS);
        $finish;
    end
    initial begin #100000000; $fatal(1,"test watchdog"); end
endmodule
