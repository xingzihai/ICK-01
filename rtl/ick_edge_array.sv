// One 1..8-token activation wave per atomic command. The caller gives
// distinct windows to successive waves and may retain all W tags in place.
// Clock the W side during a spare fill even when its projection is asleep.
`timescale 1ns/1ps
module ick_edge_array #(
    parameter bit NARROW=0,
    parameter bit GATING=1,
    parameter bit ISOLATE=1
) (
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
    wire [8-1:0] hits,unused_locked,can_take,produced,last_row,take,wrong_space,bad;
    wire [7:0] errors [0:8-1];
    wire idle = rst_n && !busy && fault==0 && a_fault==0;
    assign cmd_ready = idle && !filling;
    wire launch = cmd_ready && cmd_valid;
    wire [8-1:0] missing = cmd_mask & ~hits;
    wire [7:0] launch_fault = !(|cmd_mask) ? 8'h06 : (|missing) ? 8'h01 :
                             !a_hit ? 8'h02 : (|wrong_space) ? 8'h03 : 8'h00;
    wire acquire = launch && launch_fault==0;
    wire run = rst_n && busy && !(|bad);
    wire [11:0] a_addr,w_addr,seq_out;
    wire [3:0] unused_a_row = a_addr[11:8];
    wire advance,step,a_read,w_read,wave_done;
    wire [1279:0] bus;
    wire [1279:0] low,high;
    assign out_wave = 0;
    assign out_mask = 8'hff >> (~final_token);
    assign out_last = out_valid & last_row;
    assign group_commit = wave_done;
    generate if (ISOLATE) begin: isolate
        ick_edge_split branches(.clk(clk),.rst_n(rst_n),.acquire(acquire),
            .cmd_mask(cmd_mask),.source(bus),.low(low),.high(high));
    end else begin: bypass
        assign low=bus;
        assign high=bus;
    end endgenerate
    ick_compact_store #(.NARROW(NARROW)) activations(
        .clk(clk),.rst_n(rst_n),.a_valid(a_valid),.a_ready(a_ready),
        .a_epoch(a_epoch),.a_window(a_window),.a_count(a_count),.a_seq(a_seq),
        .a_last(a_last),.a_ok(a_ok),.a_data(a_data),.a_scale(a_scale),.a_fault(a_fault),
        .allow_fill(idle && !launch),.filling(filling),.lookup_epoch(cmd_epoch),
        .lookup_window(cmd_window),.lookup_count(cmd_count),.hit(a_hit),
        .rd_en(a_read),.rd_addr({out_wave,a_addr[7:0]}),
        .rd_data(bus[1023:0]),.rd_scale(bus[1279:1024]));
    ick_shared_flow #(.N(8),.RELAY(0)) control(
        .clk(clk),.rst_n(rst_n),.run(run),.allow_read(allow_read),
        .members(members),.can_take(can_take),.produced(produced),.last_row(last_row),
        .sink_ready(out_ready),.a_read(a_read),.w_read(w_read),.advance(advance),
        .step(step),.a_addr(a_addr),.w_addr(w_addr),.seq_out(seq_out),
        .valid(out_valid),.take(take),.wave_done(wave_done));
    // No computation before the first read. A response can be consumed
    // on the *next* edge. Keep clocking a partially filled pipeline even
    // during a pause in input requests. Gate again only in SEND or at end.
    reg [7:0] live;
    always @(posedge clk) begin
        if (!rst_n || !run || wave_done) live <= 0;
        else if (a_read && a_addr==0) live <= members;
        else live <= live & ~(take & last_row);
    end
    wire unused_advance = advance;
    wire [7:0] w_clk, pe_clk;
    genvar c;
    generate for (c=0;c<8;c=c+1) begin: cluster
        assign wrong_space[c] = cmd_mask[c] && cmd_tile[c*32+16+:16]!=cmd_window[31:16];
        assign bad[c] = members[c] && errors[c]!=0;
        wire store_request = w_valid[c] || (acquire && cmd_mask[c]) ||
                             (members[c] && (w_read || group_commit));
        wire compute_request = live[c] && (!produced[c] || take[c]);
        if (GATING) begin: gates
            ick_edge_gate gw(.clk(clk),.rst_n(rst_n),.scan_enable(scan_enable),
                .request(store_request),.gated(w_clk[c]));
            ick_edge_gate gp(.clk(clk),.rst_n(rst_n),.scan_enable(scan_enable),
                .request(compute_request),.gated(pe_clk[c]));
        end else begin: ungated
            wire unused_scan=scan_enable, unused_w=store_request, unused_p=compute_request;
            assign w_clk[c]=clk;
            assign pe_clk[c]=clk;
        end
        ick_edge_lane lane(
            .w_clk(w_clk[c]),.pe_clk(pe_clk[c]),.rst_n(rst_n),.w_valid(w_valid[c]),.w_ready(w_ready[c]),
            .w_slot(w_slot[c]),.w_last(w_last[c]),.w_ok(w_ok[c]),
            .w_epoch(w_epoch[c*32+:32]),.w_tile(w_tile[c*32+:32]),.w_seq(w_seq[c*12+:12]),
            .w_data(w_data[96*c+:96]),.w_scale(w_scale[16*c+:16]),.w_fault(w_fault[4*c+:4]),
            .acquire(acquire && cmd_mask[c]),.cmd_slot(cmd_slot[c]),
            .release_lock(group_commit && members[c]),.cmd_epoch(cmd_epoch),
            .cmd_tile(cmd_tile[32*c+:32]),.match(hits[c]),.locked(unused_locked[c]),
            .w_read(w_read && members[c]),.w_addr(w_addr),.seq_in(seq_out),
            .epoch(out_epoch),.step(step && members[c]),
            .bus(c<4 ? low : high),.mask(out_mask),.take(take[c]),.can_take(can_take[c]),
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
            out_epoch <= 0;
            out_tile <= 0;
            out_window <= 0;
        end else if (launch) begin
            fault <= launch_fault;
            failed <= launch_fault==1 ? missing : launch_fault==2 ? cmd_mask : wrong_space;
            if (launch_fault==0) begin
                busy <= 1;
                members <= cmd_mask;
                final_token <= cmd_count[2:0]-3'd1;
                out_epoch <= cmd_epoch;
                out_window <= cmd_window;
                out_tile <= cmd_tile;
            end
        end else if (busy) begin
            if (|bad) begin
                busy <= 0;
                failed <= bad;
                for (j=8-1;j>=0;j=j-1)
                    if (bad[j]) fault <= errors[j];
            end else if (wave_done) begin
                busy <= 0;
            end
        end
    end
endmodule

// Data and weight state advance on separate, phase-aligned gated clocks.
module ick_edge_lane (
    input wire w_clk, pe_clk, rst_n,
    input wire w_valid, w_slot, w_last, w_ok,
    input wire [31:0] w_epoch, w_tile,
    input wire [11:0] w_seq,
    input wire [95:0] w_data,
    input wire [15:0] w_scale,
    output wire w_ready,
    output wire [3:0] w_fault,
    input wire acquire, cmd_slot, release_lock,
    input wire [31:0] cmd_epoch, cmd_tile,
    output wire match, locked,
    input wire w_read,
    input wire [11:0] w_addr, seq_in,
    input wire [31:0] epoch,
    input wire step,
    input wire [1279:0] bus,
    input wire [7:0] mask,
    input wire take,
    output wire can_take, produced, last_row,
    output wire [3:0] row,
    output wire [255:0] data,
    output wire [7:0] error
);
    wire [95:0] weights;
    wire [15:0] sw;
    ick_weight_store store(
        .clk(w_clk),.rst_n(rst_n),.w_valid(w_valid),.w_ready(w_ready),
        .w_slot(w_slot),.w_epoch(w_epoch),.w_tile(w_tile),.w_seq(w_seq),
        .w_last(w_last),.w_ok(w_ok),.w_data(w_data),.w_scale(w_scale),.w_fault(w_fault),
        .lock_valid(acquire),.lock_slot(cmd_slot),.lock_epoch(cmd_epoch),
        .lock_tile(cmd_tile),.lock_match(match),.release_lock(release_lock),.locked(locked),
        .rd_en(w_read),.rd_addr(w_addr),.rd_data(weights),.rd_scale(sw));

    wire [1:0] ready, result, last;
    wire [3:0] other, err0, err1;
    wire [31:0] epoch0, epoch1;
    wire [255:0] raw;
    ick_projection lo(.clk(pe_clk),.rst_n(rst_n),.in_valid(step),.in_ready(ready[0]),
        .in_seq(seq_in),.in_epoch(epoch),.in_last(&seq_in),.weights(weights),
        .acts(bus[511:0]),.weight_scale(sw),.act_scales(bus[1151:1024]),
        .out_valid(result[0]),.out_ready(take),.out_row(row),.out_epoch(epoch0),
        .out_last(last[0]),.out_data(raw[127:0]),.fault(err0));
    ick_projection hi(.clk(pe_clk),.rst_n(rst_n),.in_valid(step),.in_ready(ready[1]),
        .in_seq(seq_in),.in_epoch(epoch),.in_last(&seq_in),.weights(weights),
        .acts(bus[1023:512]),.weight_scale(sw),.act_scales(bus[1279:1152]),
        .out_valid(result[1]),.out_ready(take),.out_row(other),.out_epoch(epoch1),
        .out_last(last[1]),.out_data(raw[255:128]),.fault(err1));
    assign can_take = &ready;
    assign produced = &result;
    assign last_row = last[0];
    wire inconsistent = (result[0]!=result[1]) ||
        (produced && (row!=other || last[0]!=last[1] || epoch0!=epoch || epoch1!=epoch));
    assign error = err0!=0 ? {4'h1,err0} : err1!=0 ? {4'h2,err1} :
                   inconsistent ? 8'h04 : !locked ? 8'h05 : 8'h00;
    genvar b;
    generate for (b=0;b<8;b=b+1) begin: enable
        assign data[32*b+:32] = mask[b] ? raw[32*b+:32] : 32'd0;
    end endgenerate
endmodule
