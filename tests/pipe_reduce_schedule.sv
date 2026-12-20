// Prove scheduling independently of FP datapath values. The runner exposes
// internal tags and replaces the arithmetic output by a free 32-bit word.
module pipe_reduce_schedule(
    input wire clk, rst_n, in_valid,
    input wire [4:0] group_index,
    input wire [31:0] commit_data,
    output wire ok
);
    wire in_ready, row_valid, fp_error, issuing, first_group, last_group;
    wire [1:0] lane;
    wire [14:0] v;
    wire [27:0] ids;
    wire [9:0] first;
    wire [13:0] last;
    ick_pipe_reduce dut(.clk(clk), .rst_n(rst_n), .in_valid(in_valid),
        .group_index(group_index), .in_ready(in_ready), .act_scales(128'b0),
        .partials(128'b0), .weight_scale(16'b0), .row_valid(row_valid),
        .fp_error(fp_error), .next_sum(commit_data), .issuing(issuing),
        .first_group(first_group), .last_group(last_group), .lane(lane),
        .v(v), .ids(ids), .first(first), .last(last));

    reg started=0;
    reg [18:0] history, starts, ends;
    reg bad;
    wire accept = in_valid && in_ready;
    always @(posedge clk) begin
        if (!rst_n) begin
            started <= 1;
            history <= 0;
            starts <= 0;
            ends <= 0;
            bad <= 0;
        end else begin
            history <= {history[17:0],accept};
            starts <= {starts[17:0],accept && group_index==0};
            ends <= {ends[17:0],accept && group_index==31};
            bad <= (|history[17:14]) && (&commit_data[30:23]);
        end
    end

    wire [22:0] padded = {4'b0,history};
    wire [18:0] spaced;
    wire [14:0] phase;
    wire [13:0] tags;
    wire [9:0] seeds;
    wire [3:0] hazard_free;
    genvar i;
    generate
        for (i=0; i<19; i=i+1) begin: spacing
            assign spaced[i] = !history[i] || !(|padded[i+1+:4]);
        end
        for (i=0; i<15; i=i+1) begin: stage
            assign phase[i] = v[i]==(|history[i+1+:4]);
        end
        for (i=0; i<14; i=i+1) begin: lane_tag
            assign tags[i] = !v[i] || (ids[2*i+:2]=={history[i+3]|history[i+4],
                history[i+2]|history[i+4]} && last[i]==(|ends[i+1+:4]));
        end
        for (i=0; i<10; i=i+1) begin: seed_tag
            assign seeds[i] = !v[i] || first[i]==(|starts[i+1+:4]);
        end
        for (i=0; i<4; i=i+1) begin: check_feedback
            assign hazard_free[i] = !v[9] || !v[i+10] || ids[19:18]!=ids[20+i*2+:2];
        end
    endgenerate
    assign ok = !started ||
        (in_ready==(rst_n && !(|history[3:0])) && issuing==(|history[3:0]) &&
         (!issuing || (lane=={history[2]|history[3],history[1]|history[3]} &&
                       first_group==(|starts[3:0]) && last_group==(|ends[3:0]))) &&
         ((starts|ends)&~history)==0 && (&spaced) && (&phase) && (&tags) && (&seeds) &&
         (&hazard_free) && fp_error==bad && row_valid==(ends[18] && !bad));
endmodule
