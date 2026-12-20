`timescale 1ns/1ps
// Combinational expander for one 98-byte W6 record. Feed low then high.
// Signed low nibble: its sign bit contributes a +1 carry to the high part.
module w6_expand (
  input wire [783:0] compact,
  output wire [527:0] low,
  output wire [527:0] high
);
  assign low = {compact[783:768],compact[511:0]};
  assign high[527:512] = compact[783:768];
  genvar j;
  generate for(j=0;j<128;j=j+1) begin: digit
    wire [1:0] top = compact[512+2*j+:2];
    assign high[4*j+:4] = {{2{top[1]}},top} + {3'b000,compact[4*j+3]};
  end endgenerate
endmodule
