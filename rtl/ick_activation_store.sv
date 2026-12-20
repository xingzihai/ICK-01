// One complete 1..32-token window, eight parallel tokens per wave.
// 1024 x 1024-bit code words and 128 x 256-bit FP32 scale words.
// Exclusive fill or read. No read-modify-write, no RAM reset.
`timescale 1ns/1ps
module ick_activation_store(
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
    reg [9:0] cursor;
    reg [69:0] tag;
    assign hit = rst_n && valid && tag=={lookup_epoch,lookup_window,lookup_count};
    assign filling = cursor!=0;
    assign a_ready = rst_n && allow_fill && !rd_en && a_fault==0;
    wire take = a_valid && a_ready;
    wire [4:0] last_token = a_count[4:0]-5'd1;
    wire final_wave = cursor[9:8]==last_token[4:3];
    wire tail = final_wave && (&cursor[7:0]);
    wire head = cursor[2:0]==0;
    wire [7:0] bad;
    wire [7:0] mask = 8'hff >> (~last_token[2:0]);
    wire [1023:0] padded;
    wire [255:0] positive;
    genvar i;
    generate for (i=0;i<8;i=i+1) begin: lane
        wire enabled = !final_wave || mask[i];
        wire [31:0] s = a_scale[32*i+:32];
        assign bad[i] = enabled && (s[31] || !(|s[30:0]) || (&s[30:23]));
        // Unused lanes may contain unknown bits from DMA. Sanitize on ingress.
        assign padded[128*i+:128] = enabled ? a_data[128*i+:128] : 128'd0;
        assign positive[32*i+:32] = enabled ? s : 32'h3f800000;
    end endgenerate
    wire [3:0] error = (a_seq!=cursor) ? 4'd1 :
                       (a_count==0 || a_count>32) ? 4'd2 :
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
            else cursor <= tail ? 10'd0 : cursor+10'd1;
        end
    end

    wire wr = take && error==0;
    wire [9:0] addr = wr ? cursor : rd_addr;
`ifdef ICK_ARRAY_MACROS
    generate for (i=0;i<32;i=i+1) begin: slice
        fakeram45_1024x32 code_ram(
            .clk(clk), .ce_in(wr || rd_en), .we_in(wr), .addr_in(addr),
            .wd_in(padded[32*i+:32]), .w_mask_in(32'hffffffff), .rd_out(rd_data[32*i+:32]));
    end endgenerate
    fakeram45_128x256 scale_ram(
        .clk(clk), .ce_in((wr && head) || (rd_en && rd_addr[2:0]==0)), .we_in(wr),
        .addr_in(addr[9:3]), .wd_in(positive), .w_mask_in({256{1'b1}}), .rd_out(rd_scale));
`else
    reg [1023:0] data_q;
    reg [255:0] scale_q;
    assign rd_data = data_q;
    assign rd_scale = scale_q;
    reg [1023:0] vectors [0:1023];
    reg [255:0] scales [0:127];
    always @(posedge clk) begin
        if (wr) begin
            vectors[addr] <= padded;
            if (head) scales[addr[9:3]] <= positive;
        end else if (rd_en) begin
            data_q <= vectors[addr];
            if (rd_addr[2:0]==0) scale_q <= scales[addr[9:3]];
        end
    end
`endif
endmodule
