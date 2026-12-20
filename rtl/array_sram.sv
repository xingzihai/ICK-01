// Simulation contract for the three abstract single-port SRAM shapes.
// Synchronous read, held output on disable/write. Set write mask bits write.
// Production replacement requires rechecking the memory vendor's semantics.
`timescale 1ns/1ps

`ifdef SYNTHESIS
(* blackbox *)
`endif
module fakeram45_1024x32 (
    input wire clk,ce_in,we_in,
    input wire [9:0] addr_in,
    input wire [31:0] wd_in, w_mask_in,
    output reg [31:0] rd_out
);
`ifndef SYNTHESIS
    reg [31:0] mem [0:1023];
    always @(posedge clk) begin
        if (ce_in) begin
            if (we_in) begin
                if (!(&w_mask_in)) $fatal(1,"partial mask unsupported");
                mem[addr_in] <= wd_in;
            end else rd_out <= mem[addr_in];
        end
    end
`endif
endmodule

`ifdef SYNTHESIS
(* blackbox *)
`endif
module fakeram45_256x16 (
    input wire clk,ce_in,we_in,
    input wire [7:0] addr_in,
    input wire [15:0] wd_in, w_mask_in,
    output reg [15:0] rd_out
);
`ifndef SYNTHESIS
    reg [15:0] mem [0:255];
    always @(posedge clk) begin
        if (ce_in) begin
            if (we_in) begin
                if (!(&w_mask_in)) $fatal(1,"partial mask unsupported");
                mem[addr_in] <= wd_in;
            end else rd_out <= mem[addr_in];
        end
    end
`endif
endmodule

`ifdef SYNTHESIS
(* blackbox *)
`endif
module fakeram45_128x256 (
    input wire clk,ce_in,we_in,
    input wire [6:0] addr_in,
    input wire [255:0] wd_in, w_mask_in,
    output reg [255:0] rd_out
);
`ifndef SYNTHESIS
    reg [255:0] mem [0:127];
    always @(posedge clk) begin
        if (ce_in) begin
            if (we_in) begin
                if (!(&w_mask_in)) $fatal(1,"partial mask unsupported");
                mem[addr_in] <= wd_in;
            end else rd_out <= mem[addr_in];
        end
    end
`endif
endmodule
