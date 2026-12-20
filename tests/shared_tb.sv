`timescale 1ns/1ps
module shared_tb #(
    parameter integer N=8,
    parameter bit RELAY=1
);
    reg clk=0,rst_n=0;
    always #5 clk=~clk;
    reg [N-1:0] w_valid=0,w_slot=0,w_last=0,w_ok='1;
    wire [N-1:0] w_ready;
    reg [N*32-1:0] w_epoch=0,w_tile=0;
    reg [N*12-1:0] w_seq=0;
    reg [N*96-1:0] w_data=0;
    reg [N*16-1:0] w_scale=0;
    wire [N*4-1:0] w_fault;
    reg a_valid=0,a_last=0,a_ok=1;
    wire a_ready;
    reg [31:0] a_epoch=0,a_window=0;
    reg [5:0] a_count=0;
    reg [9:0] a_seq=0;
    reg [1023:0] a_data=0;
    reg [255:0] a_scale=0;
    wire [3:0] a_fault;
    reg cmd_valid=0,allow_read=1;
    reg [N-1:0] cmd_mask=0,cmd_slot=0;
    reg [31:0] cmd_epoch=0,cmd_window=0;
    reg [N*32-1:0] cmd_tile=0;
    reg [5:0] cmd_count=0;
    wire cmd_ready,busy,group_commit;
    wire [7:0] fault;
    wire [N-1:0] out_valid,out_last,failed;
    reg [N-1:0] out_ready=0;
    wire [31:0] out_epoch,out_window;
    wire [N*32-1:0] out_tile;
    wire [1:0] out_wave;
    wire [N*4-1:0] out_row;
    wire [7:0] out_mask;
    wire [N*256-1:0] out_data;
    wire a_rd,w_rd,consume;
    wire [11:0] address_a,address_w,sequence_q;
    wire [N-1:0] lease;
    wire [1279:0] bus_value;
`ifdef PRIVATE
    ick_array dut(.*);
    assign group_commit=out_valid[0] && out_last[0] && out_ready[0];
    assign a_rd=dut.issue;
    assign w_rd=dut.issue;
    assign consume=dut.step;
    assign address_a=dut.fetch[11:0];
    assign address_w=dut.fetch[11:0];
    assign sequence_q=dut.seq_q;
    assign lease=dut.locked;
    assign bus_value={dut.sa,dut.acts};
    assign failed=0;
