// W6A8, one output row and four requests. Process one weight bit per
// cycle across 16 lanes, MSB first. The sign plane is subtracted.
`timescale 1ns/1ps
module pe02 (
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
  reg [2:0] left;             // 6..1: bits 5..0, 0: empty
  reg [2:0] beat;             // next beat to accept, modulo 8
  reg [15:0] scale;
  reg [95:0] bits;
  reg [511:0] a_hold;
  wire advance = !out_valid || out_ready;
  // Last plane may retire on the same edge as the next beat is loaded.
  assign in_ready = rst_n && advance && (left <= 1);
  wire fire = in_valid && in_ready;
  wire finish = (left == 1) && (beat == 0);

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
        bits <= weights;
        a_hold <= acts;
        left <= 6;
        beat <= beat + 3'd1;
        if (beat == 0) scale <= scale_in;
      end else if (left != 0) begin
        // Only lane MSBs are tapped. Bits crossing a lane boundary cannot
        // reach its MSB before a new beat overwrites the entire register.
        bits <= bits << 1;
        left <= left - 3'd1;
      end
    end
  end

  genvar b, j;
  generate for (b=0; b<4; b=b+1) begin: request
    wire signed [7:0] lane [0:15];
    wire signed [8:0] pair_sum [0:7];
    wire signed [9:0] four_sum [0:3];
    wire signed [10:0] eight_sum [0:1];
    for (j=0; j<16; j=j+1)
      assign lane[j] = bits[6*j+5] ? a_hold[128*b+8*j+:8] : 8'd0;
    for (j=0; j<8; j=j+1) assign pair_sum[j] = lane[2*j] + lane[2*j+1];
    for (j=0; j<4; j=j+1) assign four_sum[j] = pair_sum[2*j] + pair_sum[2*j+1];
    for (j=0; j<2; j=j+1) assign eight_sum[j] = four_sum[2*j] + four_sum[2*j+1];
    wire signed [11:0] plane = eight_sum[0] + eight_sum[1];
    wire signed [17:0] extended = {{6{plane[11]}},plane};
    // +65536 is attainable for 16 products of (-32)*(-128).
    reg signed [17:0] dot;
    wire signed [17:0] next_dot = (left == 6) ? -extended : (dot <<< 1) + extended;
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
