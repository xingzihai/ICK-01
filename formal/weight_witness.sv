// Concrete RAM simulation. A and B publish, C fails its last check while B
// is being read. After fault injections, D publishes before a slot-switch
// attack names its locked bank. All positions below are zero based.
module weight_witness (
    input wire clk, reset_n,
    output reg [15:0] events,
    output reg [6:0] faults,
    output reg [12:0] verified_a, verified_b,
    output wire reached
);
    localparam [63:0] A = 64'h11111111_000000aa, B = 64'h22222222_000000bb,
                      C = 64'h33333333_000000cc;
    reg [14:0] step;
    wire fill_a = step < 4096;
    wire fill_b = step >= 4098 && step <= 8193;
    wire fill_c = step >= 8195 && step <= 12290;
    wire fill_d = step >= 12314 && step <= 16409;
    wire rst_n = reset_n && !(step == 12296 || step == 12299 || step == 12302 ||
                              step == 12306 || step == 12309 || step == 12313 ||
                              step == 16414);
    wire [11:0] seq = fill_a ? step : fill_b ? step - 4098 :
                      fill_c ? step - 8195 : fill_d ? step - 12314 :
                      (step == 12297 || step == 12304 || step == 12311 || step == 16411) ? 1 : 0;
    wire slot = fill_b || step == 16410;
    wire [63:0] id = (slot || step == 16411) ? B : fill_c ? C :
                     step == 12304 ? {B[63:32], A[31:0]} :
                     step == 12311 ? {A[63:32], B[31:0]} : A;
    wire [15:0] scale = (slot ? 16'h3400 : 16'h3000) + seq[11:3];
    wire lock_slot = (step >= 4098 && step <= 8195) ||
                     (step >= 12293 && step <= 12295) || step == 16413;
    wire [63:0] query = step == 4097 ? {B[63:32], A[31:0]} :
                        step == 12295 ? {B[63:32], A[31:0]} :
                        lock_slot ? B : (step >= 8197 && step <= 12291) ? C : A;
    wire release_lock = step == 4096 || step == 8194 || step == 12291;
    wire [11:0] addr = fill_b ? seq : step == 8194 ? 8 :
                       (step >= 8196 && step <= 12291) ? step - 8196 :
                       step == 12294 ? 4088 : 0;
    wire w_ready, locked, lock_match;
    wire [3:0] w_fault;
    wire [95:0] rd_data;
    wire [15:0] rd_scale;
    ick_weight_store dut(
        .clk(clk), .rst_n(rst_n), .w_valid(step <= 16415), .w_ready(w_ready), .w_slot(slot),
        .w_epoch(id[63:32]), .w_tile(id[31:0]), .w_seq(seq),
        .w_last((&seq) || step == 12300), .w_data({id,20'd0,seq}),
        .w_scale(step == 12307 ? 16'h7c00 : scale), .w_ok(step != 12290), .w_fault(w_fault),
        .lock_valid(1'b1), .lock_slot(lock_slot), .lock_epoch(query[63:32]),
        .lock_tile(query[31:0]), .lock_match(lock_match), .release_lock(release_lock),
        .locked(locked), .rd_en(1'b1), .rd_addr(addr), .rd_data(rd_data), .rd_scale(rd_scale)
    );
    wire [11:0] a_index = step - 4099;
    wire [11:0] b_index = step - 8197;
    assign reached = &events && &faults && verified_a == 4096 && verified_b == 4096;
    always @(posedge clk) begin
        if (!reset_n) begin
            step <= 0;
            events <= 0;
            faults <= 0;
            verified_a <= 0;
            verified_b <= 0;
        end else begin
            step <= step + 1'b1;
            if (step >= 4099 && step <= 8194 &&
                rd_data == {A,20'd0,a_index} && rd_scale == 16'h3000 + a_index[11:3])
                verified_a <= verified_a + 1'b1;
            if (step >= 8197 && step <= 12292 &&
                rd_data == {B,20'd0,b_index} && rd_scale == 16'h3400 + b_index[11:3])
                verified_b <= verified_b + 1'b1;
            if (step == 4095 && !lock_match && w_ready) events[0] <= 1;
            if (step == 4096 && lock_match && !locked && !w_ready) events[1] <= 1;
            if (step == 4097 && locked && !lock_match && !w_ready) events[2] <= 1;
            if (step == 8193 && locked && !lock_match && w_ready) events[3] <= 1;
            if (step == 8194 && lock_match && locked && !w_ready) events[4] <= 1;
            if (step == 8195 && lock_match && !locked && w_ready &&
                rd_data == {A,32'd8} && rd_scale == 16'h3001) events[5] <= 1;
            if (step == 8196 && !lock_match && locked && w_ready) events[6] <= 1;
            if (step == 12290 && !lock_match && locked && w_ready) events[7] <= 1;
            if (step == 12291 && !lock_match && locked && w_fault == 7) events[8] <= 1;
            if (step == 12292 && !lock_match && !locked && w_fault == 7) events[9] <= 1;
            if (step == 12293 && lock_match && !locked && w_fault == 7) events[10] <= 1;
            if (step == 12295 && !lock_match && locked && w_fault == 7 &&
                rd_data == {B,32'd4088} && rd_scale == 16'h35ff) events[11] <= 1;
            if (step == 16410 && lock_match && !locked && w_ready) events[12] <= 1;
            if (step == 16411 && locked && lock_match && w_ready) events[13] <= 1;
            if (step == 16412 && locked && lock_match && w_fault == 6 &&
                rd_data == {A,32'd0} && rd_scale == 16'h3000) events[14] <= 1;
            if (step == 16415 && !locked && !lock_match && !w_fault && w_ready) events[15] <= 1;
            if (rst_n && w_fault != 0 && w_fault <= 7 && !w_ready)
                faults[w_fault - 1'b1] <= 1;
        end
    end
endmodule

`ifdef ICK_WEIGHT_WITNESS
module weight_witness_tb;
    reg clk = 0, reset_n = 0;
    wire [15:0] events;
    wire [6:0] faults;
    wire [12:0] verified_a, verified_b;
    wire reached;
    weight_witness trace(.*);
    always #1 clk = ~clk;
    initial begin
        @(negedge clk);
        reset_n = 1;
        repeat (16419) @(negedge clk);
        if (reached !== 1'b1 || trace.w_fault !== 4'd0)
            $fatal(1, "missing milestones=%h faults=%h reads=%d,%d",
                   events, faults, verified_a, verified_b);
        $display("PASS events=%h faults=%h reads=%0d,%0d cycles=%0d",
                 events, faults, verified_a, verified_b, trace.step + 1);
        $finish;
    end
endmodule
`endif
