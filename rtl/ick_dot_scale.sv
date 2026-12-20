// First rounding of W6A8 projection: RNE(INT21 dot * positive finite FP16).
// The input scale may be subnormal. All nonzero products fit normal FP32.
`timescale 1ns/1ps
module ick_dot_scale (
    input  wire signed [20:0] dot,
    input  wire [15:0] scale,
    output wire [31:0] y
);
    wire [20:0] mag = dot[20] ? (~dot + 21'd1) : dot;
    wire [4:0] exp16 = scale[14:10];
    wire [10:0] significand = {|exp16,scale[9:0]};
    wire [31:0] raw = mag * significand;
    // Normalize with five mux levels. The product before normalization is
    // raw * 2^(max(exp16,1)-25). For a leading 1 at bit 31, bias = 133+exp.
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
    wire [7:0] exp32 = 8'd133 + (|exp16 ? {3'b0,exp16} : 8'd1)
                       - {3'b0,l16,l8,l4,l2,l1};
    wire round_up = norm[7] && (norm[8] || (|norm[6:0]));
    // Include the exponent in the increment to propagate a rounding carry.
    wire [30:0] rounded = {exp32,norm[30:8]} + {30'b0,round_up};
    assign y = norm[31] ? {dot[20] ^ scale[15],rounded} : 32'b0;
endmodule
