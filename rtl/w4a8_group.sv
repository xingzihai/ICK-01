// One output row, four requests. 16 signed weights per beat, 8 beats per group.
// The downstream rescaler consumes 4 signed partials and the group's FP16 scale.
// A new group can start when the previous result is consumed. Global stall.
// Interface prototype, not a timed netlist. Lane 0 and request 0 occupy LSBs.
`timescale 1ns/1ps
// W_BITS is an elaboration-time option, not a live mode switch.
module w4a8_group #(parameter W_BITS=4, parameter BOOTH6=0) (
  input  wire clk, rst_n,
  input  wire in_valid,
  output wire in_ready,
  input  wire [16*W_BITS-1:0] weights,
  input  wire [511:0] acts,
  input  wire [15:0] scale_in,     // sampled on first accepted beat
  output reg out_valid,
  input  wire out_ready,
  output reg [127:0] partials,
  output reg [15:0] scale_out
);
  reg [2:0] beat;
  reg [15:0] scale;
  assign in_ready = rst_n && (!out_valid || out_ready);
  wire fire = in_valid && in_ready;
  always @(posedge clk) begin
    if (!rst_n) begin
      beat <= 0;
      out_valid <= 0;
      scale <= 0;
      scale_out <= 0;
    end else if (in_ready) begin
      out_valid <= fire && beat == 7;
      if (fire) begin
        beat <= beat + 3'd1;
        if (beat == 0) scale <= scale_in;
        if (beat == 7) scale_out <= scale;
      end
    end
  end
  genvar b, j;
  generate for (b=0; b<4; b=b+1) begin: req
    wire signed [W_BITS+7:0] prod[0:15];
    wire signed [W_BITS+8:0] s1[0:7];
    wire signed [W_BITS+9:0] s2[0:3];
    wire signed [W_BITS+10:0] s3[0:1];
    wire signed [W_BITS+11:0] dot;
    reg signed [31:0] acc;
    for (j=0; j<16; j=j+1) begin: mul
      wire signed [W_BITS-1:0] w = weights[W_BITS*j+:W_BITS];
      wire signed [7:0] a = acts[b*128+j*8+:8];
      if (BOOTH6) begin: shift_add
        booth6_lane lane(.a(a), .w(w), .y(prod[j]));
      end else begin: native
        assign prod[j] = w*a;
      end
    end
    for (j=0; j<8; j=j+1) assign s1[j] = prod[2*j]+prod[2*j+1];
    for (j=0; j<4; j=j+1) assign s2[j] = s1[2*j]+s1[2*j+1];
    for (j=0; j<2; j=j+1) assign s3[j] = s2[2*j]+s2[2*j+1];
    assign dot = s3[0]+s3[1];
    wire signed [31:0] updated = acc + {{(20-W_BITS){dot[W_BITS+11]}},dot};
    always @(posedge clk) begin
      if (!rst_n) begin
        acc <= 0;
        partials[32*b+:32] <= 0;
      end else if (fire) begin
        if (beat == 7) begin
          partials[32*b+:32] <= updated;
          acc <= 0;
        end else acc <= updated;
      end
    end
  end endgenerate
endmodule
