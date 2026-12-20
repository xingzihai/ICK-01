`timescale 1ns/1ps
// Exercise all possible previous and next masks with hostile changes while
// the source clock is high. There are no analog or setup assumptions here.
module edge_gate_tb;
    reg clk=0, rst_n=0, request=0, scan=0, acquire=0;
    reg [1279:0] data=0;
    reg [7:0] mask=0;
    wire gated;
    wire [1279:0] low,high;
    ick_edge_gate gate(clk,rst_n,request,scan,gated);
    ick_edge_split split(clk,rst_n,acquire,mask,data,low,high);
    integer edges=0,expected=0,pairs=0;
    time last_rise;
    always @(posedge gated) begin
        if (clk!==1) $fatal(1,"off-edge gated pulse");
        last_rise=$time;
        edges=edges+1;
    end
    always @(negedge gated)
        if ($time && $time-last_rise!=5) $fatal(1,"runt");
    task automatic drive(input [7:0] m,input reg take,input [7:0] observed);
        reg pass;
        begin
            mask=m; acquire=take;
            request=m[0]; scan=m[7] && !m[5];
            pass=!rst_n || request || scan;
            expected=expected+pass;
            data={160{m}} ^ {640{2'b01}};
            #5 clk=1;
            #1;
            if (gated!==pass || edges!=expected ||
                low!==((|observed[3:0]) ? data : 1280'd0) ||
                high!==((|observed[7:4]) ? data : 1280'd0)) $fatal(1,"accept");
            mask=~m; request=!pass; scan=0; acquire=!take; data=~data;
            #3;
            if (gated!==pass || edges!=expected ||
                low!==((|observed[3:0]) ? data : 1280'd0) ||
                high!==((|observed[7:4]) ? data : 1280'd0)) $fatal(1,"glitch");
            #1 clk=0;
        end
    endtask
    integer a,b;
    initial begin
        drive(0,0,0); rst_n=1;
        for (a=1;a<=255;a=a+1) for(b=1;b<=255;b=b+1) begin
            drive(a,1,a); drive(b,0,a); drive(b,1,b);
            pairs=pairs+1;
        end
        rst_n=0; drive(0,0,0); #1;
        if (gated!==0 || low!==0 || high!==0) $fatal(1,"reset");
        $display("PASS %0d %0d",pairs,edges);
        $finish;
    end
endmodule
