`timescale 1ns/1ps
module booth_tb;
  reg signed [7:0] a;
  reg signed [5:0] w;
  wire signed [13:0] y;
  booth6_lane dut(.*);
  integer i,j;
  initial begin
    for (i=-32;i<32;i=i+1) begin
      for (j=-128;j<128;j=j+1) begin
        w=i; a=j; #1;
        if ($signed(y)!==i*j) $fatal(1,"booth mismatch w=%0d a=%0d y=%0d",i,j,y);
      end
    end
    $display("Booth W6 x A8: all 16384 pairs passed");
    $finish;
  end
endmodule
