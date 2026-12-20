// PE-06. Four local W6 banks with independent four-lane partial reductions.
// Each bank consumes only its own activation lanes for the four requests.
// One local reduction crosses each bank boundary per 128-weight group.
`timescale 1ns/1ps
module pe06 (
  input wire clk, rst_n,
  input wire in_valid,
  output wire in_ready,
  input wire [95:0] weights,
  input wire [511:0] acts,
  input wire [15:0] scale_in,
  output reg out_valid,
  input wire out_ready,
  output reg [127:0] partials,
  output reg [15:0] scale_out,
  input wire reuse
);
  reg [11:0] addr;
  reg resident;
  wire first = addr[2:0] == 3'd0;
  wire advance = rst_n && (!out_valid || out_ready);
  // In a partial matrix resident=1 means replay, 0 means loading.
  // Never accept a mode change that could splice two matrices.
  assign in_ready = advance && (reuse ? resident : (!resident || addr==0));
  wire fire = in_valid && in_ready;

  // A shared group scale is read only once per group. A single global stall
  // covers all banks, the reduction stage, scale metadata and result pins.
  reg [15:0] scales [0:511];
  reg [15:0] ram_scale, live_scale, group_scale;
  reg valid_d, reuse_d, last_d, group_valid;
  always @(posedge clk) begin
    if (fire) begin
      reuse_d <= reuse;
      last_d <= &addr[2:0];
      if (first) begin
        if (reuse) ram_scale <= scales[addr[11:3]];
        else begin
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
      group_valid <= 0;
      out_valid <= 0;
      scale_out <= 0;
    end else if (advance) begin
      valid_d <= fire;
      if (fire) begin
        addr <= addr + 12'd1;
        if (!reuse) resident <= &addr;
      end
      group_valid <= valid_d && last_d;
      if (valid_d && last_d) group_scale <= reuse_d ? ram_scale : live_scale;
      out_valid <= group_valid;
      if (group_valid) scale_out <= group_scale;
    end
  end

  // Worst positive product (-32)*(-128) is 4096. A 32-term bank sum
  // reaches 131072 and needs 19 signed bits, a 128-term result needs 21.
  wire signed [18:0] summed [0:15];
  genvar b, q, j;
  generate for (b=0; b<4; b=b+1) begin: bank
    reg [23:0] coef [0:4095];
    reg [23:0] ram_word, live_word;
    always @(posedge clk) begin
      if (fire) begin
        if (reuse) ram_word <= coef[addr];
        else begin
          coef[addr] <= weights[24*b+:24];
          live_word <= weights[24*b+:24];
        end
      end
    end
    wire [23:0] word = reuse_d ? ram_word : live_word;
    for (q=0; q<4; q=q+1) begin: request
      reg [31:0] act;
      always @(posedge clk)
        if (fire) act <= acts[128*q+32*b+:32];
      wire signed [13:0] product [0:3];
      for (j=0; j<4; j=j+1) begin: lane
        wire signed [5:0] w = word[6*j+:6];
        wire signed [7:0] a = act[8*j+:8];
        assign product[j] = w*a;
      end
      wire signed [14:0] p0 = product[0]+product[1];
      wire signed [14:0] p1 = product[2]+product[3];
      wire signed [15:0] dot = p0+p1;
      reg signed [18:0] acc, group_sum;
      wire signed [18:0] next_sum = acc+dot;
      always @(posedge clk) begin
        if (!rst_n) acc <= 0;
        else if (advance && valid_d) begin
          if (last_d) begin
            group_sum <= next_sum;
            acc <= 0;
          end else acc <= next_sum;
        end
      end
      assign summed[4*q+b] = group_sum;
    end
  end endgenerate

  generate for (q=0; q<4; q=q+1) begin: reduce
    wire signed [19:0] pair0 = summed[4*q]+summed[4*q+1];
    wire signed [19:0] pair1 = summed[4*q+2]+summed[4*q+3];
    wire signed [20:0] total = pair0+pair1;
    always @(posedge clk) begin
      if (!rst_n) partials[32*q+:32] <= 0;
      else if (advance && group_valid) partials[32*q+:32] <= {{11{total[20]}},total};
    end
  end endgenerate
endmodule
