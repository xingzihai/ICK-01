// Independent transaction monitor for a single registered 32-way broadcast.
// No stability, fairness or routing assumptions on any source or sink.
module multicast_properties(
    input wire clk, rst_n, s_valid,
    input wire [31:0] s_dest, s_slot, s_epoch, s_tile,
    input wire [11:0] s_seq,
    input wire s_last, s_ok,
    input wire [95:0] s_data,
    input wire [15:0] s_scale,
    input wire [7:0] m_ready,
    output wire reset_ok, fault_ok, delivery_ok, order_ok,
    output wire payload_ok, stall_ok, progress_ok, ok
);
    wire s_ready, busy, fault;
    wire [1:0] m_group;
    wire [7:0] m_valid, m_slot;
    wire [31:0] m_epoch, m_tile;
    wire [11:0] m_seq;
    wire m_last, m_ok;
    wire [95:0] m_data;
    wire [15:0] m_scale;
    // Two extra observation ports exposed in memory by Yosys. No feedback.
    wire [31:0] pending, slots;
    ick_weight_multicast dut(.*);

    reg started = 0, fresh = 0;
    reg failed;
    reg [31:0] destination, delivered, placement;
    reg [189:0] saved;
    wire [189:0] incoming = {s_epoch,s_tile,s_seq,s_last,s_ok,s_data,s_scale};
    wire [189:0] outgoing = {m_epoch,m_tile,m_seq,m_last,m_ok,m_data,m_scale};
    wire [31:0] due = destination & ~delivered;
    // Flatten the observed output back to physical recipients. Model the
    // lowest nonempty group using only the transaction history.
    wire [31:0] offered, eligible;
    genvar g;
    generate for (g=0; g<4; g=g+1) begin: groups
        assign offered[8*g+:8] = (m_group == g) ? m_valid : 8'b0;
        if (g == 0) assign eligible[7:0] = due[7:0];
        else assign eligible[8*g+:8] = (|due[8*g-1:0]) ? 8'b0 : due[8*g+:8];
    end endgenerate
    wire [31:0] accepted = offered & {4{m_ready}};
    wire [31:0] blocked = offered & ~{4{m_ready}};
    wire complete = (due & ~(eligible & {4{m_ready}})) == 0;
    wire take = s_valid && s_ready;

    reg [31:0] old_blocked;
    reg [1:0] old_group;
    reg [7:0] old_slot;
    reg [189:0] old_output;
    reg [2:0] ready_rounds;
    always @(posedge clk) begin
        fresh <= !rst_n;
        if (!rst_n) begin
            started <= 1;
            failed <= 0;
            destination <= 0;
            delivered <= 0;
            ready_rounds <= 0;
        end else if (take) begin
            if (!s_dest) failed <= 1;
            destination <= s_dest;
            delivered <= 0;
            placement <= s_slot;
            saved <= incoming;
            ready_rounds <= 0;
        end else begin
            delivered <= delivered | accepted;
            if (busy && (&m_ready)) ready_rounds <= ready_rounds + 1'b1;
        end
        old_blocked <= blocked;
        old_group <= m_group;
        old_slot <= m_slot;
        old_output <= outgoing;
    end

    // A sampled reset aborts the current beat, including a partially sent beat.
    assign reset_ok = (rst_n || (!s_ready && !busy && !m_valid)) &&
                      (!fresh || (started && !pending && !busy && !fault));
    assign fault_ok = !started || (fault == failed &&
                      (!failed || (!destination && !s_ready && !busy && !m_valid)));
    // Every retirement has one intended recipient and can occur only once.
    // Unserved copies remain in the physical pending bitmap until reset.
    assign delivery_ok = !started || (
        !(|(delivered & ~destination)) && !(|(accepted & ~due)) &&
        pending == due && busy == (rst_n && |due) &&
        offered == (rst_n ? eligible : 32'b0));
    // Back-to-back replacement is legal only on full retirement of the
    // preceding transaction. That edge still carries the old payload.
    assign order_ok = !started || (
        s_ready == (rst_n && !failed && complete) &&
        (!take || (delivered | accepted) == destination));
    assign payload_ok = !started || !due || (
        slots == placement && outgoing == saved &&
        ! (|((placement ^ {4{m_slot}}) & offered)));
    // Successful lanes may disappear while blocked lanes of that same
    // group keep their valid bit, group, slot and all 190 payload bits.
    assign stall_ok = !started || !rst_n || !old_blocked ||
        ((offered & old_blocked) == old_blocked && m_group == old_group &&
         m_slot == old_slot && outgoing == old_output);
    // Each all-ready busy cycle retires at least one group. No fairness
    // is needed for safety, but four such cycles suffice to retire a beat.
    assign progress_ok = !started || (ready_rounds <= 4 &&
        (!busy || ready_rounds <= m_group) &&
        (!(busy && ready_rounds == 3 && (&m_ready)) || s_ready));
    assign ok = reset_ok && fault_ok && delivery_ok && order_ok &&
                payload_ok && stall_ok && progress_ok;
endmodule
