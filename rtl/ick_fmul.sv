// Combinational binary32 multiply, round to nearest with ties to even.
// Gradual underflow. Canonical quiet NaN. No floating-point status flags.
`timescale 1ns/1ps
module ick_fmul (
  input wire [31:0] a, b,
  output wire [31:0] y
);
  wire sign = a[31] ^ b[31];
  wire [7:0] ea = a[30:23], eb = b[30:23];
  wire [23:0] ma = {|ea, a[22:0]}, mb = {|eb, b[22:0]};
  wire [47:0] product = ma * mb;

  // Effective exponents are biased and clamped to 1 for subnormals.
  // Both operands subnormal always rounds to zero. Otherwise the leading
  // bit of product is at 23+top or 24+top, even for one subnormal input.
  wire [23:1] m = ma[23] ? mb[23:1] : ma[23:1];
  wire top4 = |m[23:16];
  wire top3 = !top4 && |m[15:8];
  wire [7:1] h8 = top4 ? m[23:17] : top3 ? m[15:9] : m[7:1];
  wire top2 = |h8[7:4];
  wire [3:1] h4 = top2 ? h8[7:5] : h8[3:1];
  wire top1 = |h4[3:2];
  wire top0 = top1 ? h4[3] : h4[1];
  wire [4:0] top = {top4, top3, top2, top1, top0};
  wire [8:0] esum = (ma[23] ? {1'b0, ea} : 9'd1) + (mb[23] ? {1'b0, eb} : 9'd1);

  // After shifting right by top, the candidate biased exponent is
  // esum - 127 - 23 + top. For a subnormal result, shift farther so the
  // bottom retained bit represents 2^-149. No intermediate rounding.
  wire [9:0] delta = {1'b0, esum} + {5'b0, top} - 10'd151; // exponent minus 1
  wire [5:0] dist_sub = 6'(9'd151 - esum);
  wire [5:0] dist_r = delta[9] ? dist_sub : {1'b0, top};
  wire [8:0] exponent = delta[9] ? 9'd1 : delta[8:0] + 9'd1;
  wire tiny = esum < 9'd103;  // distance > 48, including two subnormals

  // Keep one extra high bit and one guard bit. The low dist_r bits of
  // {product, 1'b0} form the sticky bit, including when dist_r is 48.
  wire [25:0] window = 26'({product, 1'b0} >> dist_r);
  wire [47:0] mask = ~(48'hffffffffffff << dist_r);
  wire sticky = |({product[46:0], 1'b0} & mask);
  wire increment = window[25] ? window[1] && (window[2] || window[0] || sticky)
                              : window[0] && (window[1] || sticky);
  // With the extra high bit set, bit 1 is the guard. An increment always
  // carries through that set guard into the last retained bit. Rounding
  // a 24-bit candidate up to 2^24 uses the same final normalization.
  // Compute carry into the two exponent-select bits in parallel with
  // the low incrementer. A 24x24 product cannot round up past bit 24.
  wire [22:0] lo = window[23:1] + {22'b0, increment};
  wire carry = increment && (&window[23:1]);
  wire [24:0] rounded = {window[25] | (window[24] & carry), window[24] ^ carry, lo};
  wire [7:0] final_exp = rounded[24] ? exponent[7:0] + 8'd1 : exponent[7:0];
  wire [22:0] fraction = rounded[24] ? rounded[23:1] : rounded[22:0];
  wire [7:0] encoded = (|rounded[24:23] && !tiny) ? final_exp : 8'd0;
  wire overflow = exponent[8] || ((&exponent[7:1]) && (exponent[0] || rounded[24]));

  wire zero_a = ~|ma, zero_b = ~|mb;
  wire special_a = &ea, special_b = &eb;
  wire nan_result = (special_a && ((|a[22:0]) || zero_b)) ||
                    (special_b && ((|b[22:0]) || zero_a));
  assign y = nan_result ? 32'h7fc00000 :
             (special_a || special_b || overflow) ? {sign, 31'h7f800000} :
             {sign, encoded, tiny ? 23'd0 : fraction};
endmodule
