// Two 4-token FP32 projection engines consume one shared W6 stream.
// One command applies a resident tile to 1..32 tokens in consecutive waves.
// cmd_tile and cmd_window share a 16-bit input-space key in their high halves.
// Results are provisional until out_last handshakes. Consumers must discard
// an uncommitted command on fault/reset. Faults on the spare W port are isolated.
`timescale 1ns/1ps
module ick_array (
    input wire clk, rst_n,
    input wire w_valid,
    output wire w_ready,
    input wire w_slot,
    input wire [31:0] w_epoch, w_tile,
    input wire [11:0] w_seq,
    input wire w_last, w_ok,
    input wire [95:0] w_data,
    input wire [15:0] w_scale,
    output wire [3:0] w_fault,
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
    input wire cmd_slot,
    input wire [31:0] cmd_epoch, cmd_tile, cmd_window,
    input wire [5:0] cmd_count,
    output reg busy,
    output reg [7:0] fault,
    output wire out_valid,
    input wire out_ready,
    output reg [31:0] out_epoch, out_tile, out_window,
    output reg [1:0] out_wave,
    output wire [3:0] out_row,
    output wire [7:0] out_mask,
    output wire [255:0] out_data,
    output wire out_last
);
    wire a_hit, w_hit, filling, locked, release_lock;
    wire idle = rst_n && !busy && fault==0 && a_fault==0;
    assign cmd_ready = idle && !filling;
    wire launch = cmd_valid && cmd_ready;
    wire [7:0] launch_error = !w_hit ? 8'h01 : !a_hit ? 8'h02 :
                              cmd_tile[31:16]!=cmd_window[31:16] ? 8'h03 : 8'h00;
    wire lock_request = launch && launch_error==0;
    wire [95:0] weights;
    wire [15:0] sw;
    wire [1023:0] acts;
    wire [255:0] sa;
    wire [1:0] can_accept, produced, last;
    wire [3:0] row0, row1, fault0, fault1;
    wire [31:0] epoch0, epoch1;
    reg [4:0] final_token;
    reg [12:0] fetch;
    reg [11:0] seq_q;
    reg buffered;
    wire active = busy && rst_n && fault==0;
    wire step = active && buffered && (&can_accept);
    // One synchronous read in flight. Hold the address response and all
    // metadata if either projection engine cannot consume the current beat.
    wire issue = active && locked && !fetch[12] && (!buffered || step);

    ick_weight_store weights_ram(
        .clk(clk),.rst_n(rst_n),.w_valid(w_valid),.w_ready(w_ready),
        .w_slot(w_slot),.w_epoch(w_epoch),.w_tile(w_tile),.w_seq(w_seq),
        .w_last(w_last),.w_ok(w_ok),.w_data(w_data),.w_scale(w_scale),.w_fault(w_fault),
        .lock_valid(lock_request),.lock_slot(cmd_slot),.lock_epoch(cmd_epoch),
        .lock_tile(cmd_tile),.lock_match(w_hit),.release_lock(release_lock),.locked(locked),
        .rd_en(issue),.rd_addr(fetch[11:0]),.rd_data(weights),.rd_scale(sw));
    ick_activation_store activation_ram(
        .clk(clk),.rst_n(rst_n),.a_valid(a_valid),.a_ready(a_ready),
        .a_epoch(a_epoch),.a_window(a_window),.a_count(a_count),.a_seq(a_seq),
        .a_last(a_last),.a_ok(a_ok),.a_data(a_data),.a_scale(a_scale),.a_fault(a_fault),
        .allow_fill(idle && !launch),.filling(filling),.lookup_epoch(cmd_epoch),
        .lookup_window(cmd_window),.lookup_count(cmd_count),.hit(a_hit),
        .rd_en(issue),.rd_addr({out_wave,fetch[7:0]}),.rd_data(acts),.rd_scale(sa));

    wire pair = &produced;
    wire inconsistent = produced[0]!=produced[1] ||
                        (pair && (row0!=row1 || last[0]!=last[1] ||
                                  epoch0!=out_epoch || epoch1!=out_epoch));
    wire [7:0] exec_error = fault0!=0 ? {4'h1,fault0} :
                            fault1!=0 ? {4'h2,fault1} :
                            inconsistent ? 8'h04 : !locked ? 8'h05 : 8'h00;
    wire [255:0] raw;
    wire [7:0] tail_mask = 8'hff >> (~final_token[2:0]);
    assign out_valid = active && pair && exec_error==0;
    wire retire = out_valid && out_ready;
    wire wave_done = retire && last[0];
    wire final_wave = out_wave==final_token[4:3];
    assign out_last = out_valid && last[0] && final_wave;
    assign release_lock = wave_done && final_wave;
    assign out_row = row0;
    genvar b;
    generate for (b=0;b<8;b=b+1) begin: output_lane
        assign out_mask[b] = !final_wave || tail_mask[b];
        assign out_data[32*b+:32] = out_mask[b] ? raw[32*b+:32] : 32'd0;
    end endgenerate
    // Joint handshakes prevent one engine from retiring a token group alone.
    ick_projection lo(
        .clk(clk),.rst_n(rst_n),.in_valid(step),.in_ready(can_accept[0]),
        .in_seq(seq_q),.in_epoch(out_epoch),.in_last(&seq_q),.weights(weights),
        .acts(acts[511:0]),.weight_scale(sw),.act_scales(sa[127:0]),
        .out_valid(produced[0]),.out_ready(retire),.out_row(row0),.out_epoch(epoch0),
        .out_last(last[0]),.out_data(raw[127:0]),.fault(fault0));
    ick_projection hi(
        .clk(clk),.rst_n(rst_n),.in_valid(step),.in_ready(can_accept[1]),
        .in_seq(seq_q),.in_epoch(out_epoch),.in_last(&seq_q),.weights(weights),
        .acts(acts[1023:512]),.weight_scale(sw),.act_scales(sa[255:128]),
        .out_valid(produced[1]),.out_ready(retire),.out_row(row1),.out_epoch(epoch1),
        .out_last(last[1]),.out_data(raw[255:128]),.fault(fault1));

    always @(posedge clk) begin
        if (!rst_n) begin
            busy <= 0;
            fault <= 0;
            buffered <= 0;
            fetch <= 0;
            out_wave <= 0;
            final_token <= 0;
            out_epoch <= 0;
            out_tile <= 0;
            out_window <= 0;
        end else if (launch) begin
            fault <= launch_error;
            if (launch_error==0) begin
                busy <= 1;
                out_epoch <= cmd_epoch;
                out_tile <= cmd_tile;
                out_window <= cmd_window;
                out_wave <= 0;
                final_token <= cmd_count[4:0]-5'd1;
                buffered <= 0;
                fetch <= 0;
            end
        end else if (active) begin
            if (exec_error!=0) begin
                busy <= 0;
                fault <= exec_error;
            end else if (wave_done) begin
                busy <= !final_wave;
                if (!final_wave) out_wave <= out_wave+2'd1;
                fetch <= 0;
                buffered <= 0;
            end else begin
                if (issue) begin
                    seq_q <= fetch[11:0];
                    fetch <= fetch+13'd1;
                    buffered <= 1;
                end else if (step) buffered <= 0;
            end
        end
    end
endmodule
