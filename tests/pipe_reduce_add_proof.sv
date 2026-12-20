// RTL equivalence of all four internal adder stages under full-rate issue.
// The final combinational result is sampled by the parent accumulator.
module pipe_reduce_add_proof(
    input wire clk,
    input wire [31:0] a,b,
    output wire ok
);
    wire [31:0] reference,result;
    ick_fadd old(.a(a),.b(b),.y(reference));
    ick_pipe_fadd dut(.clk(clk),.en(4'hf),.a(a),.b(b),.y(result));
    reg [31:0] d0,d1,d2,d3;
    always @(posedge clk) begin
        d0 <= reference;
        d1 <= d0;
        d2 <= d1;
        d3 <= d2;
    end
    assign ok = (result==d3);
endmodule
