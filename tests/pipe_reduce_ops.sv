// Compare both implementations to exact-integer reference vectors.
`timescale 1ns/1ps
module pipe_reduce_ops;
    reg clk=0;
    reg [31:0] a,b,ga,gm,gd;
    reg signed [20:0] dot;
    reg [15:0] scale;
    wire [31:0] add,mul,ds,old_add,old_mul,old_ds;
    reg [31:0] sum;
    ick_pipe_fadd add_dut(.clk(clk),.en(4'hf),.a(a),.b(b),.y(add));
    always @(posedge clk) sum <= add;
    ick_pipe_fmul mul_dut(.clk(clk),.en(5'h1f),.a(a),.b(b),.y(mul));
    ick_pipe_dot_scale scale_dut(.clk(clk),.en(5'h1f),.dot(dot),.scale(scale),.y(ds));
    ick_fadd legacy_add(.a(a),.b(b),.y(old_add));
    ick_fmul legacy_mul(.a(a),.b(b),.y(old_mul));
    ick_dot_scale legacy_scale(.dot(dot),.scale(scale),.y(old_ds));
    reg [95:0] expect_q[0:4];
    integer i,f,n,count=0;
    task automatic step;
        begin
            for(i=4;i>0;i=i-1) expect_q[i]=expect_q[i-1];
            expect_q[0]={ga,gm,gd};
            #2;
            if ({old_add,old_mul,old_ds} !== expect_q[0])
                $fatal(1,"legacy mismatch vector %0d a=%h b=%h dot=%h scale=%h got %h instead of %h",
                    count,a,b,dot,scale,{old_add,old_mul,old_ds},expect_q[0]);
            clk=1; #2;
            if(count>=4 && {sum,mul,ds} !== expect_q[4])
                $fatal(1,"pipeline mismatch vector %0d got %h instead of %h",
                    count-4,{sum,mul,ds},expect_q[4]);
            clk=0; #1;
            count=count+1;
        end
    endtask
    initial begin
        f=$fopen("operators.hex","r");
        if (!f) $fatal(1,"operators.hex missing");
        n=$fscanf(f,"%h %h %h %h %h %h %h",a,b,dot,scale,ga,gm,gd);
        while (n==7) begin
            step();
            n=$fscanf(f,"%h %h %h %h %h %h %h",a,b,dot,scale,ga,gm,gd);
        end
        if (!$feof(f) || count<10) $fatal(1,"bad input");
        repeat (4) step();
        $display("OPS_OK vectors=%0d",count-4);
        $finish;
    end
endmodule
