// PE-05. One rewritable coefficient array and a central W6A8 dot-product unit.
// The host supplies a whole 16x4096 matrix in row-major order, 16 weights
// per beat. reuse=0 writes while computing. reuse=1 reads the array instead.
// RAM is volatile. A synchronous reset invalidates it without clearing data.
`timescale 1ns/1ps
module pe05 (
  input wire clk, rst_n,
  input wire in_valid,
  output wire in_ready,
  input wire [95:0] weights,
  input wire [511:0] acts,
  input wire [15:0] scale_in,
  output wire out_valid,
  input wire out_ready,
  output wire [127:0] partials,
  output wire [15:0] scale_out,
  input wire reuse
);
  reg [95:0] coef [0:4095];
  reg [15:0] scales [0:511];
  reg [11:0] addr;
  reg resident;
  wire first = addr[2:0] == 3'd0;
  wire advance;
  // In a partial matrix resident=1 means replay, 0 means loading.
  // Never accept a mode change that could splice two matrices.
  assign in_ready = advance && (reuse ? resident : (!resident || addr==0));
  wire fire = in_valid && in_ready;

  // One synchronous read OR one write per bank, never both. The cold path
  // bypasses RAM with a register, matching the warm read latency.
  reg [95:0] ram_weights, live_weights;
  reg [15:0] ram_scale, live_scale;
  reg [511:0] acts_d;
  reg valid_d, reuse_d;
  always @(posedge clk) begin
    if (fire) begin
      acts_d <= acts;
      reuse_d <= reuse;
      if (reuse) begin
        ram_weights <= coef[addr];
        if (first) ram_scale <= scales[addr[11:3]];
      end else begin
        coef[addr] <= weights;
        live_weights <= weights;
        if (first) begin
          scales[addr[11:3]] <= scale_in;
          live_scale <= scale_in;
        end
      end
    end
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      addr <= 0;
      resident <= 0;
      valid_d <= 0;
    end else if (advance) begin
      valid_d <= fire;
      if (fire) begin
        addr <= addr + 12'd1;
        if (!reuse) resident <= &addr;
      end
    end
  end

  w4a8_group #(.W_BITS(6)) central (
    .clk(clk), .rst_n(rst_n), .in_valid(valid_d), .in_ready(advance),
    .weights(reuse_d ? ram_weights : live_weights), .acts(acts_d),
    .scale_in(reuse_d ? ram_scale : live_scale),
    .out_valid(out_valid), .out_ready(out_ready),
    .partials(partials), .scale_out(scale_out)
  );
endmodule
