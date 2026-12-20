// ICK1 payload cache: 2 banks of DEPTH records, one row lane, B=4.
// One loader command at a time. Control pulses are mutually exclusive.
// cfg_ok is the external loader's verification result; this tile checks length.
// Synchronous reset invalidates both slots without clearing RAM contents.
`timescale 1ns/1ps
module ick_tile #(
  parameter ADDR_BITS = 6
) (
  input wire clk, rst_n,
  input wire cfg_begin,
  input wire [ADDR_BITS:0] cfg_count,
  input wire [527:0] cfg_data,   // {FP16 scale, 128 packed INT4 weights}
  input wire cfg_valid,
  output wire cfg_ready,
  input wire cfg_end, cfg_ok,
  output reg loading, cfg_error,
  input wire swap_req,
  output wire swap_ready,
  output reg [31:0] epoch,
  input wire run_req,
  output wire run_ready,
  output reg busy,
  input wire [511:0] acts,       // 4 requests x 16 signed bytes
  input wire act_valid,
  output wire act_ready,
  output wire [127:0] partials,
  output wire [15:0] scale_out,
  output reg [ADDR_BITS-1:0] out_index,
  output wire out_last, out_valid,
  input wire out_ready
);
  localparam DEPTH = 1 << ADDR_BITS;
  reg [527:0] store [0:2*DEPTH-1];
  reg [527:0] record;
  reg bank, active_valid, other_valid;
  reg [ADDR_BITS:0] active_count, other_count, written;
  reg feeding;
  reg [ADDR_BITS-1:0] issued;
  reg [2:0] beat;
  wire core_ready;
  wire [ADDR_BITS:0] next_index = {1'b0,issued}+1'b1;
  assign swap_ready = rst_n && other_valid && !loading && !busy && !cfg_begin;
  assign run_ready = rst_n && active_valid && !busy && !swap_req;
  assign cfg_ready = rst_n && loading && !cfg_end && written < other_count;
  assign act_ready = feeding && core_ready;
  assign out_last = out_valid && ({1'b0,out_index}+1'b1 == active_count);
  wire launch = run_req && run_ready;
  wire beat_done = act_valid && act_ready && beat == 7;

  // A single synchronous read and a write to the opposite bank.
  always @(posedge clk) begin
    if (cfg_ready && cfg_valid)
      store[{~bank,written[ADDR_BITS-1:0]}] <= cfg_data;
    if (launch)
      record <= store[{bank,{ADDR_BITS{1'b0}}}];
    else if (beat_done && next_index < active_count)
      record <= store[{bank,next_index[ADDR_BITS-1:0]}];
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      bank <= 0;
      active_valid <= 0;
      other_valid <= 0;
      active_count <= 0;
      other_count <= 0;
      written <= 0;
      loading <= 0;
      cfg_error <= 0;
      epoch <= 0;
    end else if (loading) begin
      if (cfg_end) begin
        loading <= 0;
        other_valid <= cfg_ok && written == other_count;
        cfg_error <= !cfg_ok || written != other_count;
      end else if (cfg_ready && cfg_valid) written <= written+1'b1;
    end else if (cfg_begin) begin
      other_valid <= 0;
      other_count <= cfg_count;
      written <= 0;
      loading <= cfg_count != 0 && cfg_count <= DEPTH;
      cfg_error <= cfg_count == 0 || cfg_count > DEPTH;
    end else if (swap_req && swap_ready) begin
      bank <= ~bank;
      active_valid <= 1;
      other_valid <= active_valid;
      active_count <= other_count;
      other_count <= active_count;
      epoch <= epoch+1'b1;
    end
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      busy <= 0;
      feeding <= 0;
      issued <= 0;
      beat <= 0;
      out_index <= 0;
    end else if (launch) begin
      busy <= 1;
      feeding <= 1;
      issued <= 0;
      beat <= 0;
      out_index <= 0;
    end else begin
      if (act_valid && act_ready) begin
        beat <= beat+1'b1;
        if (beat_done) begin
          if (next_index == active_count) feeding <= 0;
          else issued <= next_index[ADDR_BITS-1:0];
        end
      end
      if (out_valid && out_ready) begin
        if (out_last) busy <= 0;
        else out_index <= out_index+1'b1;
      end
    end
  end

  w4a8_group u_group(
    .clk(clk), .rst_n(rst_n), .in_valid(act_valid && feeding), .in_ready(core_ready),
    .weights(record[beat*64+:64]), .acts(acts), .scale_in(record[527:512]),
    .out_valid(out_valid), .out_ready(out_ready), .partials(partials), .scale_out(scale_out)
  );
endmodule
