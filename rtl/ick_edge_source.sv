// Optional DMA output register for ick_compact_store. One cycle latency,
// one transfer per clock. The return ready path is combinational.
// Payload has no reset. A valid wave starts with a scale-bearing beat.
`timescale 1ns/1ps
module ick_edge_source(
    input wire clk, rst_n,
    input wire s_valid,
    output wire s_ready,
    input wire [31:0] s_epoch, s_window,
    input wire [5:0] s_count,
    input wire [9:0] s_seq,
    input wire s_last, s_ok,
    input wire [1023:0] s_data,
    input wire [255:0] s_scale,
    output wire a_valid,
    input wire a_ready,
    output reg [31:0] a_epoch, a_window,
    output reg [5:0] a_count,
    output reg [9:0] a_seq,
    output reg a_last, a_ok,
    output reg [1023:0] a_data,
    output reg [255:0] a_scale
);
    reg full;
    assign s_ready = rst_n && (!full || a_ready);
    assign a_valid = rst_n && full;

    always @(posedge clk) begin
        if (!rst_n) full <= 1'b0;
        else if (s_ready) full <= s_valid;

        if (s_valid && s_ready) begin
            a_epoch <= s_epoch;
            a_window <= s_window;
            a_count <= s_count;
            a_seq <= s_seq;
            a_last <= s_last;
            a_ok <= s_ok;
            a_data <= s_data;
            if (s_seq[2:0]==0) a_scale <= s_scale;
        end
    end
endmodule
