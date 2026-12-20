// Transaction scoreboard checks every visible lane after its first write,
// not just the final row. Input validity can stay asserted through stalls.
`timescale 1ns/1ps
module pipe_reduce_tb;
    reg clk=0;
    reg rst_n,in_valid;
    reg [127:0] partials,act_scales;
    reg [15:0] weight_scale;
    reg [4:0] group_index;
    wire in_ready,row_valid,fp_error;
    wire [127:0] row_data;
`ifdef LEGACY
    ick_reduce dut(.*);
`else
    ick_pipe_reduce dut(.*);
`endif
    reg ready_gold,valid_gold,error_gold;
    reg [3:0] known;
    reg [127:0] gold;
    integer i,f,n,cycle=0,rows=0,errors=0,groups=0;
    initial begin
        f=$fopen("cycles.hex","r");
        if (!f) $fatal(1,"missing trace");
        while (!$feof(f)) begin
            n=$fscanf(f,"%h %h %h %h %h %h %h %h %h %h %h",rst_n,in_valid,group_index,
                weight_scale,partials,act_scales,ready_gold,valid_gold,error_gold,known,gold);
            if(n==11) begin
                #3;
                if (in_ready!==ready_gold)
                    $fatal(1,"cycle %0d ready %b expected %b",cycle,in_ready,ready_gold);
                if(in_ready && in_valid) groups=groups+1;
                clk=1; #3;
                if({row_valid,fp_error}!=={valid_gold,error_gold})
                    $fatal(1,"cycle %0d valid/error %b%b expected %b%b",cycle,row_valid,fp_error,valid_gold,error_gold);
                for(i=0;i<4;i=i+1)
                    if(known[i] && row_data[32*i+:32]!==gold[32*i+:32])
                        $fatal(1,"cycle %0d lane %0d got %h expected %h",cycle,i,row_data,gold);
                if(row_valid) rows=rows+1;
                if(fp_error) errors=errors+1;
                clk=0; #1;
                cycle=cycle+1;
            end else if (!$feof(f)) $fatal(1,"malformed trace");
        end
        $display("REDUCE_OK cycles=%0d groups=%0d rows=%0d errors=%0d",cycle,groups,rows,errors);
        $finish;
    end
endmodule
