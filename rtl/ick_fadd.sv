// Binary32 addition, round to nearest with ties to even. No exception flags.
// Subnormals are preserved. All NaNs and invalid operations return 0x7fc00000.
`timescale 1ns/1ps
module ick_fadd (
  input  wire [31:0] a, b,
  output wire [31:0] y
);
  // Subnormals have the same exponent as the smallest normal, no hidden one.
  wire [7:0] ea = (a[30:23] == 0) ? 8'd1 : a[30:23];
  wire [7:0] eb = (b[30:23] == 0) ? 8'd1 : b[30:23];
  wire [23:0] ma = {|a[30:23], a[22:0]};
  wire [23:0] mb = {|b[30:23], b[22:0]};
  wire sub = a[31] ^ b[31];

  // Exponent-only ordering suffices for the far path, avoiding a dependency
  // on the fraction comparator at the input of the alignment shifter.
  wire [8:0] ab = {1'b0, ea} - {1'b0, eb};
  wire [7:0] ba = eb - ea;
  wire [7:0] gap = ab[8] ? ba : ab[7:0];
  wire [7:0] exponent = ab[8] ? eb : ea;
  wire close_path = sub && !(|gap[7:1]);

  // Close subtraction can lose all significant bits. One extra bit makes
  // the alignment exact. A sentinel bounds the left shift to exponent-1,
  // allowing a gradual transition to subnormals without a second shifter.
  // Compute both directions in parallel. With equal exponents the borrow
  // selects the positive difference, saving a full magnitude comparison.
  wire equal_exp = ea == eb;
  wire [25:0] diff_ab = {1'b0,ma,1'b0} - (equal_exp ? {1'b0,mb,1'b0} : {2'd0,mb});
  wire [24:0] diff_ba = {mb,1'b0} - (equal_exp ? {ma,1'b0} : {1'b0,ma});
  wire swap = ab[8] || (equal_exp && diff_ab[25]);
  wire [24:0] diff = swap ? diff_ba : diff_ab[24:0];
  wire cancel = sub && equal_exp && !(|diff_ab[24:0]);
  wire sign_y = !cancel && (swap ? b[31] : a[31]);
  wire [24:0] floor_bit = 25'h1000000 >> (exponent - 8'd1);
  wire [24:0] probe = diff | floor_bit;
  wire skip16 = !(|probe[24:9]);
  wire [15:1] lz16 = skip16 ? {probe[8:0],6'd0} : probe[24:10];
  wire skip8 = !(|lz16[15:8]);
  wire [7:1] lz8 = skip8 ? lz16[7:1] : lz16[15:9];
  wire skip4 = !(|lz8[7:4]);
  wire [3:1] lz4 = skip4 ? lz8[3:1] : lz8[7:5];
  wire skip2 = !(|lz4[3:2]);
  wire skip1 = skip2 ? !lz4[1] : !lz4[3];
  wire [4:0] left = {skip16,skip8,skip4,skip2,skip1};
  wire [24:0] normalized = diff << left;
  wire [7:0] close_exp = normalized[24] ? exponent - {3'd0,left} : 8'd0;
  wire [30:0] close_mag = {close_exp, normalized[23:1]};
  wire close_up = normalized[0] && normalized[1];

  // Far path. For a gap >= 2, subtraction needs at most one left shift.
  // Keep two low bits and OR every discarded bit into the sticky position.
  wire [23:0] large_m = ab[8] ? mb : ma;
  wire [23:0] small_m = ab[8] ? ma : mb;
  wire [25:0] stage0 = {small_m,2'b00};
  wire [25:0] stage1 = gap[0] ? stage0 >>  1 : stage0;
  wire [25:0] stage2 = gap[1] ? stage1 >>  2 : stage1;
  wire [25:0] stage3 = gap[2] ? stage2 >>  4 : stage2;
  wire [25:0] stage4 = gap[3] ? stage3 >>  8 : stage3;
  wire [25:0] stage5 = gap[4] ? stage4 >> 16 : stage4;
  wire distant = |gap[7:5];
  wire [25:0] aligned = distant ? 26'd0 : stage5;
  wire sticky = (gap[1] && (|stage1[1:0])) || (gap[2] && (|stage2[3:0]))
             || (gap[3] && (|stage3[7:0])) || (gap[4] && (|stage4[15:0]))
             || (distant && (|small_m));
  // Subtracting a jammed bit also accounts for the borrow from lost bits.
  wire [27:0] sum = {1'b0,large_m,3'b000}
                  + ({1'b0,aligned,sticky} ^ {28{sub}}) + {27'd0,sub};
  wire [25:0] far_norm = sum[27] ? {sum[26:2],|sum[1:0]} :
                          sum[26] || !sub ? sum[25:0] : {sum[24:0],1'b0};
  wire [7:0] far_exp = sum[27] ? exponent + 8'd1 :
                       sum[26] ? exponent : sub ? exponent - 8'd1 : 8'd0;
  wire [30:0] far_mag = {far_exp,far_norm[25:3]};
  wire far_up = far_norm[2] && (|far_norm[1:0] || far_norm[3]);
  wire overflow = !sub && sum[27] && (exponent == 8'd254);

  // Increment the packed magnitude so a rounding carry bumps the exponent,
  // including the largest finite value rounding up to infinity.
  wire [30:0] magnitude = close_path ? close_mag : far_mag;
  wire up = close_path ? close_up : far_up;
  wire [30:0] rounded = magnitude + {30'd0,up};
  wire special_a = &a[30:23];
  wire special_b = &b[30:23];
  wire invalid = (special_a && (|a[22:0])) || (special_b && (|b[22:0]))
               || (special_a && special_b && sub);
  assign y = invalid ? 32'h7fc00000 :
             special_a || special_b || overflow ? {sign_y,31'h7f800000} :
             {sign_y,rounded};
endmodule
