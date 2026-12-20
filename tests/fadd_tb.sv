// Each vector contains the two binary32 inputs and their exact expected bits.
`timescale 1ns/1ps
module fadd_tb;
  parameter integer COUNT = 1;
  reg [95:0] vectors [0:COUNT-1];
  reg [31:0] a, b, expected;
  wire [31:0] y;
  ick_fadd dut(.a(a), .b(b), .y(y));
  integer i;
  initial begin
    $readmemh("vectors.hex", vectors);
    for (i=0; i<COUNT; i=i+1) begin
      {a,b,expected} = vectors[i];
      #1;
      if ((^y === 1'bx) || y !== expected)
        $fatal(1,"case %0d: %08h + %08h expected %08h got %08h",i,a,b,expected,y);
    end
    $display("PASS %0d",COUNT);
    $finish;
  end
endmodule
