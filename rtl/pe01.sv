// Reference row: native 6 x 8 multipliers and the common accumulator.
`timescale 1ns/1ps
module pe01 (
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
  w4a8_group #(.W_BITS(6)) core(.*);
endmodule
