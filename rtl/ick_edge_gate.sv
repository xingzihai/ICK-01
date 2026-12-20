// The ASIC and simulation views implement a low-level transparent enable.
// Synchronous reset MUST propagate a clock. scan_enable is a static test pin.
`timescale 1ns/1ps
module ick_edge_gate(
    input wire clk, rst_n, request, scan_enable,
    output wire gated
);
    wire enable = !rst_n || request;
`ifdef ICK_EDGE_CELLS
    CLKGATETST_X4 icg(.CK(clk),.E(enable),.SE(scan_enable),.GCK(gated));
`else
    logic opened;
    always_latch if (!clk) opened = enable || scan_enable;
    assign gated = clk && opened;
`endif
endmodule

// Membership changes only on admission. Never decode a moving DMA mask
// directly on the SRAM read path. Disabled branches clamp to zero.
module ick_edge_split(
    input wire clk, rst_n, acquire,
    input wire [7:0] cmd_mask,
    input wire [1279:0] source,
    output wire [1279:0] low, high
);
    reg [1:0] pass;
    always @(posedge clk) begin
        if (!rst_n) pass <= 0;
        else if (acquire) pass <= {|cmd_mask[7:4],|cmd_mask[3:0]};
    end
`ifdef ICK_EDGE_CELLS
    for (genvar i=0;i<1280;i=i+1) begin: gate
        AND2_X4 left(.A1(source[i]),.A2(pass[0]),.ZN(low[i]));
        AND2_X4 right(.A1(source[i]),.A2(pass[1]),.ZN(high[i]));
    end
`else
    assign low=source & {1280{pass[0]}};
    assign high=source & {1280{pass[1]}};
`endif
endmodule
