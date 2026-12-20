// PE-01A: one W6A8 row, four requests. Stream in (group, row, beat)
// order. Each group starts with 8 fresh activation beats for row 0.
`timescale 1ns/1ps
module pe01a #(parameter BOOTH6=0) (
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
  // Advance only on an accepted beat. After row 15 the next 8 beats
  // overwrite the full buffer before any of the new group's reads.
  reg [6:0] slot;
  wire [2:0] beat = slot[2:0];
  assign need_acts = rst_n && slot[6:3] == 4'd0;
  wire fire = in_valid && in_ready;
  reg valid_d, fresh_d;
  reg [95:0] weights_d;
  reg [15:0] scale_d;
  reg [511:0] cache [0:7];
  reg [511:0] live_acts, ram_acts;

  // Single synchronous access per accepted beat. Bypass the write data
  // through a register to match the latency of a replay read.
  always @(posedge clk) begin
    if (fire) begin
      weights_d <= weights;
      if (beat == 0) scale_d <= scale_in;
      fresh_d <= need_acts;
      if (need_acts) begin
        cache[beat] <= acts;
        live_acts <= acts;
      end else begin
        ram_acts <= cache[beat];
      end
    end
  end

  // The core's ready signal freezes both pipeline stages under stall.
  always @(posedge clk) begin
    if (!rst_n) begin
      slot <= 0;
      valid_d <= 0;
    end else if (in_ready) begin
      valid_d <= fire;
      if (fire) slot <= slot + 7'd1;
    end
  end

  w4a8_group #(.W_BITS(6),.BOOTH6(BOOTH6)) core (
    .clk(clk), .rst_n(rst_n), .in_valid(valid_d), .in_ready(in_ready),
    .weights(weights_d), .acts(fresh_d ? live_acts : ram_acts),
    .scale_in(scale_d), .out_valid(out_valid), .out_ready(out_ready),
    .partials(partials), .scale_out(scale_out)
  );
endmodule
