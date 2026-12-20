// Two independently accessible W6 tiles, each with 4096 data words and
// 512 FP16 scale words. One ordered fill stream and one exclusive reader.
`timescale 1ns/1ps
module ick_weight_store (
    input  wire clk, rst_n,
    input  wire w_valid,
    output wire w_ready,
    input  wire w_slot,
    input  wire [31:0] w_epoch, w_tile,
    input  wire [11:0] w_seq,
    input  wire w_last,
    input  wire [95:0] w_data,
    input  wire [15:0] w_scale,
    input  wire w_ok,
    output reg  [3:0] w_fault,
    input  wire lock_valid, lock_slot,
    input  wire [31:0] lock_epoch, lock_tile,
    output wire lock_match,
    input  wire release_lock,
    output reg  locked,
    input  wire rd_en,
    input  wire [11:0] rd_addr,
    output wire [95:0] rd_data,
    output wire [15:0] rd_scale
);
    localparam [3:0] BAD_SEQ=1, BAD_LAST=2, BAD_EPOCH=3, BAD_SCALE=4,
                     BAD_TILE=5, BAD_SLOT=6, BAD_CHECK=7;
    reg [1:0] valid;
    reg [63:0] tag0, tag1;
    reg reader, writer;
    reg [11:0] cursor;

    // Match is a pure directory lookup. The reader retains its own slot
    // even if the caller changes the lookup pins while holding the lease.
    wire [63:0] lookup = lock_slot ? tag1 : tag0;
    assign lock_match = rst_n && valid[lock_slot] && lookup=={lock_epoch,lock_tile};
    wire acquire = lock_valid && lock_match && !locked;
    always @(posedge clk) begin
        if (!rst_n) begin
            locked <= 0;
            reader <= 0;
        end else if (acquire) begin
            locked <= 1;
            reader <= lock_slot;
        end else if (release_lock) locked <= 0;
    end

    // Once a stream starts, the destination is fixed. A malformed beat
    // naming another slot is consumed as an error and cannot write either.
    wire filling = |cursor;
    wire dest = filling ? writer : w_slot;
    wire [63:0] identity = writer ? tag1 : tag0;
    wire conflict = (locked && reader==dest) || (acquire && lock_slot==dest);
    assign w_ready = rst_n && (w_fault==0) && !conflict;
    wire accept = w_valid && w_ready;
    wire head = cursor[2:0]==0;
    wire tail = &cursor;
    wire bad_scale = w_scale[15] || !(|w_scale[14:0]) || (&w_scale[14:10]);
    wire [3:0] error = (w_seq!=cursor) ? BAD_SEQ :
                       (w_last!=tail) ? BAD_LAST :
                       (filling && w_slot!=writer) ? BAD_SLOT :
                       (filling && w_epoch!=identity[63:32]) ? BAD_EPOCH :
                       (filling && w_tile!=identity[31:0]) ? BAD_TILE :
                       (head && bad_scale) ? BAD_SCALE :
                       (tail && !w_ok) ? BAD_CHECK : 4'd0;
    wire write_word = accept && error==0;
    always @(posedge clk) begin
        if (!rst_n) begin
            valid <= 0;
            writer <= 0;
            cursor <= 0;
            w_fault <= 0;
        end else if (accept) begin
            // An accepted first beat retires the old tag immediately.
            // Only a fully checked last beat makes this slot visible.
            valid[dest] <= tail && error==0;
            if (!filling) begin
                writer <= w_slot;
                if (w_slot) tag1 <= {w_epoch,w_tile};
                else tag0 <= {w_epoch,w_tile};
            end
            if (error!=0) w_fault <= error;
            else cursor <= cursor + 12'd1;
        end
    end

    // One synchronous access per physical bank. Share the address between
    // read and write and leave SRAM contents untouched across reset.
    wire read_word = rst_n && locked && rd_en;
    wire read_head = rd_addr[2:0]==0;
    genvar b;
    generate for (b=0; b<2; b=b+1) begin: bank
        wire wr = write_word && dest==b[0];
        wire rd = read_word && reader==b[0];
        wire [11:0] addr = wr ? cursor : rd_addr;
`ifdef ICK_ARRAY_MACROS
        wire [95:0] data_q;
        wire [15:0] scale_q;
        wire [95:0] code_out [0:3];
        wire [15:0] scale_out [0:1];
        reg [1:0] code_page;
        reg scale_page;
        always @(posedge clk) begin
            if (rd) code_page <= addr[11:10];
            if (rd && read_head) scale_page <= addr[11];
        end
        for (genvar p=0;p<4;p=p+1) begin: page
            for (genvar col=0;col<3;col=col+1) begin: slice
                fakeram45_1024x32 u(
                    .clk(clk), .ce_in((wr || rd) && addr[11:10]==p[1:0]),
                    .we_in(wr), .addr_in(addr[9:0]), .wd_in(w_data[32*col+:32]),
                    .w_mask_in(32'hffffffff),.rd_out(code_out[p][32*col+:32]));
            end
        end
        for (genvar p=0;p<2;p=p+1) begin: sc
            fakeram45_256x16 u(
                .clk(clk), .ce_in(((wr && head) || (rd && read_head)) && addr[11]==p[0]),
                .we_in(wr), .addr_in(addr[10:3]), .wd_in(w_scale),
                .w_mask_in(16'hffff),.rd_out(scale_out[p]));
        end
        assign data_q = code_out[code_page];
        assign scale_q = scale_out[scale_page];
`else
        reg [95:0] weights [0:4095];
        reg [15:0] scales [0:511];
        reg [95:0] data_q;
        reg [15:0] scale_q;
        always @(posedge clk) begin
            if (wr) begin
                weights[addr] <= w_data;
                if (head) scales[addr[11:3]] <= w_scale;
            end else if (rd) begin
                data_q <= weights[addr];
                if (read_head) scale_q <= scales[addr[11:3]];
            end
        end
`endif
    end endgenerate

    // Remember the source of each response, not the currently held lease.
    // Release, a new acquisition and idle cycles cannot change the outputs.
    reg data_bank, scale_bank;
    always @(posedge clk) begin
        if (read_word) begin
            data_bank <= reader;
            if (read_head) scale_bank <= reader;
        end
    end
    assign rd_data = data_bank ? bank[1].data_q : bank[0].data_q;
    assign rd_scale = scale_bank ? bank[1].scale_q : bank[0].scale_q;
endmodule
