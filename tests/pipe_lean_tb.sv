// Compare changing, held and unknown bubble payloads against unchanged control.
`timescale 1ns/1ps
module pipe_lean_tb;
    reg clk=0,rst_n=0,in_valid=0,in_last=0,out_ready=0;
    reg [11:0] in_seq;
    reg [31:0] in_epoch;
    reg [95:0] weights;
    reg [511:0] acts;
    reg [15:0] weight_scale;
    reg [127:0] act_scales;
    wire in_ready,out_valid,out_last;
    wire [3:0] out_row,fault;
    wire [31:0] out_epoch;
    wire [127:0] out_data;
    wire rdy,valid,last;
    wire [3:0] row,err;
    wire [31:0] epoch;
    wire [127:0] data;
    ick_projection gold(.*);
    lean_projection test(.in_ready(rdy),.out_valid(valid),.out_last(last),
        .out_row(row),.out_epoch(epoch),.out_data(data),.fault(err),.*);
    wire [895:0] p0,p1;
    wire [255:0] q0,q1;
    for (genvar t=0;t<4;t=t+1) begin
        for (genvar k=0;k<16;k=k+1) begin
            assign p0[14*(16*t+k)+:14]=gold.dot[t].product[k];
            assign p1[14*(16*t+k)+:14]=test.dot[t].product[k];
        end
        for (genvar k=0;k<4;k=k+1) begin
            assign q0[16*(4*t+k)+:16]=gold.dot[t].quad[k];
            assign q1[16*(4*t+k)+:16]=test.dot[t].quad[k];
        end
    end
    reg [751:0] packets[0:4095];
    reg [127:0] expected[0:15];
    reg [1151:0] prev0,prev1;
    reg [31:0] rng;
    integer mode,cycles,sent,taken,stalls,gaps,flips0,flips1,measured;
    task automatic tick;
        reg [1151:0] delta0,delta1;
        begin
            #4;
            if (rst_n) begin
                if ({rdy,valid,err}!=={in_ready,out_valid,fault} || err!==0)
                    $fatal(1,"control mismatch");
                if (out_valid && ({epoch,last,row,data}!=={out_epoch,out_last,out_row,out_data} ||
                     epoch!==in_epoch || row!==taken[3:0] || last!==(taken==15) || data!==expected[taken]))
                    $fatal(1,"output mismatch mode %0d row %0d",mode,taken);
                if (in_valid && (!rdy || sent>=4096)) $fatal(1,"unexpected backpressure");
                if (valid && out_ready) taken=taken+1;
                if (valid && !out_ready) stalls=stalls+1;
                if (rdy && !in_valid) gaps=gaps+1;
                if (in_valid) sent=sent+1;
            end
            clk=1; #4;
            if (gold.valid!==test.valid || (gold.valid[0] && p0!==p1) || (gold.valid[1] && q0!==q1))
                $fatal(1,"stage mismatch mode %0d",mode);
            if (rst_n && sent>=2 && mode!=3) begin
                if ((^{p0,p1,q0,q1})===1'bx) $fatal(1,"unknown activity");
                if (measured>0) begin
                    delta0={p0,q0}^prev0;
                    delta1={p1,q1}^prev1;
                    flips0=flips0+$countones(delta0);
                    flips1=flips1+$countones(delta1);
                end
                measured=measured+1;
                prev0={p0,q0}; prev1={p1,q1};
            end
            cycles=cycles+1; clk=0;
        end
    endtask
    initial begin
        $readmemh("packets.hex",packets); $readmemh("expected.hex",expected);
        for (mode=0;mode<4;mode=mode+1) begin
            cycles=0; sent=0; taken=0; stalls=0; gaps=0; flips0=0; flips1=0; measured=0;
            rng=32'h859ac39f;
            rst_n=0; in_valid=0; tick(); rst_n=1;
            in_epoch=32'h730b0140+mode;
            while (taken<16) begin
                rng=rng*1664525+1013904223;
                in_valid=sent<4096 && (sent<2 || mode==0 || rng[17:16]!=0);
                out_ready=mode==0 || (stalls>=17 && rng[25:24]!=0);
                in_seq=sent[11:0]; in_last=&in_seq;
                if (in_valid) begin
                    {act_scales,weight_scale,acts,weights}=packets[sent];
                    if (sent%8!=0) begin weight_scale='x; act_scales='x; end
                end else if (mode==2)
                    {act_scales,weight_scale,acts,weights}=packets[rng[11:0]];
                else if (mode==3) begin
                    in_seq='x; in_last='x; weights='x; acts='x; weight_scale='x; act_scales='x;
                end
                tick();
                if (cycles>8500) $fatal(1,"timeout");
            end
            if (sent!=4096 || (mode>0 && (gaps<1000 || stalls<17))) $fatal(1,"coverage");
            $display("TILE %0d %0d %0d %0d %0d %0d %0d %0d %0d",mode,cycles-1,sent,taken,gaps,
                     stalls,measured,flips0,flips1);
        end
        $finish;
    end
endmodule
