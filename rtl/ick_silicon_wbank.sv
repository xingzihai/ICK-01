// Registered 2048 x 64 activation bank for the IHP SG13G2 1P SRAM.
// A command sampled at edge N reaches SRAM at N+1. A read returns at N+2.
// Synchronous reset discards pending commands, including uncommitted writes.
// Contents are retained; read data is unspecified when rvalid=0.
module ick_silicon_wbank (
    input wire clk, rst_n, valid, write,
    input wire [10:0] addr,
    input wire [63:0] wdata, wmask,
    output reg [63:0] rdata,
    output reg rvalid
);
    reg [10:0] addr_q;
    reg [63:0] data_q, mask_q;
    reg valid_q, write_q, read_q, pending;
    wire [63:0] ram_data;
    always @(posedge clk) begin
        addr_q  <= addr;
        data_q  <= wdata;
        mask_q  <= wmask;
        valid_q <= rst_n && valid;
        write_q <= rst_n && valid && write;
        read_q  <= rst_n && valid && !write;
        pending <= rst_n && read_q;
        rvalid  <= rst_n && pending;
        rdata   <= ram_data;
    end

    RM_IHPSG13_1P_2048x64_c2_bm_bist u_ram (
        .A_CLK(clk), .A_MEN(valid_q && rst_n),
        .A_WEN(write_q), .A_REN(read_q), .A_ADDR(addr_q),
        .A_DIN(data_q), .A_BM(mask_q), .A_DOUT(ram_data), .A_DLY(1'b1),
        .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0),
        .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
        .A_BIST_ADDR(11'b0), .A_BIST_DIN(64'b0), .A_BIST_BM(64'b0)
    );
endmodule