`else
    ick_shared_array #(.N(N),.RELAY(RELAY)) dut(.*);
    assign a_rd=dut.a_read;
    assign w_rd=dut.w_read;
    assign consume=dut.step;
    assign address_a=dut.a_addr;
    assign address_w=dut.w_addr;
    assign sequence_q=dut.seq_out;
    assign lease=dut.unused_locked;
    assign bus_value=dut.bus;
`endif
    reg [111:0] w_rom [0:32767];
    reg [1279:0] a_rom [0:1023];
    reg [255:0] golden [0:511];
    localparam [31:0] E=32'h619c072a, WINDOW=32'h213d0021;
    integer base=0,job=0,logf;
    reg [31:0] random_word=32'h7b42e351;
    function automatic integer tile(input integer c,input reg spare);
        tile=spare ? 7-base-c : base+c;
    endfunction
    task automatic reset;
        begin
            rst_n=0; w_valid=0; a_valid=0; cmd_valid=0; out_ready=0; allow_read=1;
            repeat (2) @(negedge clk);
            rst_n=1;
            @(negedge clk);
            if (busy || fault!==0 || out_valid!==0 || group_commit || lease!==0) $fatal(1,"reset");
        end
    endtask
    task automatic put_w(input integer k,input reg spare,input reg inject);
        integer c,b;
        reg [111:0] sample_w;
        reg [16*N-1:0] drive_w_scale;
        reg [96*N-1:0] drive_w_data;
        reg [1*N-1:0] drive_w_valid;
        reg [1*N-1:0] drive_w_slot;
        reg [32*N-1:0] drive_w_epoch;
        reg [32*N-1:0] drive_w_tile;
        reg [12*N-1:0] drive_w_seq;
        reg [1*N-1:0] drive_w_last;
        begin
            for (c=0;c<N;c=c+1) begin
                b=tile(c,spare);
                drive_w_valid[c]=1; drive_w_slot[c]=spare^c[0]; drive_w_epoch[c*32+:32]=E;
                drive_w_tile[32*c+:32]=32'h213d0000+b; drive_w_seq[12*c+:12]=k[11:0];
                drive_w_last[c]=(k==4095);
                sample_w=w_rom[b*4096+k];
                drive_w_data[c*96+:96]=sample_w[95:0];
                drive_w_scale[c*16+:16]=sample_w[111:96];
                if (inject) begin
                    drive_w_data[c*96+:96]=(c==0 && k==0) ? {16{6'd1}} : 96'd0;
                    drive_w_scale[c*16+:16]=16'h3c00;
                end
                if (k%8!=0) drive_w_scale[16*c+:16]='x;
            end
            w_scale=drive_w_scale;
            w_data=drive_w_data;
            w_valid=drive_w_valid;
            w_slot=drive_w_slot;
            w_epoch=drive_w_epoch;
            w_tile=drive_w_tile;
            w_seq=drive_w_seq;
            w_last=drive_w_last;
        end
    endtask
    task automatic load(input integer n,input reg weights,input reg inject);
        integer i,k,lim;
        begin
            lim=256*((n+7)/8);
            for (k=0;k<(weights ? 4096 : lim);k=k+1) begin
                if (weights) put_w(k,0,inject);
                a_valid=k<lim;
                if (a_valid) begin
                    a_seq=k[9:0]; a_epoch=E; a_window=WINDOW; a_count=n[5:0]; a_last=k==lim-1;
                    {a_scale,a_data}=a_rom[k];
                    for (i=0;i<8;i=i+1) if (8*(k/256)+i>=n) begin
                        a_data[128*i+:128]='x;
                        a_scale[32*i+:32]=32'h7fc0a000;
                    end
                    if (k%8!=0) a_scale='x;
                    if (inject && k==256) begin
                        a_data[1023:896]={16{8'd127}};
                        a_scale[255:224]=32'h7f7fffff;
                    end
                end
                @(posedge clk);
                if (k==0 && weights && !inject) begin
                    for (i=0;i<N;i=i+1)
                        if (w_scale[16*i+:16]!==w_rom[(base+i)*4096][111:96])
                            $fatal(1,"stimulus mismatch %h",w_scale);
                end
                if ((a_valid && !a_ready) || (weights && w_ready!=='1) || busy || fault!==0 ||
                    w_fault!==0 || a_fault!==0 || out_valid!==0) $fatal(1,"load k=%0d ar=%b wr=%b busy=%b fault=%h w_fault=%h af=%h ov=%b seq=%h s=%h",k,a_ready,w_ready,busy,fault,w_fault,a_fault,out_valid,w_seq,w_scale);
                @(negedge clk);
            end
            a_valid=0; w_valid=0;
        end
    endtask
    task automatic start_cmd(input integer n,input [N-1:0] mask,input reg spare);
        integer c;
        reg [1*N-1:0] drive_cmd_slot;
        reg [32*N-1:0] drive_cmd_tile;
        begin
            cmd_valid=1; cmd_epoch=E; cmd_count=n[5:0]; cmd_window=WINDOW; cmd_mask=mask;
            for (c=0;c<N;c=c+1) begin
                drive_cmd_slot[c]=spare^c[0];
                drive_cmd_tile[c*32+:32]=32'h213d0000+tile(c,spare);
            end
            cmd_slot=drive_cmd_slot;
            cmd_tile=drive_cmd_tile;
        end
    endtask
    task automatic execute(input integer n,input [N-1:0] mask,input reg spare,
                           input integer mode,input reg prefetch);
        integer ticks,c,j,reads,weights,steps,blocked,first,quick,late,wi,ix,rows;
        integer seen [0:N-1];
        integer up,down,throttled;
        reg [1279:0] prev;
        reg [N-1:0] held;
        reg [271:0] saved [0:N-1];
        reg [255:0] target;
        reg [7:0] keep;
        reg committed;
        begin
            ticks=1; reads=0; weights=0; steps=0; blocked=0; first=-1; quick=-1; late=-1;
            wi=0; rows=16*((n+7)/8); held=0; committed=0; prev=0; up=0; down=0; throttled=0;
            for (c=0;c<N;c=c+1) seen[c]=0;
            start_cmd(n,mask,spare);
            @(posedge clk);
            if (!cmd_ready) $fatal(1,"no command handshake");
            @(negedge clk); cmd_valid=0;
            while (!committed) begin
                random_word={random_word[30:0],random_word[31]^random_word[21]^random_word[1]^random_word[0]};
                allow_read=mode!=2 || random_word[31:30]!=0;
                if (prefetch && wi<4096) put_w(wi,1,0);
                else w_valid=0;
                for (c=0;c<N;c=c+1) begin
                    out_ready[c]=(mode!=2 || random_word[2*c+:2]!=0);
                    if (mode==1 && c==0 && blocked<1024) out_ready[c]=0;
                    if (mode==3) out_ready[c]=(ticks%N==c);
                end
                @(posedge clk);
                if (busy!==1 || lease!==mask || cmd_ready || a_ready || fault!==0 || w_fault!==0 ||
                    a_fault!==0 || failed!==0 || (out_valid & ~mask)!==0)
                    $fatal(1,"protocol fault %d %d %h %h",job,ticks,fault,lease);
                if (|w_valid) begin
                    if (w_ready!=='1) $fatal(1,"spare blocked");
                    wi=wi+1;
                end
                if (a_rd) begin
                    if (address_a!==reads[11:0] || !allow_read) $fatal(1,"A order");
                    reads=reads+1;
                end
                if (w_rd) begin
                    if (address_w!==weights[11:0]) $fatal(1,"W order");
                    weights=weights+1;
                end
                if (consume) begin
                    if (sequence_q!==steps[11:0]) $fatal(1,"projection order");
                    steps=steps+1;
                end
                if (!allow_read) throttled=throttled+1;
                if (mode==0 && ticks>1) begin
                    if (ticks>2) begin
                        up=up+$countones(bus_value & ~prev);
                        down=down+$countones(~bus_value & prev);
                    end
                    prev=bus_value;
                end
                if (out_valid[0] && !out_ready[0]) blocked=blocked+1;
                for (c=0;c<N;c=c+1) begin
                    if (held[c] && (!out_valid[c] || saved[c]!=={out_wave,out_row[4*c+:4],
                            out_mask,out_last[c],out_data[256*c+:256],1'b0}))
                        $fatal(1,"lost held output");
                    held[c]=out_valid[c] && !out_ready[c];
                    if (held[c]) saved[c]={out_wave,out_row[4*c+:4],out_mask,out_last[c],out_data[256*c+:256],1'b0};
                    if (out_valid[c]) begin
                        ix=seen[c]/16;
                        target=golden[tile(c,spare)*64+seen[c]];
                        for (j=0;j<8;j=j+1) begin
                            keep[j]=(ix*8+j<n);
                            if (!keep[j]) target[32*j+:32]=0;
                        end
                        if (out_wave!==ix[1:0] || out_row[4*c+:4]!==seen[c][3:0] ||
                            out_mask!==keep || out_epoch!==E || out_window!==WINDOW ||
                            out_tile[32*c+:32]!==cmd_tile[c*32+:32] ||
                            out_last[c]!==(seen[c]==rows-1) || out_data[c*256+:256]!==target)
                            $fatal(1,"mismatch job=%d c=%d i=%d",job,c,seen[c]);
                        if (out_ready[c]) begin
                            if (first<0) first=ticks;
                            $fdisplay(logf,"%0d %0d %0d %h %h",job,tile(c,spare),seen[c],keep,out_data[c*256+:256]);
                            seen[c]=seen[c]+1;
                            if (seen[c]==16 && quick<0) quick=ticks;
                            if (seen[c]==16) late=ticks;
                        end
                    end
                end
                committed=group_commit;
                ticks=ticks+1;
                if (ticks>40000) $fatal(1,"timeout");
                @(negedge clk);
            end
            w_valid=0; out_ready=0; allow_read=1;
            for (c=0;c<N;c=c+1) if (seen[c]!=(mask[c] ? rows:0)) $fatal(1,"early commit");
            if (busy || lease!==0 || group_commit || reads!=rows*256 || weights!=reads || steps!=reads ||
                wi!=(prefetch ? 4096 : 0)) $fatal(1,"issue accounting");
            $display("DONE %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                    job,n,mask,mode,ticks,first,quick,late,reads,wi,throttled,up,down);
            job=job+1;
        end
    endtask

    integer q,z;
    initial begin
        $readmemh("w.hex",w_rom);
        $readmemh("a.hex",a_rom);
        $readmemh("y.hex",golden);
        logf=$fopen("observed.txt","w");
        if (logf==0) $fatal(1,"cannot open output");
`ifdef PRIVATE
        for (base=0;base<8;base=base+1) begin
            reset(); load(32,1,0); execute(32,'1,0,0,0);
        end
`elsif SHORT
        reset(); load(9,1,0); execute(9,'1,0,2,0);
`else
        reset(); load(32,1,0); execute(32,'1,0,0,1);
        execute(32,'1,1,1,0);
        load(9,0,0); execute(9,'1,0,2,0);
        load(31,0,0); execute(31,{N{1'b1}}/3,1,3,0);
        load(1,0,0); execute(1,'1,0,0,0);
        // Hold a whole wave indefinitely, reset while the sink is stopped.
        start_cmd(1,'1,0); @(negedge clk); cmd_valid=0;
        repeat (4400) @(negedge clk);
        if (out_valid!=='1 || !busy || group_commit || a_ready) $fatal(1,"premature finish");
        reset(); start_cmd(1,'1,0); @(negedge clk); cmd_valid=0;
        if (fault!==1 || failed!=='1 || group_commit) $fatal(1,"stale tag");
        reset(); start_cmd(8,0,0); @(negedge clk); cmd_valid=0;
        if (fault!==6 || group_commit) $fatal(1,"empty command");
        // Only cluster 0 sees a nonzero product on wave 1. Its upper
        // projection overflows; no cluster may commit the command.
        reset(); load(16,1,1); start_cmd(16,'1,0); @(negedge clk); cmd_valid=0;
        out_ready='1; z=0;
        for (q=0;q<8500;q=q+1) begin
            @(posedge clk);
            if (group_commit || |out_last || (out_wave==1 && |out_valid)) $fatal(1,"fault leaked");
            z=z+$countones(out_valid);
        end
        if (fault!==8'h26 || failed!==1 || z!=16*N || busy || cmd_ready) $fatal(1,"fault loss");
        @(negedge clk);
        $display("ABORTED %0d",z);
        reset(); load(4,1,0); execute(4,'1,0,0,0);
`endif
        $fclose(logf);
        $finish;
    end
endmodule
