// One independently writable pair of weight slots and two projection units.
// Keep this hierarchy for mapping: the relay is local to this cluster.
`timescale 1ns/1ps
module ick_shared_lane #(parameter bit RELAY=1) (
    input wire clk, rst_n,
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
    input wire advance, step,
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
        .clk(clk),.rst_n(rst_n),.w_valid(w_valid),.w_ready(w_ready),
        .w_slot(w_slot),.w_epoch(w_epoch),.w_tile(w_tile),.w_seq(w_seq),
        .w_last(w_last),.w_ok(w_ok),.w_data(w_data),.w_scale(w_scale),.w_fault(w_fault),
        .lock_valid(acquire),.lock_slot(cmd_slot),.lock_epoch(cmd_epoch),
        .lock_tile(cmd_tile),.lock_match(match),.release_lock(release_lock),.locked(locked),
        .rd_en(w_read),.rd_addr(w_addr),.rd_data(weights),.rd_scale(sw));

    wire [1279:0] local_a;
    generate if (RELAY) begin: endpoint
        reg [1279:0] sample;
        always @(posedge clk) if (advance) sample <= bus;
        assign local_a = sample;
    end else begin: direct
        assign local_a = bus;
        wire unused_advance = advance;
    end endgenerate
    wire [1:0] ready, result, last;
    wire [3:0] other, err0, err1;
    wire [31:0] epoch0, epoch1;
    wire [255:0] raw;
    ick_projection lo(.clk(clk),.rst_n(rst_n),.in_valid(step),.in_ready(ready[0]),
        .in_seq(seq_in),.in_epoch(epoch),.in_last(&seq_in),.weights(weights),
        .acts(local_a[511:0]),.weight_scale(sw),.act_scales(local_a[1151:1024]),
        .out_valid(result[0]),.out_ready(take),.out_row(row),.out_epoch(epoch0),
        .out_last(last[0]),.out_data(raw[127:0]),.fault(err0));
    ick_projection hi(.clk(clk),.rst_n(rst_n),.in_valid(step),.in_ready(ready[1]),
        .in_seq(seq_in),.in_epoch(epoch),.in_last(&seq_in),.weights(weights),
        .acts(local_a[1023:512]),.weight_scale(sw),.act_scales(local_a[1279:1152]),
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
