// Orthogonal combination: PE-04 multiplier and PE-01A replay schedule.
`timescale 1ns/1ps
module pe04a (
  input wire clk, rst_n, in_valid,
  output wire in_ready,
  input wire [95:0] weights,
  input wire [511:0] acts,
  input wire [15:0] scale_in,
  output wire out_valid,
  input wire out_ready,
  output wire [127:0] partials,
  output wire [15:0] scale_out,
  output wire need_acts
);
  pe01a #(.BOOTH6(1)) replay(.*);
endmodule
