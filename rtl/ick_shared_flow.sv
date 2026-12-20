// One ordered stream feeds all selected clusters. Output rows advance
// independently. Only the end of a wave is a barrier.
`timescale 1ns/1ps
module ick_shared_flow #(
    parameter integer N=8,
    parameter bit RELAY=1
) (
    input wire clk, rst_n, run, allow_read,
    input wire [N-1:0] members, can_take, produced, last_row, sink_ready,
    output wire a_read, w_read, advance, step,
    output wire [11:0] a_addr, w_addr, seq_out,
    output wire [N-1:0] valid, take,
    output wire wave_done
);
    reg [12:0] fetch;
    reg [11:0] seq_q;
    reg loaded;
    reg [N-1:0] drained;
    assign step = run && loaded && &(can_take | ~members);
    assign advance = run && (!loaded || step);
    assign a_read = advance && allow_read && !fetch[12];
    assign a_addr = fetch[11:0];
    assign seq_out = seq_q;

    // In registered mode the W read and the relay sample the A response
    // together. A downstream stall holds both and the pending A address.
    generate if (RELAY) begin: piped
        reg pending;
        reg [11:0] address;
        assign w_read = advance && pending;
        assign w_addr = address;
        always @(posedge clk) begin
            if (!rst_n || !run || wave_done) pending <= 0;
            else if (advance) begin
                pending <= a_read;
                if (a_read) address <= a_addr;
            end
        end
    end else begin: direct
        assign w_read = a_read;
        assign w_addr = a_addr;
    end endgenerate

    assign valid = produced & members & ~drained & {N{run}};
    assign take = valid & sink_ready;
    wire [N-1:0] finished = drained | (take & last_row);
    assign wave_done = run && (|members) && &(finished | ~members);
    always @(posedge clk) begin
        if (!rst_n || !run || wave_done) begin
            drained <= 0;
            fetch <= 0;
            loaded <= 0;
        end else begin
            drained <= finished;
            if (a_read) fetch <= fetch + 13'd1;
            if (advance) begin
                loaded <= w_read;
                if (w_read) seq_q <= w_addr;
            end
        end
    end
endmodule
