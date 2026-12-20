// Inputs are arbitrary signed 14-bit results at the unchanged Booth outputs.
// stage_base and stage_lean are extracted from the two exact source files.
module pipe_lean_proof(
    input wire clk,rst_n,accept,
    input wire [223:0] values,
    output wire ok
);
    wire [223:0] p0,p1;
    wire [63:0] q0,q1;
    wire [2:0] v0,v1;
    stage_base gold(clk,rst_n,accept,values,p0,q0,v0);
    stage_lean test(clk,rst_n,accept,values,p1,q1,v1);
    // A difference in invalid storage can never be sampled by the next stage.
    assign ok=(v0[1:0]==v1[1:0]) && (!v0[0] || p0==p1) && (!v0[1] || q0==q1);
endmodule
