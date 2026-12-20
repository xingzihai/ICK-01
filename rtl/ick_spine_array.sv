// 2026-12-20 ICK-01. Split capture from reservation and isolate physical columns.
// Eight local issue counters. Reserve and validate a whole frame before
// publication. Release all locks together, one cycle after the last take.
`timescale 1ns/1ps
module ick_spine_array (
    input wire clk, rst_n, scan_enable,
    input wire [8-1:0] w_valid, w_slot, w_last, w_ok,
    output wire [8-1:0] w_ready,
    input wire [32*8-1:0] w_epoch, w_tile,
    input wire [12*8-1:0] w_seq,
    input wire [96*8-1:0] w_data,
    input wire [16*8-1:0] w_scale,
    output wire [4*8-1:0] w_fault,
    input wire a_valid,
    output wire a_ready,
    input wire [31:0] a_epoch, a_window,
    input wire [5:0] a_count,
    input wire [9:0] a_seq,
    input wire a_last, a_ok,
    input wire [1023:0] a_data,
    input wire [255:0] a_scale,
    output wire [3:0] a_fault,
    input wire cmd_valid,
    output wire cmd_ready,
    input wire [8-1:0] cmd_mask, cmd_slot,
    input wire [31:0] cmd_epoch, cmd_window,
    input wire [32*8-1:0] cmd_tile,
    input wire [5:0] cmd_count,
    input wire allow_read,
    output reg busy,
    output reg [7:0] fault,
    output reg [8-1:0] failed,
    output wire [8-1:0] out_valid, out_last,
    input wire [8-1:0] out_ready,
    output reg [31:0] out_epoch, out_window,
    output reg [32*8-1:0] out_tile,
    output wire [1:0] out_wave,
    output wire [4*8-1:0] out_row,
    output wire [7:0] out_mask,
    output wire [256*8-1:0] out_data,
    output wire group_commit
);
    reg [8-1:0] members;
    reg [2:0] final_token;
    wire filling,a_hit;
    wire [7:0] locks,checked,drained,wrong_space,bad;
    wire [7:0] errors [0:8-1];
    wire idle = rst_n && !busy && fault==0 && a_fault==0;
    assign cmd_ready = idle && !filling;
    wire launch = cmd_ready && cmd_valid;
    // Backpressure selected write streams during command capture, even on a
    // tag miss. The lane reserves the captured slot on the following edge.
    reg [7:0] slots;
    reg dispatch;
    reg [7:0] grant;
    wire [7:0] ready_local;
    wire [7:0] capture = cmd_mask & {8{launch}};
    assign w_ready = ready_local & ~capture;
    always @(posedge clk) begin
        dispatch <= rst_n && launch;
        grant <= capture;
        if (launch) slots <= cmd_slot;
    end
    reg admitting, cancel, a_miss;
    reg [7:0] bad_space;
    wire [7:0] missing = members & ~locks;
    wire [7:0] launch_fault = !(|members) ? 8'h06 : (|missing) ? 8'h01 :
                             a_miss ? 8'h02 : (|bad_space) ? 8'h03 : 8'h00;
    always @(posedge clk) begin
        admitting <= rst_n && dispatch;
        cancel <= rst_n && busy && !dispatch && (admitting ? launch_fault!=0 : |bad);
        if (launch) begin
            a_miss <= !a_hit;
            bad_space <= wrong_space;
        end
    end
    reg [12:0] fetch;
    reg publish;
    wire [11:0] a_addr=fetch[11:0];
    wire a_read=rst_n && busy && !dispatch && !admitting && !fetch[12] && allow_read;
    wire [1279:0] bus;
    assign out_wave = 0;
    assign out_mask = 8'hff >> (~final_token);
    assign group_commit = rst_n && busy && publish && !(|bad) && (&(drained | ~members));
    always @(posedge clk) begin
        if (!rst_n || !busy || dispatch || group_commit || |bad) begin
            publish <= 0;
            fetch <= 0;
        end else begin
            if (&(checked | ~members)) publish <= 1;
            if (a_read) fetch <= fetch + 13'd1;
        end
    end
    ick_silicon_selective_store activations(
        .clk(clk),.rst_n(rst_n),.a_valid(a_valid),.a_ready(a_ready),
        .a_epoch(a_epoch),.a_window(a_window),.a_count(a_count),.a_seq(a_seq),
        .a_last(a_last),.a_ok(a_ok),.a_data(a_data),.a_scale(a_scale),.a_fault(a_fault),
        .allow_fill(idle && !launch),.filling(filling),.lookup_epoch(cmd_epoch),
        .lookup_window(cmd_window),.lookup_count(cmd_count),.hit(a_hit),
        .rd_en(a_read),.rd_addr({out_wave,a_addr[7:0]}),
        .rd_data(bus[1023:0]),.rd_scale(bus[1279:1024]));
    // Commands keep the same membership until the next capture. Holding
    // the enables across idle time avoids a gratuitous transition at commit.
    wire west_on = |(members & 8'h33);
    wire east_on = |(members & 8'hcc);
    wire [1279:0] west, east;
`ifdef ICK_SPINE_MAP
    for (genvar b=0;b<1280;b=b+1) begin: split
        sg13g2_and2_2 w(.A(bus[b]),.B(west_on),.X(west[b]));
        sg13g2_and2_2 e(.A(bus[b]),.B(east_on),.X(east[b]));
    end
