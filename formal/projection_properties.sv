// The Yosys script removes only the two datapath instances. All four new
// input ports are unconstrained on every clock, even during reset or stalls.
module projection_properties(
    input wire clk, rst_n, in_valid, in_last, out_ready,
    input wire [11:0] in_seq,
    input wire [31:0] in_epoch,
    input wire [95:0] weights,
    input wire [511:0] acts,
    input wire [15:0] weight_scale,
    input wire [127:0] act_scales,
    input wire pe_ready, row_valid, fp_error,
    input wire [127:0] row_data,
    output wire reset_ok, fault_ok, counts_ok, ports_ok, stall_ok, ok
);
    wire in_ready, out_valid, out_last;
    wire [31:0] out_epoch;
    wire [3:0] out_row, fault;
    wire [127:0] out_data;
    wire [2:0] state;
    wire [11:0] beat;
    wire [3:0] wr_row, drain_cycles;
    ick_projection dut(.*);

    // The scoreboard counts transactions, not cycles. Extra counter bits
    // distinguish an empty frame from 4096 beats or 16 completed writes.
    reg started = 0, fresh = 0;
    reg [12:0] received;
    reg [4:0] stored, sent, waiting;
    reg [31:0] tag;
    reg [3:0] error;
    reg prime;
    wire load = received < 4096;
    wire drain = !load && stored < 16;
    wire send = !load && !drain && !prime;
    wire can_take = rst_n && !error && load && pe_ready;
    wire take = can_take && in_valid;
    wire can_send = rst_n && !error && send;
    wire give = can_send && out_ready;
    wire writing = row_valid && (load || drain);
    wire head = received[2:0] == 0;
    wire last = received == 4095;
    wire [3:0] bad_scale;
    genvar i;
    generate for (i=0; i<4; i=i+1) begin: act_limits
        wire [31:0] scale = act_scales[32*i+:32];
        assign bad_scale[i] = !scale || scale > 32'h7f7fffff;
    end endgenerate
    wire [3:0] packet_error =
        in_seq != received ? 1 :
        in_last != last ? 2 :
        received != 0 && in_epoch != tag ? 3 :
        head && (!weight_scale || weight_scale > 16'h7bff) ? 4 :
        head && |bad_scale ? 5 : 0;
    wire [3:0] next_error =
        (load || drain) && fp_error ? 6 :
        writing && ((load && stored >= 15) || (drain && stored != 15)) ? 7 :
        drain && !row_valid && waiting == 15 ? 8 :
        take ? packet_error : 0;

    always @(posedge clk) begin
        fresh <= !rst_n;
        if (!rst_n) started <= 1;
        if (!rst_n || (give && sent == 15)) begin
            received <= 0;
            stored <= 0;
            sent <= 0;
            waiting <= 0;
            tag <= 0;
            prime <= 0;
            error <= 0;
        end else if (!error) begin
            error <= next_error;
            if (take) begin
                received <= received + 1'b1;
                if (!received) tag <= in_epoch;
            end
            if (writing) stored <= stored + 1'b1;
            if (give) sent <= sent + 1'b1;
            if (drain) waiting <= waiting + 1'b1;
            prime <= drain && row_valid;
        end
    end

    // Keep the real result RAM and read register in the proof. Payload can
    // be arbitrary, but a stalled transaction must retain all 165 bits.
    reg stalled;
    reg [164:0] previous;
    wire [164:0] payload = {out_data, out_epoch, out_row, out_last};
    always @(posedge clk) begin
        stalled <= out_valid && !out_ready;
        previous <= payload;
    end

    assign reset_ok = (rst_n || (!in_ready && !out_valid && !out_last)) &&
        (!fresh || (started && !state && !fault && !beat && !wr_row &&
                    !drain_cycles && !out_epoch && !out_row));
    assign fault_ok = !started || (fault == error && error <= 8 &&
        (!error || (state == 4 && !in_ready && !out_valid && !out_last)));
    // Strengthening invariants link the independent, wider counters to the
    // implementation. These are proved alongside the port properties.
    assign counts_ok = !started || error || (
        received <= 4096 && stored <= 16 && sent < 16 &&
        (!load || (stored < 16 && !waiting)) &&
        (!drain || (waiting < 16 && waiting == drain_cycles)) &&
        (!prime || (!load && !drain)) && (send || !sent) &&
        beat == received[11:0] && wr_row == stored[3:0] &&
        (!received || out_epoch == tag) &&
        state == (load ? 0 : drain ? 1 : prime ? 2 : 3));
    assign ports_ok = !started || (
        in_ready == can_take && out_valid == can_send &&
        out_last == (can_send && sent == 15) &&
        (!out_valid || (!in_ready && received == 4096 && stored == 16 &&
                        out_row == sent && out_epoch == tag)));
    assign stall_ok = !started || !rst_n || !stalled ||
                      (out_valid && !in_ready && payload == previous);
    assign ok = reset_ok && fault_ok && counts_ok && ports_ok && stall_ok;
endmodule
