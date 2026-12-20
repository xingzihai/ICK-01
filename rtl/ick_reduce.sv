// Four requests share one scalar pipeline. A group arrives every eight
// cycles; issue lanes 0..3 and preserve each lane's group accumulation order.
// The row consumer is a private always-available buffer in ick_projection.
`timescale 1ns/1ps
module ick_reduce (
    input wire clk, rst_n,
    input wire in_valid,
    output wire in_ready,
    input wire [127:0] partials,
    input wire [15:0] weight_scale,
    input wire [127:0] act_scales,
    input wire [4:0] group_index,
    output wire row_valid,
    output wire [127:0] row_data,
    output wire fp_error
);
    reg issuing;
    reg [1:0] lane;
    reg [15:0] sw;
    reg [127:0] sums, sa;
    reg first_group, last_group;
    assign in_ready = rst_n && !issuing;

    // Packet register doubles as a shift register. The exact range of an
    // integer sum is within [-524288,+524288], so 21 signed bits suffice.
    wire [31:0] scaled;
    ick_dot_scale scale_dot(.dot(sums[20:0]),.scale(sw),.y(scaled));
    reg v1, v2, v3;
    reg [1:0] lane1, lane2;
    reg first1, last1, first2, last2, row_done;
    reg [31:0] scaled1, sa1, product2;
    wire [31:0] product;
    ick_fmul mul(.a(scaled1),.b(sa1),.y(product));

    reg [31:0] acc [0:3];
    wire [31:0] added;
    ick_fadd add(.a(acc[lane2]),.b(product2),.y(added));
    // Exactly match sequential cumsum, including a negative zero in group 0.
    wire [31:0] next_sum = first2 ? product2 : added;
    reg nonfinite;
    assign fp_error = v3 && nonfinite;
    assign row_valid = v3 && row_done && !nonfinite;
    assign row_data = {acc[3],acc[2],acc[1],acc[0]};

    always @(posedge clk) begin
        if (!rst_n) begin
            issuing <= 0;
            lane <= 0;
            v1 <= 0;
            v2 <= 0;
            v3 <= 0;
        end else begin
            if (in_valid && in_ready) begin
                sums <= partials;
                sw <= weight_scale;
                sa <= act_scales;
                first_group <= group_index==0;
                last_group <= group_index==31;
                issuing <= 1;
                lane <= 0;
            end else if (issuing) begin
                if (lane==3) issuing <= 0;
                else begin
                    lane <= lane + 2'd1;
                    sums <= sums >> 32;
                    sa <= sa >> 32;
                end
            end
            v1 <= issuing;
            if (issuing) begin
                lane1 <= lane;
                first1 <= first_group;
                last1 <= last_group;
                scaled1 <= scaled;
                sa1 <= sa[31:0];
            end
            v2 <= v1;
            if (v1) begin
                product2 <= product;
                lane2 <= lane1;
                first2 <= first1;
                last2 <= last1;
            end
            v3 <= v2;
            if (v2) begin
                acc[lane2] <= next_sum;
                row_done <= last2 && lane2==3;
                nonfinite <= &next_sum[30:23];
            end
        end
    end
endmodule
