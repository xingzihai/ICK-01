`timescale 1ns/1ps
module dot_scale_tb;
    reg signed [20:0] dot;
    reg [15:0] scale;
    reg [31:0] expected;
    wire [31:0] y;
    ick_dot_scale dut(.*);
    integer fd, n;
    initial begin
        fd=$fopen("cases.hex","r");
        n=0;
        if (fd==0) $fatal(1,"missing data");
        while ($fscanf(fd,"%h %h %h",dot,scale,expected)==3) begin
            #1;
            if (expected!==y)
                $fatal(1,"dot=%d scale=%h got=%h want=%h",dot,scale,y,expected);
            n=n+1;
        end
        $display("PASS %0d",n);
        $finish;
    end
endmodule
