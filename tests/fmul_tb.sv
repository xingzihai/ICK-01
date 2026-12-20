`timescale 1ns/1ps
module fmul_tb #(parameter COUNT = 1);
  reg [95:0] vectors [0:COUNT-1];
  reg [31:0] a, b, expected;
  wire [31:0] y;
  integer i;
  ick_fmul dut(.a(a), .b(b), .y(y));
  initial begin
    $readmemh("fmul.hex", vectors);
    for (i=0; i<COUNT; i=i+1) begin
      {a, b, expected} = vectors[i];
      #1;
      if (y !== expected)
        $fatal(1, "vector %0d: %h * %h returned %h, expected %h", i, a, b, y, expected);
    end
    $display("PASS fmul %0d", COUNT);
    $finish;
  end
endmodule
