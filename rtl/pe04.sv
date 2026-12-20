// Modified radix-4 Booth recoding. 3 overlapping triplets represent a signed
// 6-bit coefficient, each selecting 0, +/-A or +/-2A. No stored coefficient
// assumptions. The same weight controls all four requests for this lane.
`timescale 1ns/1ps
module booth6_lane(
    input wire signed [7:0] a,
    input wire signed [5:0] w,
    output wire signed [13:0] y
);
  function automatic signed [13:0] term;
    input [2:0] digit;
    input signed [13:0] v;
    begin
      case(digit)
        3'b001,3'b010: term = v;
        3'b011:        term = v <<< 1;
        3'b100:        term = -(v <<< 1);
        3'b101,3'b110: term = -v;
        default:       term = 14'sd0;
      endcase
    end
  endfunction
  wire signed [13:0] x = {{6{a[7]}},a};
  assign y = term({w[1:0],1'b0},x) + (term(w[3:1],x) <<< 2)
           + (term(w[5:3],x) <<< 4);
endmodule

module pe04 (
    input wire clk, rst_n, in_valid,
    output wire in_ready,
    input wire [95:0] weights,
    input wire [511:0] acts,
    input wire [15:0] scale_in,
    output wire out_valid,
    input wire out_ready,
    output wire [127:0] partials,
    output wire [15:0] scale_out
);
  w4a8_group #(.W_BITS(6),.BOOTH6(1)) core(.*);
endmodule
