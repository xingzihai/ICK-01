// A deterministic, reset-reachable example at the original 4096 beat depth.
// The induction harness never imports or constrains its inputs with this file.
module projection_witness(
    input wire clk, reset_n,
    output reg [7:0] milestones, faults,
    output reg [15:0] rows,
    output wire reached
);
    reg [13:0] step;
    wire first = step < 4096;
    wire second = step >= 4132 && step <= 8227;
    wire [11:0] seq = first ? step[11:0] : second ? step - 4132 :
                      (step == 8247 || step == 8254) ? 1 : 0;
    wire rst_n = reset_n && !(step == 8246 || step == 8249 || step == 8252 ||
                              step == 8256 || step == 8259 || step == 8262 ||
                              step == 8265 || step == 8283);
    wire in_valid = step < 8266 || step == 8284;
    wire pe_ready = step != 4131;
    // Fifteen writes in LOAD and the final write on the last legal DRAIN
    // cycle. Omit that write on frame two. Later force 16 early writes.
    wire row_valid = ((first || second) && seq != 0 && seq[7:0] == 0) ||
                     step == 4111 || (step >= 8266 && step <= 8281);
    wire [3:0] data_id = step == 4111 ? 4'd15 : seq[11:8] - 4'd1;
    wire [127:0] row_data = {32{data_id}};
    wire out_ready = step != 4113 && step != 4129;
    wire fp_error = !out_ready || step == 8263;
    wire in_ready, out_valid, out_last;
    wire [31:0] out_epoch;
    wire [3:0] out_row, fault;
    wire [127:0] out_data;
    ick_projection dut(
        .clk(clk), .rst_n(rst_n), .pe_ready(pe_ready), .fp_error(fp_error),
        .row_valid(row_valid), .row_data(row_data),
        .weights(96'b0), .acts(512'b0), .in_ready(in_ready), .in_valid(in_valid),
        .in_seq(seq), .in_last(seq == 4095 || step == 8250),
        .in_epoch(step == 8254 ? 32'habbacafe : 32'h12345678),
        .weight_scale(step == 8257 ? 16'b0 : 16'h3c00),
        .act_scales(step == 8260 ? 128'b0 : {4{32'h3f800000}}),
        .out_valid(out_valid), .out_ready(out_ready), .out_data(out_data),
        .out_last(out_last), .out_row(out_row), .out_epoch(out_epoch), .fault(fault)
    );
    assign reached = &{milestones, faults, rows};
    always @(posedge clk) begin
        if (!reset_n) begin
            step <= 0;
            milestones <= 0;
            faults <= 0;
            rows <= 0;
        end else begin
            step <= step + 1'b1;
            if (step == 4095 && in_ready && in_valid) milestones[0] <= 1;
            if (step == 4113 && out_valid && !out_ready && !in_ready) milestones[1] <= 1;
            if (step == 4129 && out_last && !out_ready && !in_ready) milestones[2] <= 1;
            if (step == 4130 && out_last && out_ready && out_valid) milestones[3] <= 1;
            if (step == 4132 && in_ready && in_valid) milestones[4] <= 1;
            if (step == 8227 && in_ready && in_valid) milestones[5] <= 1;
            if (step == 8245 && fault == 8 && !out_valid && !in_ready) milestones[6] <= 1;
            if (step == 8284 && in_ready && in_valid && fault == 0) milestones[7] <= 1;
            if (out_valid && out_ready && out_epoch == 32'h12345678 &&
                out_data == {32{out_row}} && out_last == (out_row == 15))
                rows[out_row] <= 1;
            if (rst_n && fault != 0 && fault <= 8 && !in_ready && !out_valid)
                faults[fault - 1'b1] <= 1;
        end
    end
endmodule
