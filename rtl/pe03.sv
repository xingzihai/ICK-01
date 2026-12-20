// W6A8 distributed arithmetic. Each of four tables holds the 16 subset
// sums of four signed weights. The four requests share every table.
`timescale 1ns/1ps
module pe03 (
  input  wire clk, rst_n,
  input  wire in_valid,
  output wire in_ready,
  input  wire [95:0] weights,
  input  wire [511:0] acts,
  input  wire [15:0] scale_in,
  output reg out_valid,
  input  wire out_ready,
  output reg [127:0] partials,
  output reg [15:0] scale_out
);
  reg [3:0] left;             // 8..1: bits 7..0, 0: empty
  reg [2:0] beat;             // next beat to accept, modulo 8
  reg [15:0] scale;
  reg [511:0] bits;
  reg [511:0] lut;
  wire advance = !out_valid || out_ready;
  assign in_ready = rst_n && advance && (left <= 1);
  wire fire = in_valid && in_ready;
  wire finish = (left == 1) && (beat == 0);

  // Form all pair sums once, then combine them into the 16 possible
  // subset sums. Range [-128,124] fits in a signed byte.
  genvar j, k, b;
  generate for (j=0; j<4; j=j+1) begin: build
    wire signed [7:0] w [0:3];
    for (k=0; k<4; k=k+1)
      assign w[k] = {{2{weights[j*24+k*6+5]}}, weights[j*24+k*6+:6]};
    wire [31:0] lo = {w[0]+w[1],w[1],w[0],8'd0};
    wire [31:0] hi = {w[2]+w[3],w[3],w[2],8'd0};
    wire [127:0] sums;
    for (k=0; k<16; k=k+1)
      assign sums[k*8+:8] = lo[(k%4)*8+:8] + hi[(k/4)*8+:8];
    always @(posedge clk) if (fire) lut[128*j+:128] <= sums;
  end endgenerate

  always @(posedge clk) begin
    if (!rst_n) begin
      left <= 0;
      beat <= 0;
      scale <= 0;
      scale_out <= 0;
      out_valid <= 0;
    end else if (advance) begin
      out_valid <= finish;
      if (finish) scale_out <= scale;
      if (fire) begin
        bits <= acts;
        left <= 8;
        beat <= beat + 3'd1;
        if (beat == 0) scale <= scale_in;
      end else if (left != 0) begin
        // Bits from adjacent lanes never reach an MSB in the eight taps.
        bits <= bits << 1;
        left <= left - 4'd1;
      end
    end
  end

  generate for (b=0; b<4; b=b+1) begin: request
    wire signed [7:0] term [0:3];
    for (j=0; j<4; j=j+1) begin: query
      wire [3:0] addr;
      for (k=0; k<4; k=k+1)
        assign addr[k] = bits[128*b+32*j+8*k+7];
      wire [127:0] entries = lut[128*j+:128];
      assign term[j] = entries[{addr,3'b000}+:8];
    end
    wire signed [8:0] lo = term[0] + term[1];
    wire signed [8:0] hi = term[2] + term[3];
    wire signed [9:0] plane = lo + hi;
    wire signed [17:0] extended = {{8{plane[9]}},plane};
    reg signed [17:0] dot;
    // Negate the activation sign plane in the wide accumulator.
    wire signed [17:0] next_dot = (left == 8) ? -extended : (dot <<< 1) + extended;
    reg signed [31:0] acc;
    wire signed [31:0] updated = acc + {{14{next_dot[17]}},next_dot};
    always @(posedge clk) begin
      if (!rst_n) begin
        acc <= 0;
        partials[b*32+:32] <= 0;
      end else if (advance && left != 0) begin
        dot <= next_dot;
        if (finish) begin
          partials[b*32+:32] <= updated;
          acc <= 0;
        end else if (left == 1) acc <= updated;
      end
    end
  end endgenerate
endmodule
