// Real and synthetic tile regression. Both simulators read the same bitstream.
// Set stimulus at falling edges; sample all handshakes at rising edges.
`timescale 1ns/1ps
module projection_tb;
    localparam integer N=`N_CASES;
    reg clk=0, rst_n=0, in_valid=0, in_last=0, out_ready=0;
    reg [11:0] in_seq=0;
    reg [31:0] in_epoch=0;
    reg [95:0] weights=0;
    reg [511:0] acts=0;
    reg [15:0] weight_scale=0;
    reg [127:0] act_scales=0;
    wire in_ready, out_valid, out_last;
    wire [3:0] out_row, fault;
    wire [31:0] out_epoch;
    wire [127:0] out_data;
    ick_projection dut(.*);
    always #5 clk=~clk;

    reg [751:0] packets[0:N*4096-1];
    reg [127:0] expected[0:N*16-1];
    reg [31:0] src_rng=32'h361a8375;
    reg [15:0] dst_rng=16'h23ab;
    reg [164:0] held_packet;
    reg held=0;
    integer cycles=0, sent=0, seen=0, logf, accepted, retired;
    integer frame_start=0, first_out=0, stalls=0, bubbles=0;
    reg stress;
    initial begin
        $readmemh("packets.hex",packets);
        $readmemh("expected.hex",expected);
        logf=$fopen("observed.txt","w");
        if (logf==0) $fatal(1,"cannot open log");
        repeat(3) @(negedge clk);
        rst_n=1;
        while (seen<N*16) begin
            // The next frame can already be valid while this one drains.
            stress=(seen/16)%2==1;
            src_rng={src_rng[30:0],src_rng[31]^src_rng[21]^src_rng[1]^src_rng[0]};
            dst_rng={dst_rng[14:0],dst_rng[15]^dst_rng[13]^dst_rng[12]^dst_rng[10]};
            if (!in_valid && sent<N*4096 && (!stress || src_rng[1:0]!=0)) begin
                in_seq=sent[11:0];
                in_epoch=32'hab810000+(sent/4096);
                in_last=&in_seq;
                {act_scales,weight_scale,acts,weights}=packets[sent];
                if (in_seq[2:0]!=0) begin
                    weight_scale='x;
                    act_scales='x;
                end
                in_valid=1;
            end
            out_ready=!stress || (dst_rng[1:0]!=0 && (seen%16!=0 || stalls>=17));
            @(posedge clk);
            if (fault!==0) $fatal(1,"fault=%h at input %d",fault,sent);
            if ((in_ready!==0 && in_ready!==1) || (out_valid!==0 && out_valid!==1))
                $fatal(1,"unknown handshake");
            if (held && (out_valid!==1 || {out_epoch,out_row,out_last,out_data}!==held_packet))
                $fatal(1,"changed blocked row");
            held=out_valid && !out_ready;
            if (held) begin
                held_packet={out_epoch,out_row,out_last,out_data};
                stalls=stalls+1;
            end
            if (in_ready && !in_valid) bubbles=bubbles+1;
            accepted=(in_valid && in_ready) ? 1 : 0;
            retired=(out_valid && out_ready) ? 1 : 0;
            if (out_valid) begin
                if (in_ready || sent!=(seen/16+1)*4096) $fatal(1,"non-atomic publication");
                if (out_row!==seen[3:0] || out_epoch!==(32'hab810000+seen/16) ||
                    out_last!==(&seen[3:0])) $fatal(1,"bad output metadata, row %0d",seen);
                if (out_data!==expected[seen])
                    $fatal(1,"row %0d got %h expected %h",seen,out_data,expected[seen]);
            end
            sent=sent+accepted;
            if (retired!=0) begin
                if ((seen%16)==0) first_out=cycles-frame_start;
                $fdisplay(logf,"%0d %h",seen,out_data);
                if ((seen%16)==15) begin
                    $display("TILE %0d %0d %0d %0d %0d",seen/16,cycles-frame_start+1,first_out,bubbles,stalls);
                    if (stress && (bubbles==0 || stalls<17)) $fatal(1,"stress coverage");
                    frame_start=cycles+1;
                    stalls=0; bubbles=0;
                end
                seen=seen+1;
            end
            cycles=cycles+1;
            if (cycles>N*8500) $fatal(1,"timeout");
            @(negedge clk);
            if (accepted!=0) in_valid=0;
        end
        out_ready=1;
        repeat (25) begin
            @(posedge clk);
            if (out_valid!==0 || in_ready!==1 || fault!==0) $fatal(1,"residual state");
        end
        $fclose(logf);
        $finish;
    end
endmodule
