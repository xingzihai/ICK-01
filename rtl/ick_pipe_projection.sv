// 4x4096 by 4096x16, W6 A8 with groups of 128, FP32 output.
// One complete, validated tile is made visible at a time. A synchronous reset
// aborts all traffic. Faults are sticky until reset. No data port is a clock.
`timescale 1ns/1ps
module ick_projection (
    input  wire clk, rst_n,
    input  wire in_valid,
    output wire in_ready,
    input  wire [11:0] in_seq,
    input  wire [31:0] in_epoch,
    input  wire in_last,
    input  wire [95:0] weights,
    input  wire [511:0] acts,
    input  wire [15:0] weight_scale,
    input  wire [127:0] act_scales,
    output wire out_valid,
    input  wire out_ready,
    output wire [3:0] out_row,
    output wire [31:0] out_epoch,
    output wire out_last,
    output wire [127:0] out_data,
    output reg [3:0] fault
);
    localparam [2:0] LOAD=0, DRAIN=1, PRIME=2, SEND=3, HALT=4;
    localparam [3:0] BAD_SEQ=1, BAD_LAST=2, BAD_EPOCH=3, BAD_W=4,
                     BAD_A=5, NONFINITE=6, BAD_ROW=7, DRAIN_TIMEOUT=8;
    reg [2:0] state;
    reg [11:0] beat;
    reg [31:0] epoch;
    reg [3:0] wr_row, rd_row;
    reg [5:0] drain_cycles;
    wire head = beat[2:0]==0;
    wire tail = &beat;
    wire [3:0] invalid_act;
    genvar i;
    generate for(i=0;i<4;i=i+1) begin: scales
        wire [31:0] t = act_scales[32*i+:32];
        assign invalid_act[i] = t[31] || !(|t[30:0]) || (&t[30:23]);
    end endgenerate
    wire invalid_weight = weight_scale[15] || !(|weight_scale[14:0]) ||
                          (&weight_scale[14:10]);
    wire [3:0] check_input = (in_seq!=beat) ? BAD_SEQ :
                             (in_last!=tail) ? BAD_LAST :
                             ((beat!=0) && (epoch!=in_epoch)) ? BAD_EPOCH :
                             (head && invalid_weight) ? BAD_W :
                             (head && (|invalid_act)) ? BAD_A : 4'd0;

    // The result bank reserves a complete frame. The arithmetic pipe accepts
    // one beat per clock, including across group boundaries. Bubbles advance.
    assign in_ready = rst_n && state==LOAD;
    wire accept = in_valid && in_ready;
    wire group_ready;
    reg [2:0] valid;
    reg [2:0] ends;
    wire group_valid=valid[2] && ends[2];
    wire [127:0] dots;
    reg [15:0] sw, group_scale;
    reg [127:0] incoming_sa,sa;
    reg [4:0] group_index;
    always @(posedge clk) begin
        if (!rst_n) valid <= 0;
        else valid <= {valid[1:0],accept};
        ends <= {ends[1:0],&beat[2:0]};
        if (accept && head) begin
            incoming_sa <= act_scales;
            sw <= weight_scale;
        end
        if (accept && (&beat[2:0])) begin
            group_scale <= sw;
            sa <= incoming_sa;
            group_index <= beat[7:3];
        end
    end
    // Products and four-term sums are registered separately. Only the
    // signed 21-bit accumulator has a feedback path. The exact maximum
    // magnitude of the 128 signed products is 524288.
    for (genvar t=0;t<4;t=t+1) begin: dot
        reg signed [13:0] product [0:15];
        reg signed [15:0] quad [0:3];
        reg signed [20:0] acc,retired;
        for (genvar j=0;j<16;j=j+1) begin: mul
            wire signed [13:0] value;
            booth6_lane m(.w(weights[6*j+:6]),.a(acts[t*128+8*j+:8]),.y(value));
            always @(posedge clk) if (accept) product[j] <= value;
        end
        for (genvar j=0;j<4;j=j+1) begin: sum
            wire signed [14:0] low  = product[4*j]+product[4*j+1];
            wire signed [14:0] high = product[4*j+2]+product[4*j+3];
            always @(posedge clk) if (valid[0]) quad[j] <= low+high;
        end
        wire signed [16:0] x=quad[0]+quad[1];
        wire signed [16:0] y=quad[2]+quad[3];
        wire signed [17:0] total=x+y;
        wire signed [20:0] next_acc=acc+{{3{total[17]}},total};
        always @(posedge clk) begin
            if (!rst_n) acc <= 0;
            else if (valid[1]) begin
                if (ends[1]) begin
                    retired <= next_acc;
                    acc <= 0;
                end else acc <= next_acc;
            end
        end
        assign dots[32*t+:32]={{11{retired[20]}},retired};
    end
    wire row_valid, fp_error;
    wire [127:0] row_data;
    ick_pipe_reduce reduce(.clk(clk), .rst_n(rst_n), .in_valid(group_valid),
                      .in_ready(group_ready), .partials(dots),
                      .weight_scale(group_scale), .act_scales(sa),
                      .group_index(group_index), .row_valid(row_valid),
                      .row_data(row_data), .fp_error(fp_error));

    // One synchronous 16x128 result bank. While it is being drained no new
    // frame can overwrite any entry, even if the consumer stalls indefinitely.
    reg [127:0] results [0:15];
    reg [127:0] read_word;
    assign out_valid = rst_n && state==SEND;
    assign out_last = out_valid && (&rd_row);
    assign out_epoch = epoch;
    assign out_row = rd_row;
    assign out_data = read_word;
    wire next_read = out_valid && out_ready && !out_last;
    wire write_row = (state==LOAD || state==DRAIN) && row_valid;
    always @(posedge clk) begin
        if (rst_n && write_row)
            results[wr_row] <= row_data;
        if (rst_n && (state==PRIME || next_read))
            read_word <= results[state==PRIME ? 4'd0 : rd_row+4'd1];
    end

    // Publication is irreversible. All 16 writes must have retired before
    // PRIME. A stuck or misordered reducer must never expose stale entries.
    wire bad_count = write_row && ((state==DRAIN) != (&wr_row));
    wire [3:0] abort_code =
        ((state==LOAD || state==DRAIN) && fp_error) ? NONFINITE :
        (group_valid && !group_ready) ? DRAIN_TIMEOUT :
        bad_count ? BAD_ROW :
        (state==DRAIN && (&drain_cycles) && !row_valid) ? DRAIN_TIMEOUT :
        accept ? check_input : 4'd0;
    always @(posedge clk) begin
        if (!rst_n) begin
            state <= LOAD;
            fault <= 0;
            beat <= 0;
            epoch <= 0;
            wr_row <= 0;
            rd_row <= 0;
            drain_cycles <= 0;
        end else if (state!=HALT && abort_code!=0) begin
            state <= HALT;
            fault <= abort_code;
        end else begin
            if (write_row) wr_row <= wr_row + 4'd1;
            if (state==DRAIN) drain_cycles <= drain_cycles + 6'd1;
            case (state)
              LOAD: if (accept) begin
                  if (beat==0) epoch <= in_epoch;
                  beat <= beat + 12'd1;
                  if (tail) begin
                      state <= DRAIN;
                      drain_cycles <= 0;
                  end
              end
              DRAIN: if (row_valid && (&wr_row)) state <= PRIME;
              PRIME: begin
                  rd_row <= 0;
                  state <= SEND;
              end
              SEND: if (out_ready) begin
                  if (&rd_row) state <= LOAD;
                  else rd_row <= rd_row + 4'd1;
              end
              default: state <= HALT;
            endcase
        end
    end
endmodule
