// One extra elastic read stage before the page and slot muxes.
// The ten single-port SG13G2 macros retain DOUT during writes and disable.
// Advance accepts a new request while capturing the prior SRAM response.
// Two independently accessible W6 tiles, each with 4096 data words and
// 512 FP16 scale words. One ordered fill stream and one exclusive reader.
`timescale 1ns/1ps
module ick_pipe_weight_store #(
    // A proposed lease can reserve the same-slot write before tag lookup.
    // A miss then defers that write by one cycle without granting a lease.
    parameter bit RESERVE_ON_REQUEST=0
) (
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
    input  wire rd_en, advance,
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
    wire reserve = RESERVE_ON_REQUEST ? lock_valid : acquire;
    wire conflict = (locked && reader==dest) || (reserve && lock_slot==dest);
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
    wire read_word = rst_n && advance && locked && rd_en;
    wire read_head = rd_addr[2:0]==0;
    // The request metadata travels with the SRAM DOUTs, independently
    // of the current lock. Reset cancels pending work but leaves registered
    // outputs unchanged. Bubbles advance pending without replaying old data.
    reg pending, pending_bank, pending_page, pending_head;
    always @(posedge clk) begin
        if (!rst_n) pending <= 0;
        else if (advance) begin
            pending <= read_word;
            if (read_word) begin
                pending_bank <= reader;
                pending_page <= rd_addr[11];
                pending_head <= read_head;
            end
        end
    end
    wire capture = rst_n && advance && pending;
    genvar b;
    generate for (b=0; b<2; b=b+1) begin: bank
        wire wr = write_word && dest==b[0];
        wire rd = read_word && reader==b[0];
        wire [11:0] addr = wr ? cursor : rd_addr;
        // No mux of wide data between each physical SRAM and its own
        // output register. Only the returning page updates on an advance.
        wire returning = capture && pending_bank==b[0];
        wire [95:0] words [0:1];
        wire [15:0] scale_raw;
        wire capture_scale = returning && pending_head;
        reg [15:0] scale_q;
        always @(posedge clk) if (capture_scale) scale_q <= scale_raw;
        for (genvar p=0;p<2;p=p+1) begin: page
            wire [95:0] raw;
            wire capture_page = returning && pending_page==p[0];
            reg [95:0] response;
            always @(posedge clk) if (capture_page) response <= raw;
            assign words[p] = response;
            wire page_rd = rd && addr[11]==p[0];
            wire page_wr = wr && addr[11]==p[0];
            RM_IHPSG13_1P_2048x64_c2_bm_bist wide(
                .A_CLK(clk), .A_MEN(page_rd || page_wr), .A_REN(page_rd), .A_WEN(page_wr),
                .A_ADDR(addr[10:0]), .A_DIN(w_data[63:0]), .A_DOUT(raw[63:0]), .A_BM({64{1'b1}}),
                .A_DLY(1'b1), .A_BIST_EN(1'b0), .A_BIST_CLK(1'b0),
                .A_BIST_MEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_WEN(1'b0),
                .A_BIST_ADDR(11'd0), .A_BIST_DIN(64'd0), .A_BIST_BM(64'd0));
            RM_IHPSG13_1P_2048x32_c2_bm_bist narrow(
                .A_CLK(clk), .A_MEN(page_rd || page_wr), .A_REN(page_rd), .A_WEN(page_wr),
                .A_ADDR(addr[10:0]), .A_DIN(w_data[95:64]), .A_DOUT(raw[95:64]), .A_BM({32{1'b1}}),
                .A_DLY(1'b1), .A_BIST_EN(1'b0), .A_BIST_CLK(1'b0),
                .A_BIST_MEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_WEN(1'b0),
                .A_BIST_ADDR(11'd0), .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0));
        end
        wire scale_rd = rd && read_head;
        wire scale_wr = wr && head;
        RM_IHPSG13_1P_1024x16_c2_bm_bist scale_ram(
            .A_CLK(clk), .A_MEN(scale_rd || scale_wr), .A_REN(scale_rd), .A_WEN(scale_wr),
            .A_ADDR({1'b0,addr[11:3]}), .A_DIN(w_scale), .A_DOUT(scale_raw), .A_BM({16{1'b1}}),
            .A_DLY(1'b1), .A_BIST_EN(1'b0), .A_BIST_CLK(1'b0),
            .A_BIST_MEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_WEN(1'b0),
            .A_BIST_ADDR(10'd0), .A_BIST_DIN(16'd0), .A_BIST_BM(16'd0));
    end endgenerate

    // The two responses have independent provenance. On non-head reads
    // scale_bank must keep pointing to the previous group, even across slots.
    reg data_bank, data_page, scale_bank;
    always @(posedge clk) begin
        if (capture) begin
            data_bank <= pending_bank;
            data_page <= pending_page;
            if (pending_head) scale_bank <= pending_bank;
        end
    end
    assign rd_data = data_bank ? bank[1].words[data_page] : bank[0].words[data_page];
    assign rd_scale = scale_bank ? bank[1].scale_q : bank[0].scale_q;
endmodule
