// One 1..8-token wave. A packet has 256 beats, with scales every 8th beat.
// Synchronous read, held data on write/disable. RAM contents have no reset.
`timescale 1ns/1ps
module ick_compact_store #(
    parameter bit NARROW=0
) (
    input wire clk, rst_n,
    input wire a_valid,
    output wire a_ready,
    input wire [31:0] a_epoch, a_window,
    input wire [5:0] a_count,
    input wire [9:0] a_seq,
    input wire a_last, a_ok,
    input wire [1023:0] a_data,
    input wire [255:0] a_scale,
    output reg [3:0] a_fault,
    input wire allow_fill,
    output wire filling,
    input wire [31:0] lookup_epoch, lookup_window,
    input wire [5:0] lookup_count,
    output wire hit,
    input wire rd_en,
    input wire [9:0] rd_addr,
    output wire [1023:0] rd_data,
    output wire [255:0] rd_scale
);
    reg valid;
    reg [7:0] cursor;
    reg [69:0] tag;
    assign hit = rst_n && valid && tag=={lookup_epoch,lookup_window,lookup_count};
    assign filling = cursor!=0;
    assign a_ready = rst_n && allow_fill && !rd_en && a_fault==0;
    wire take = a_valid && a_ready;
    wire tail = &cursor;
    wire head = cursor[2:0]==0;
    wire [7:0] bad;
    wire [2:0] last_token = a_count[2:0]-3'd1;
    wire [7:0] mask = 8'hff >> (~last_token);
    wire [1023:0] padded;
    wire [255:0] positive;
    genvar i;
    generate for (i=0;i<8;i=i+1) begin: lane
        wire [31:0] s = a_scale[32*i+:32];
        assign bad[i] = mask[i] && (s[31] || !(|s[30:0]) || (&s[30:23]));
        assign padded[128*i+:128] = mask[i] ? a_data[128*i+:128] : 128'd0;
        assign positive[32*i+:32] = mask[i] ? s : 32'h3f800000;
    end endgenerate
    wire [3:0] error = (a_seq!={2'b00,cursor}) ? 4'd1 :
                       (a_count==0 || a_count>8) ? 4'd2 :
                       (a_last!=tail) ? 4'd3 :
                       (filling && tag!={a_epoch,a_window,a_count}) ? 4'd4 :
                       (head && (|bad)) ? 4'd5 :
                       (tail && !a_ok) ? 4'd6 : 4'd0;
    always @(posedge clk) begin
        if (!rst_n) begin
            valid <= 0;
            cursor <= 0;
            a_fault <= 0;
        end else if (take) begin
            valid <= tail && error==0;
            if (!filling) tag <= {a_epoch,a_window,a_count};
            if (error!=0) a_fault <= error;
            else cursor <= cursor+8'd1;
        end
    end

    // Never alias an out-of-range address to a valid line. Read priority
    // applies even if the read is suppressed (bad address or incomplete fill).
    wire wr = take && error==0;
    wire rd = rd_en && rst_n && valid && rd_addr[9:8]==0;
    wire [7:0] addr = wr ? cursor : rd_addr[7:0];
    wire scale_wr = wr && head;
    wire scale_rd = rd && rd_addr[2:0]==0;
`ifdef ICK_ARRAY_MACROS
    generate if (NARROW) begin: narrow
        for (i=0;i<64;i=i+1) begin: slice
            fakeram45_256x16 code_ram(
                .clk(clk),.ce_in(wr || rd),.we_in(wr),.addr_in(addr),
                .wd_in(padded[16*i+:16]),.w_mask_in(16'hffff),.rd_out(rd_data[16*i+:16]));
        end
    end else begin: wide
        // Select the bank from the completed read, even across a write,
        // a stall, or a change in the address of the next request.
        reg bank_q;
        always @(posedge clk) if (rd) bank_q <= addr[7];
        wire [1023:0] lo,hi;
        assign rd_data = bank_q ? hi : lo;
        for (i=0;i<4;i=i+1) begin: slice
            fakeram45_128x256 code_lo(
                .clk(clk),.ce_in((wr || rd) && !addr[7]),.we_in(wr),.addr_in(addr[6:0]),
                .wd_in(padded[256*i+:256]),.w_mask_in({256{1'b1}}),.rd_out(lo[256*i+:256]));
            fakeram45_128x256 code_hi(
                .clk(clk),.ce_in((wr || rd) && addr[7]),.we_in(wr),.addr_in(addr[6:0]),
                .wd_in(padded[256*i+:256]),.w_mask_in({256{1'b1}}),.rd_out(hi[256*i+:256]));
        end
    end endgenerate
    fakeram45_128x256 scale_ram(
        .clk(clk),.ce_in(scale_wr || scale_rd),.we_in(scale_wr),
        .addr_in({2'b00,addr[7:3]}),.wd_in(positive),.w_mask_in({256{1'b1}}),.rd_out(rd_scale));
`else
    // Both physical layouts implement the same logical one-port array.
    wire unused_narrow = NARROW;
    reg [1023:0] data_q;
    reg [255:0] scale_q;
    assign rd_data = data_q;
    assign rd_scale = scale_q;
    reg [1023:0] vectors [0:255];
    reg [255:0] scales [0:31];
    always @(posedge clk) begin
        if (wr) vectors[addr] <= padded;
        if (scale_wr) scales[addr[7:3]] <= positive;
        if (rd) data_q <= vectors[addr];
        if (scale_rd) scale_q <= scales[addr[7:3]];
    end
`endif
endmodule