`else
    assign west = bus & {1280{west_on}};
    assign east = bus & {1280{east_on}};
`endif
    genvar c;
    generate for (c=0;c<8;c=c+1) begin: cluster
        assign wrong_space[c] = cmd_mask[c] && cmd_tile[c*32+16+:16]!=cmd_window[31:16];
        assign bad[c] = members[c] && (!locks[c] || errors[c]!=0);
        ick_pipe_lane lane(
            .clk(clk),.scan_enable(scan_enable),.rst_n(rst_n),.w_valid(w_valid[c] && !capture[c]),.w_ready(ready_local[c]),
            .w_slot(w_slot[c]),.w_last(w_last[c]),.w_ok(w_ok[c]),
            .w_epoch(w_epoch[c*32+:32]),.w_tile(w_tile[c*32+:32]),.w_seq(w_seq[c*12+:12]),
            .w_data(w_data[96*c+:96]),.w_scale(w_scale[16*c+:16]),.w_fault(w_fault[4*c+:4]),
            .acquire(grant[c]),.cmd_slot(slots[c]),
            .release_lock((group_commit || cancel) && members[c]),.cmd_epoch(out_epoch),
            .cmd_tile(out_tile[32*c+:32]),.locked(locks[c]),
            .issue(a_read),.publish(publish),.source((c%4)<2 ? west : east),.mask(out_mask),
            .checked(checked[c]),.drained(drained[c]),.sink_ready(out_ready[c]),
            .valid(out_valid[c]),.last_row(out_last[c]),.row(out_row[4*c+:4]),
            .data(out_data[256*c+:256]),.error(errors[c]));
    end endgenerate
    // On multiple faults retain the full failing bitmap and lowest index code.
    integer j;
    always @(posedge clk) begin
        if (!rst_n) begin
            busy <= 0;
            fault <= 0;
            failed <= 0;
            members <= 0;
            final_token <= 0;
            out_epoch <= 0;
            out_tile <= 0;
            out_window <= 0;
        end else if (launch) begin
            busy <= 1;
            members <= cmd_mask;
            final_token <= cmd_count[2:0]-3'd1;
            out_epoch <= cmd_epoch;
            out_window <= cmd_window;
            out_tile <= cmd_tile;
        end else if (admitting) begin
            fault <= launch_fault;
            failed <= launch_fault==1 ? missing : launch_fault==2 ? members : bad_space;
            busy <= launch_fault==0;
        end else if (busy && !dispatch) begin
            if (|bad) begin
                busy <= 0;
                failed <= bad;
                for (j=8-1;j>=0;j=j-1)
                    if (bad[j]) fault <= locks[j] ? errors[j] : 8'h05;
            end else if (group_commit) begin
                busy <= 0;
            end
        end
    end
endmodule
