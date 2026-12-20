// Observer for the v0.6 flow controller. RTL state is read via "expose".
// No producer ordering, producer stability or receiver fairness assumptions.
module shared_properties(
    input wire clk, rst_n, run, allow_read,
    input wire [7:0] members, can_take, produced, last_row, sink_ready,
    output wire contract, reset_ok, counts_ok, issue_ok, order_ok, aligned_ok,
    output wire hold_ok, delivery_ok, barrier_ok, progress_ok, ok
);
    wire a_read, w_read, advance, step, wave_done;
    wire [11:0] a_addr, w_addr, seq_out;
    wire [7:0] valid, take;
    // Only the script exposes these observations, never the hardware.
    wire [12:0] fetch;
    wire [7:0] drained;
    wire loaded;
`ifdef RELAY
    wire pending;
`else
    wire pending = 0;
`endif
    ick_shared_flow dut(.*);

    reg started = 0, old_run = 0, restart = 0;
    reg [7:0] old_members;
    // The caller gates run with reset and latches a nonempty member mask
    // across all waves of a command, including consecutive wave boundaries.
    assign contract = !run || (rst_n && (|members) && (!old_run || members==old_members));

    // Count independently observable handshakes, without sampling DUT state.
    reg [12:0] na, nw, ns;
    reg [7:0] seen;
    wire [7:0] eligible = members & ~seen;
    wire [7:0] offered = run ? produced & eligible : 8'd0;
    wire [7:0] accepting = offered & sink_ready;
    wire [7:0] endings = accepting & last_row;
    wire complete = run && (|endings) && (endings==eligible);
    wire flush = !rst_n || !run || complete;
    always @(posedge clk) begin
        if (!rst_n) started <= 1;
        old_run <= run;
        old_members <= members;
        restart <= flush;
        if (flush) begin
            na <= 0;
            nw <= 0;
            ns <= 0;
            seen <= 0;
        end else begin
            if (a_read) na <= na + 1'b1;
            if (w_read) nw <= nw + 1'b1;
            if (step) ns <= ns + 1'b1;
            seen <= seen | endings;
        end
    end

    // Tag every synchronously read value by its sequence number. W and A
    // retain the latest response on disabled clocks. Relay samples the old A.
    reg [11:0] a_response, w_response, relay_response;
    always @(posedge clk) begin
        if (a_read) a_response <= a_addr;
        if (w_read) w_response <= w_addr;
        if (advance) relay_response <= a_response;
    end
    wire all_ready = (members & ~can_take)==0;
    wire have_word = (nw != ns);
    wire space = !have_word || all_ready;
    wire next_a = run && space && allow_read && (na < 13'd4096);
`ifdef RELAY
    wire next_w = run && space && (na!=nw);
    wire [11:0] local_a = relay_response;
`else
    wire next_w = next_a;
    wire [11:0] local_a = a_response;
`endif

    // Physical read addresses, in-flight flags, sequence and tagged responses
    // must not change on an unresolved consumer stall. A wave boundary flushes.
    reg had_stall;
    reg [7:0] blocked;
    wire [74:0] image = {pending, loaded, fetch, w_addr, seq_out, a_response,
                         w_response, local_a};
    reg [74:0] saved;
    always @(posedge clk) begin
        had_stall <= !flush && have_word && !all_ready;
        blocked <= flush ? 8'd0 : offered & ~sink_ready;
        saved <= image;
    end

    assign reset_ok = (!started || !restart ||
        (!drained && !fetch && !pending && !loaded && !na && !nw && !ns && !seen)) &&
        (run || (!advance && !step && !a_read && !w_read && !valid && !take && !wave_done));
    assign counts_ok = !started || (
        na <= 13'd4096 && nw <= na && ns <= nw && fetch==na &&
        na == nw + {12'd0,pending} && nw == ns + {12'd0,loaded});
    assign issue_ok = !started || (
        step == (run && have_word && all_ready) &&
        advance == (run && space) && a_read == next_a && w_read == next_w);
    assign order_ok = !started || (
        a_addr == na[11:0] &&
        (!(pending || w_read) || w_addr==nw[11:0]) &&
        (!loaded || seq_out==ns[11:0]) &&
        (!step || ns<4096) && (!w_read || nw<4096) && (!a_read || na<4096));
    assign aligned_ok = !started || (
        (!pending || a_response==nw[11:0]) &&
        (!loaded || (w_response==seq_out && local_a==seq_out)));
    assign hold_ok = !started || (
        (!had_stall || image==saved) &&
        (!(run && have_word && !all_ready) || (!advance && !a_read && !w_read && !step)) &&
        (!(run && |blocked) || ((blocked & ~eligible)==0 &&
            (blocked & valid)==(blocked & produced))));
    // Each output accepts independently. No lane can consume its last row
    // twice, even when the producer continues to assert both produced and last.
    assign delivery_ok = !started || (
        drained==seen && valid==offered && take==accepting && !(|(take & seen)) &&
        (old_run ? ((seen & ~old_members)==0 && seen!=old_members) : !seen));
    assign barrier_ok = !started || (wave_done == complete &&
        (!wave_done || (|take && ((seen | (take & last_row))==members))));
    // This is a one-cycle progress property. It does not assume fairness.
    assign progress_ok = !started ||
        (!(run && all_ready && allow_read && ns < 4096) || a_read || w_read || step);
    assign ok = reset_ok && counts_ok && issue_ok && order_ok && aligned_ok &&
                hold_ok && delivery_ok && barrier_ok && progress_ok;
endmodule
