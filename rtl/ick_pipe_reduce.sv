// Four-lane scalar reduction, binary32 RNE at each of the three operations.
// All enables refer to the input of a stage. Data registers need no reset
// because a synchronous reset invalidates every transaction and group 0
// explicitly seeds each accumulator.
`timescale 1ns/1ps
module ick_pipe_reduce (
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
    reg issuing, first_group, last_group;
    reg [1:0] lane;
    reg [15:0] sw;
    reg [127:0] sums, sa;
    assign in_ready = rst_n && !issuing;

    // Handshake at N, issue at N+1..4, commit lanes at N+15..18.
    // Consecutive handshakes are at least 5 clocks apart. For the same
    // lane a commit on edge t precedes the next add operand read at t+1.
    reg [14:0] v;
    reg [27:0] ids;
    reg [9:0] first;
    reg [13:0] last;
    reg [31:0] sa1, sa2, sa3, sa4, sa5;
    wire [31:0] scaled, product, next_sum;
    reg [31:0] acc [0:3];
    reg row_done, nonfinite;
    wire [1:0] read_lane = ids[19:18];
    wire [1:0] write_lane = ids[27:26];
    // A zero with the product's sign preserves even -0 exactly in group 0.
    wire [31:0] lhs = first[9] ? {product[31],31'b0} : acc[read_lane];
    ick_pipe_dot_scale scale_dot(.clk(clk),.en({v[3:0],issuing}),
        .dot(sums[20:0]),.scale(sw),.y(scaled));
    ick_pipe_fmul mul(.clk(clk),.en(v[8:4]),.a(scaled),.b(sa5),.y(product));
    ick_pipe_fadd add(.clk(clk),.en(v[12:9]),.a(lhs),.b(product),.y(next_sum));

    assign row_data = {acc[3],acc[2],acc[1],acc[0]};
    assign row_valid = v[14] && row_done && !nonfinite;
    assign fp_error = v[14] && nonfinite;
    always @(posedge clk) begin
        if (!rst_n) begin
            issuing <= 0;
            lane <= 0;
            v <= 0;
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
            v <= {v[13:0],issuing};
            ids <= {ids[25:0],lane};
            first <= {first[8:0],first_group};
            last <= {last[12:0],last_group};
            if (issuing) sa1 <= sa[31:0];
            if (v[0]) sa2 <= sa1;
            if (v[1]) sa3 <= sa2;
            if (v[2]) sa4 <= sa3;
            if (v[3]) sa5 <= sa4;
            if (v[13]) begin
                acc[write_lane] <= next_sum;
                row_done <= last[13] && write_lane==3;
                nonfinite <= &next_sum[30:23];
            end
        end
    end
endmodule

module ick_pipe_dot_scale (
    input wire clk,
    input wire [4:0] en,
    input wire signed [20:0] dot,
    input wire [15:0] scale,
    output reg [31:0] y
);
    reg [20:0] mag1;
    reg [10:0] sig1;
    reg sign1, sign2, sign3, sign4;
    reg [7:0] exp1, exp2, exp3, exp4;
    reg [31:0] norm4;
    reg [4:0] lz4;
    reg [31:0] raw;
    reg [16:0] ll;
    reg [15:0] lh, hl;
    reg [14:0] hh;
    always @(posedge clk) begin
        if (en[0]) begin
            mag1 <= dot[20] ? (~dot + 21'd1) : dot;
            sig1 <= {|scale[14:10],scale[9:0]};
            sign1 <= dot[20] ^ scale[15];
            exp1 <= 8'd133 + (|scale[14:10] ? {3'b0,scale[14:10]} : 8'd1);
        end
        if (en[1]) begin
            ll <= mag1[10:0] * sig1[5:0];
            lh <= mag1[10:0] * sig1[10:6];
            hl <= mag1[20:11] * sig1[5:0];
            hh <= mag1[20:11] * sig1[10:6];
            sign2 <= sign1;
            exp2 <= exp1;
        end
        if (en[2]) begin
            raw <= {hh,ll} + {10'b0,lh,6'd0} + {5'd0,hl,11'd0};
            exp3 <= exp2;
            sign3 <= sign2;
        end
    end
    wire l16 = !(|raw[31:16]);
    wire [31:0] n16 = l16 ? raw << 16 : raw;
    wire l8 = !(|n16[31:24]);
    wire [31:0] n8 = l8 ? n16 << 8 : n16;
    wire l4 = !(|n8[31:28]);
    wire [31:0] n4 = l4 ? n8 << 4 : n8;
    wire l2 = !(|n4[31:30]);
    wire [31:0] n2 = l2 ? n4 << 2 : n4;
    wire l1 = !n2[31];
    wire [31:0] norm = l1 ? n2 << 1 : n2;
    always @(posedge clk) begin
        if (en[3]) begin
            norm4 <= norm;
            lz4 <= {l16,l8,l4,l2,l1};
            exp4 <= exp3;
            sign4 <= sign3;
        end
    end
    wire [7:0] exp32 = exp4 - {3'b0,lz4};
    wire up = norm4[7] && (norm4[8] || (|norm4[6:0]));
    wire [30:0] rounded = {exp32,norm4[30:8]} + {30'b0,up};
    always @(posedge clk)
        if (en[4]) y <= norm4[31] ? {sign4,rounded} : 32'b0;
endmodule

module ick_pipe_fmul (
    input wire clk,
    input wire [4:0] en,
    input wire [31:0] a, b,
    output reg [31:0] y
);
    wire [7:0] ea = a[30:23], eb = b[30:23];
    wire [23:0] ma = {|ea,a[22:0]}, mb = {|eb,b[22:0]};
    wire [23:1] m = ma[23] ? mb[23:1] : ma[23:1];
    wire t4 = |m[23:16];
    wire t3 = !t4 && |m[15:8];
    wire [7:1] h8 = t4 ? m[23:17] : t3 ? m[15:9] : m[7:1];
    wire t2 = |h8[7:4];
    wire [3:1] h4 = t2 ? h8[7:5] : h8[3:1];
    wire t1 = |h4[3:2];
    wire t0 = t1 ? h4[3] : h4[1];

    // M1 and M2 form four 12x12 products from eight 12x6 tiles. M3 combines
    // cross-products above bit 11, preserving all 48 bits until rounding.
    reg [23:0] ll, lh, hl, hh;
    reg [4:0] top;
    reg [8:0] esum;
    reg [2:0] special1, special2, special3;
    wire [9:0] delta = {1'b0,esum} + {5'd0,top} - 10'd151;
    reg [47:0] p;
    reg [5:0] shift;
    reg [8:0] exp2, exp3;
    reg tiny2, tiny3;
    reg [17:0] p00, p01, p02, p03, p10, p11, p12, p13;
    reg [4:0] top0;
    reg [8:0] esum0;
    reg [2:0] special0;
    always @(posedge clk) begin
        if (en[0]) begin
            p00 <= ma[11:0] * mb[5:0];
            p01 <= ma[11:0] * mb[11:6];
            p02 <= ma[11:0] * mb[17:12];
            p03 <= ma[11:0] * mb[23:18];
            p10 <= ma[23:12] * mb[5:0];
            p11 <= ma[23:12] * mb[11:6];
            p12 <= ma[23:12] * mb[17:12];
            p13 <= ma[23:12] * mb[23:18];
            top0 <= {t4,t3,t2,t1,t0};
            esum0 <= (ma[23] ? {1'b0,ea} : 9'd1) + (mb[23] ? {1'b0,eb} : 9'd1);
            special0 <= {a[31]^b[31], (&ea) || (&eb),
                        ((&ea) && ((|a[22:0]) || (~|mb))) ||
                        ((&eb) && ((|b[22:0]) || (~|ma)))};
        end
        if (en[1]) begin
            ll <= {p01,6'd0} + {6'd0,p00};
            lh <= {p03,6'd0} + {6'd0,p02};
            hl <= {p11,6'd0} + {6'd0,p10};
            hh <= {p13,6'd0} + {6'd0,p12};
            top <= top0;
            esum <= esum0;
            special1 <= special0;
        end
        if (en[2]) begin
            p <= {({hh,ll[23:12]} + {12'b0,lh} + {12'b0,hl}),ll[11:0]};
            shift <= delta[9] ? 6'(9'd151-esum) : {1'b0,top};
            exp2 <= delta[9] ? 9'd1 : delta[8:0] + 9'd1;
            tiny2 <= esum < 9'd103;
            special2 <= special1;
        end
    end

    // M4: gradual underflow uses the final shift distance directly.
    wire [25:0] win = 26'({p,1'b0} >> shift);
    wire sticky = |({p[46:0],1'b0} & ~(48'hffffffffffff << shift));
    reg [25:1] candidate;
    reg increment;
    always @(posedge clk) begin
        if (en[3]) begin
            candidate <= win[25:1];
            increment <= win[25] ? win[1] && (win[2] || win[0] || sticky)
                                 : win[0] && (win[1] || sticky);
            exp3 <= exp2;
            tiny3 <= tiny2;
            special3 <= special2;
        end
    end
    wire [22:0] lo = candidate[23:1] + {22'b0,increment};
    wire carry = increment && (&candidate[23:1]);
    wire [24:0] rounded = {candidate[25] | (candidate[24] & carry),candidate[24]^carry,lo};
    wire [7:0] final_exp = rounded[24] ? exp3[7:0] + 8'd1 : exp3[7:0];
    wire [22:0] frac = rounded[24] ? rounded[23:1] : rounded[22:0];
    wire [7:0] encoded = (|rounded[24:23] && !tiny3) ? final_exp : 8'd0;
    wire overflow = exp3[8] || ((&exp3[7:1]) && (exp3[0] || rounded[24]));
    always @(posedge clk)
        if (en[4]) y <= special3[0] ? 32'h7fc00000 :
                        (special3[1] || overflow) ? {special3[2],31'h7f800000} :
                        {special3[2],encoded,tiny3 ? 23'd0 : frac};
endmodule

// Four internal cuts. The destination accumulator is the fifth register.
module ick_pipe_fadd (
    input wire clk,
    input wire [3:0] en,
    input wire [31:0] a, b,
    output wire [31:0] y
);
    wire [7:0] ea = (a[30:23] == 0) ? 8'd1 : a[30:23];
    wire [7:0] eb = (b[30:23] == 0) ? 8'd1 : b[30:23];
    wire [8:0] ab = {1'b0,ea} - {1'b0,eb};
    wire sub = a[31]^b[31];
    wire invalid = ((&a[30:23]) && (|a[22:0])) || ((&b[30:23]) && (|b[22:0]))
                 || ((&a[30:23]) && (&b[30:23]) && sub);

    // A1: compare exponents. Equal exponents use the subtraction borrow in A2.
    reg [7:0] gap, exp1, exp2, exp3;
    reg [23:0] ma, mb;
    reg equal_exp;
    reg sign_a, sign_b, less, sub1, sub2, sub3, near2, near3;
    reg [1:0] special1, special2, special3, special4;
    reg sign2, sign3, sign4;
    always @(posedge clk) begin
        if (en[0]) begin
            gap <= ab[8] ? eb-ea : ab[7:0];
            exp1 <= ab[8] ? eb : ea;
            ma <= {|a[30:23],a[22:0]};
            mb <= {|b[30:23],b[22:0]};
            sign_a <= a[31];
            sign_b <= b[31];
            less <= ab[8];
            equal_exp <= ea == eb;
            sub1 <= sub;
            special1 <= {invalid,(&a[30:23]) || (&b[30:23])};
        end
    end

    // A2: exact close subtraction and alignment with sticky bit in parallel.

    wire [25:0] diff_ab = {1'b0,ma,1'b0} - (equal_exp ? {1'b0,mb,1'b0} : {2'd0,mb});
    wire [24:0] diff_ba = {mb,1'b0} - (equal_exp ? {ma,1'b0} : {1'b0,ma});
    wire swap = less || (equal_exp && diff_ab[25]);
    wire cancel = sub1 && equal_exp && !(|diff_ab[24:0]);
    wire [23:0] small_m = less ? ma : mb;
    wire [25:0] stage0 = {small_m,2'b00};
    wire [25:0] stage1 = gap[0] ? stage0 >>  1 : stage0;
    wire [25:0] stage2 = gap[1] ? stage1 >>  2 : stage1;
    wire [25:0] stage3 = gap[2] ? stage2 >>  4 : stage2;
    wire [25:0] stage4 = gap[3] ? stage3 >>  8 : stage3;
    wire [25:0] stage5 = gap[4] ? stage4 >> 16 : stage4;
    wire distant = |gap[7:5];
    wire sticky = (gap[1] && (|stage1[1:0])) || (gap[2] && (|stage2[3:0]))
               || (gap[3] && (|stage3[7:0])) || (gap[4] && (|stage4[15:0]))
               || (distant && (|small_m));
    reg [23:0] large_m;
    reg [27:0] aligned;
    reg [24:0] diff, floor_bit;
    always @(posedge clk) begin
        if (en[1]) begin
            large_m <= less ? mb : ma;
            aligned <= {1'b0,distant ? 26'd0 : stage5,sticky} ^ {28{sub1}};
            diff <= swap ? diff_ba : diff_ab[24:0];
            floor_bit <= 25'h1000000 >> (exp1-8'd1);
            near2 <= sub1 && !(|gap[7:1]);
            exp2 <= exp1;
            sub2 <= sub1;
            sign2 <= !cancel && (swap ? sign_b : sign_a);
            special2 <= special1;
        end
    end

    // A3: the sentinel bounds the leading-zero count at the subnormal floor.
    wire [24:0] probe = diff | floor_bit;
    wire skip16 = !(|probe[24:9]);
    wire [15:1] lz16 = skip16 ? {probe[8:0],6'd0} : probe[24:10];
    wire skip8 = !(|lz16[15:8]);
    wire [7:1] lz8 = skip8 ? lz16[7:1] : lz16[15:9];
    wire skip4 = !(|lz8[7:4]);
    wire [3:1] lz4 = skip4 ? lz8[3:1] : lz8[7:5];
    wire skip2 = !(|lz4[3:2]);
    wire skip1 = skip2 ? !lz4[1] : !lz4[3];
    reg [4:0] left;
    reg [24:0] diff3;
    reg [27:0] sum;
    always @(posedge clk) begin
        if (en[2]) begin
            left <= {skip16,skip8,skip4,skip2,skip1};
            diff3 <= diff;
            sum <= {1'b0,large_m,3'b000} + aligned + {27'd0,sub2};
            near3 <= near2;
            sub3 <= sub2;
            exp3 <= exp2;
            special3 <= special2;
            sign3 <= sign2;
        end
    end

    // A4: close cancellation may need a full barrel shift. Far subtraction
    // needs at most one left shift. Keep the guard and tie until A5.
    wire [24:0] norm = diff3 << left;
    wire [7:0] close_exp = norm[24] ? exp3-{3'd0,left} : 8'd0;
    wire [25:0] far_norm = sum[27] ? {sum[26:2],|sum[1:0]} :
                             sum[26] || !sub3 ? sum[25:0] : {sum[24:0],1'b0};
    wire [7:0] far_exp = sum[27] ? exp3+8'd1 :
                         sum[26] ? exp3 : sub3 ? exp3-8'd1 : 8'd0;
    wire overflow = !sub3 && sum[27] && (exp3==8'd254);
    reg [30:0] magnitude;
    reg up;
    always @(posedge clk) begin
        if (en[3]) begin
            magnitude <= near3 ? {close_exp,norm[23:1]} : {far_exp,far_norm[25:3]};
            up <= near3 ? norm[0] && norm[1] : far_norm[2] && (|far_norm[1:0] || far_norm[3]);
            special4 <= {special3[1],special3[0] || overflow};
            sign4 <= sign3;
        end
    end
    wire [30:0] rounded = magnitude + {30'd0,up};
    assign y = special4[1] ? 32'h7fc00000 : special4[0] ? {sign4,31'h7f800000} :
               {sign4,rounded};
endmodule
