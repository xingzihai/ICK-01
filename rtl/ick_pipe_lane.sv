// A command reserves a result bank in each PE. There is no externally
// visible output until every selected lane has checked its first row.
`timescale 1ns/1ps
module ick_pipe_lane (
    input wire clk, rst_n, scan_enable,
    input wire w_valid,w_slot,w_last,w_ok,
    input wire [31:0] w_epoch,w_tile,
    input wire [11:0] w_seq,
    input wire [95:0] w_data,
    input wire [15:0] w_scale,
    output wire w_ready,
    output wire [3:0] w_fault,
    input wire acquire,cmd_slot,release_lock,
    input wire [31:0] cmd_epoch,cmd_tile,
    input wire issue, publish, sink_ready,
    input wire [1279:0] source,
    input wire [7:0] mask,
    output wire locked,
    output reg checked,drained,
    output reg [7:0] error,
    output wire valid,last_row,
    output wire [3:0] row,
    output wire [255:0] data
);
    // Request and response tags advance locally. A suppressed issue is
    // a bubble, not a stall. Spare writes can occur in either cycle.
    reg [31:0] epoch;
    reg [11:0] next_addr,seq_in,request_addr;
    reg pending,step,live;
    wire read_word = locked && issue;
    wire [1:0] ready,result,last;
    wire [3:0] other,err0,err1;
    wire [31:0] epoch0,epoch1;
    wire [255:0] raw;
    wire produced = &result;
    wire take = valid && sink_ready;
    wire done = take && last[0];
    wire w_clk,pe_clk,act_clk;
    // Clock ownership is local. One final pulse retires a pending read,
    // including a single beat surrounded by arbitrary issue bubbles.
    ick_edge_gate gw(.clk(clk),.rst_n(rst_n),.scan_enable(scan_enable),
        .request(w_valid || acquire || release_lock || read_word || pending),.gated(w_clk));
    ick_edge_gate gp(.clk(clk),.rst_n(rst_n),.scan_enable(scan_enable),
        .request(live && (!produced || take)),.gated(pe_clk));
    ick_edge_gate ga(.clk(clk),.rst_n(rst_n),.scan_enable(scan_enable),
        .request(pending),.gated(act_clk));
    reg [1279:0] bus;
    // No reset mux on the payload. It is consumed only when step is true.
    always @(posedge act_clk) bus <= source;
    wire [95:0] weights;
    wire [15:0] sw;
    wire match;
    ick_pipe_weight_store #(.RESERVE_ON_REQUEST(1)) store(
        .clk(w_clk),.rst_n(rst_n),.w_valid(w_valid),.w_ready(w_ready),
        .w_slot(w_slot),.w_epoch(w_epoch),.w_tile(w_tile),.w_seq(w_seq),
        .w_last(w_last),.w_ok(w_ok),.w_data(w_data),.w_scale(w_scale),.w_fault(w_fault),
        .lock_valid(acquire),.lock_slot(cmd_slot),.lock_epoch(cmd_epoch),
        .lock_tile(cmd_tile),.lock_match(match),.release_lock(release_lock),.locked(locked),
        .rd_en(read_word),.advance(1'b1),.rd_addr(next_addr),.rd_data(weights),.rd_scale(sw));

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

    wire inconsistent = (result[0]!=result[1]) ||
        (produced && (row!=other || last[0]!=last[1] || epoch0!=epoch || epoch1!=epoch));
    wire [7:0] local_fault = err0!=0 ? {4'h1,err0} : err1!=0 ? {4'h2,err1} :
            inconsistent ? 8'h04 : (step && !(&ready)) ? 8'h07 : 8'h00;
    // The epoch is immutable for the entire command. Validate it before
    // crossing the barrier. Check the row pair again on every transfer.
    assign valid = rst_n && checked && publish && !drained && produced &&
                   row==other && last[0]==last[1] && error==0;
    assign last_row = valid && last[0];
    for (genvar b=0;b<8;b=b+1) begin: enable
        assign data[32*b+:32] = mask[b] ? raw[32*b+:32] : 32'd0;
    end
    always @(posedge clk) begin
        if (acquire) epoch <= cmd_epoch;
        if (!rst_n || acquire || release_lock) begin
            next_addr <= 0;
            pending <= 0;
            step <= 0;
            live <= 0;
            checked <= 0;
            drained <= 0;
            error <= 0;
        end else begin
            pending <= read_word;
            step <= pending;
            if (read_word) begin
                request_addr <= next_addr;
                next_addr <= next_addr + 12'd1;
            end
            if (pending) begin
                seq_in <= request_addr;
                live <= 1;
            end
            if (locked && !drained && error==0) begin
                error <= local_fault;
                if (produced && local_fault==0) checked <= 1;
            end
            if (done) begin
                drained <= 1;
                live <= 0;
            end
        end
    end
endmodule
