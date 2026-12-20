// One registered W beat, routed to at most eight recipients in one cycle.
// Group g drives physical recipients [8*g +: 8]. Each ready bit retires
// exactly one copy. Route and per-recipient slot are provided on every beat.
// All recipients of a tile need the same route from seq=0 through seq=4095.
// The downstream weight stores check framing, identity and w_ok. Dispatch
// of the tile must await the drained final beat plus all destination checks.
`timescale 1ns/1ps
module ick_weight_multicast(
    input wire clk, rst_n,
    input wire s_valid,
    output wire s_ready,
    input wire [31:0] s_dest, s_slot, s_epoch, s_tile,
    input wire [11:0] s_seq,
    input wire s_last, s_ok,
    input wire [95:0] s_data,
    input wire [15:0] s_scale,
    output wire [1:0] m_group,
    output wire [7:0] m_valid, m_slot,
    input wire [7:0] m_ready,
    output reg [31:0] m_epoch, m_tile,
    output reg [11:0] m_seq,
    output reg m_last, m_ok,
    output reg [95:0] m_data,
    output reg [15:0] m_scale,
    output wire busy,
    output reg fault
);
    reg [31:0] pending, slots;
    assign m_group = (|pending[7:0]) ? 2'd0 :
                     (|pending[15:8]) ? 2'd1 :
                     (|pending[23:16]) ? 2'd2 : 2'd3;
    wire [4:0] base = {m_group,3'b000};
    assign m_valid = rst_n ? pending[base+:8] : 8'd0;
    assign m_slot = slots[base+:8];
    wire [31:0] remaining = pending & ~({24'd0,m_ready} << base);
    assign busy = rst_n && |pending;
    assign s_ready = rst_n && !fault && !(|remaining);

    always @(posedge clk) begin
        if (!rst_n) begin
            pending <= 0;
            fault <= 0;
        end else if (s_valid && s_ready) begin
            pending <= s_dest;
            fault <= !(|s_dest);
            slots <= s_slot;
            m_epoch <= s_epoch;
            m_tile <= s_tile;
            m_seq <= s_seq;
            m_last <= s_last;
            m_ok <= s_ok;
            m_data <= s_data;
            m_scale <= s_scale;
        end else pending <= remaining;
    end
endmodule
