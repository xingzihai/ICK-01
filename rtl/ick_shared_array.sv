// N independent output clusters with one A window. One command per group,
// common epoch/window/count, per-member tile and slot. All rows, including
// per-lane out_last, are provisional until the group_commit edge.
`timescale 1ns/1ps
module ick_shared_array #(
    parameter integer N=8,
    parameter bit RELAY=1
) (
    input wire clk, rst_n,
    input wire [N-1:0] w_valid, w_slot, w_last, w_ok,
    output wire [N-1:0] w_ready,
    input wire [32*N-1:0] w_epoch, w_tile,
    input wire [12*N-1:0] w_seq,
    input wire [96*N-1:0] w_data,
    input wire [16*N-1:0] w_scale,
    output wire [4*N-1:0] w_fault,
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
    input wire [N-1:0] cmd_mask, cmd_slot,
    input wire [31:0] cmd_epoch, cmd_window,
    input wire [32*N-1:0] cmd_tile,
    input wire [5:0] cmd_count,
    input wire allow_read,
    output reg busy,
    output reg [7:0] fault,
    output reg [N-1:0] failed,
    output wire [N-1:0] out_valid, out_last,
    input wire [N-1:0] out_ready,
    output reg [31:0] out_epoch, out_window,
    output reg [32*N-1:0] out_tile,
    output reg [1:0] out_wave,
    output wire [4*N-1:0] out_row,
    output wire [7:0] out_mask,
    output wire [256*N-1:0] out_data,
    output wire group_commit
);
    reg [N-1:0] members;
    reg [4:0] final_token;
    wire filling,a_hit;
    wire [N-1:0] hits,unused_locked,can_take,produced,last_row,take,wrong_space,bad;
    wire [7:0] errors [0:N-1];
    wire idle = rst_n && !busy && fault==0 && a_fault==0;
    assign cmd_ready = idle && !filling;
    wire launch = cmd_ready && cmd_valid;
    wire [N-1:0] missing = cmd_mask & ~hits;
    wire [7:0] launch_fault = !(|cmd_mask) ? 8'h06 : (|missing) ? 8'h01 :
                             !a_hit ? 8'h02 : (|wrong_space) ? 8'h03 : 8'h00;
    wire acquire = launch && launch_fault==0;
    wire run = rst_n && busy && !(|bad);
    wire [11:0] a_addr,w_addr,seq_out;
    wire [3:0] unused_a_row = a_addr[11:8];
    wire advance,step,a_read,w_read,wave_done;
    wire [1279:0] bus;
    wire final_wave = out_wave==final_token[4:3];
    assign out_mask = final_wave ? (8'hff >> (~final_token[2:0])) : 8'hff;
    assign out_last = out_valid & last_row & {N{final_wave}};
    assign group_commit = wave_done && final_wave;
    ick_activation_store activations(
        .clk(clk),.rst_n(rst_n),.a_valid(a_valid),.a_ready(a_ready),
        .a_epoch(a_epoch),.a_window(a_window),.a_count(a_count),.a_seq(a_seq),
        .a_last(a_last),.a_ok(a_ok),.a_data(a_data),.a_scale(a_scale),.a_fault(a_fault),
        .allow_fill(idle && !launch),.filling(filling),.lookup_epoch(cmd_epoch),
        .lookup_window(cmd_window),.lookup_count(cmd_count),.hit(a_hit),
        .rd_en(a_read),.rd_addr({out_wave,a_addr[7:0]}),
        .rd_data(bus[1023:0]),.rd_scale(bus[1279:1024]));
    ick_shared_flow #(.N(N),.RELAY(RELAY)) control(
        .clk(clk),.rst_n(rst_n),.run(run),.allow_read(allow_read),
        .members(members),.can_take(can_take),.produced(produced),.last_row(last_row),
        .sink_ready(out_ready),.a_read(a_read),.w_read(w_read),.advance(advance),
        .step(step),.a_addr(a_addr),.w_addr(w_addr),.seq_out(seq_out),
        .valid(out_valid),.take(take),.wave_done(wave_done));
    genvar c;
    generate for (c=0;c<N;c=c+1) begin: cluster
        assign wrong_space[c] = cmd_mask[c] && cmd_tile[c*32+16+:16]!=cmd_window[31:16];
        assign bad[c] = members[c] && errors[c]!=0;
        ick_shared_lane #(.RELAY(RELAY)) lane(
            .clk(clk),.rst_n(rst_n),.w_valid(w_valid[c]),.w_ready(w_ready[c]),
            .w_slot(w_slot[c]),.w_last(w_last[c]),.w_ok(w_ok[c]),
            .w_epoch(w_epoch[c*32+:32]),.w_tile(w_tile[c*32+:32]),.w_seq(w_seq[c*12+:12]),
            .w_data(w_data[96*c+:96]),.w_scale(w_scale[16*c+:16]),.w_fault(w_fault[4*c+:4]),
            .acquire(acquire && cmd_mask[c]),.cmd_slot(cmd_slot[c]),
            .release_lock(group_commit && members[c]),.cmd_epoch(cmd_epoch),
            .cmd_tile(cmd_tile[32*c+:32]),.match(hits[c]),.locked(unused_locked[c]),
            .w_read(w_read && members[c]),.w_addr(w_addr),.seq_in(seq_out),
            .epoch(out_epoch),.advance(advance && members[c]),.step(step && members[c]),
            .bus(bus),.mask(out_mask),.take(take[c]),.can_take(can_take[c]),
            .produced(produced[c]),.last_row(last_row[c]),.row(out_row[4*c+:4]),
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
            out_wave <= 0;
            out_epoch <= 0;
            out_tile <= 0;
            out_window <= 0;
        end else if (launch) begin
            fault <= launch_fault;
            failed <= launch_fault==1 ? missing : launch_fault==2 ? cmd_mask : wrong_space;
            if (launch_fault==0) begin
                busy <= 1;
                members <= cmd_mask;
                final_token <= cmd_count[4:0]-5'd1;
                out_wave <= 0;
                out_epoch <= cmd_epoch;
                out_window <= cmd_window;
                out_tile <= cmd_tile;
            end
        end else if (busy) begin
            if (|bad) begin
                busy <= 0;
                failed <= bad;
                for (j=N-1;j>=0;j=j-1)
                    if (bad[j]) fault <= errors[j];
            end else if (wave_done) begin
                busy <= !final_wave;
                if (!final_wave) out_wave <= out_wave+2'd1;
            end
        end
    end
endmodule
