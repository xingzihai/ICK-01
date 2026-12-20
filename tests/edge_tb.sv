`timescale 1ns/1ps
module edge_tb #(parameter bit NARROW=0,GATING=1,ISOLATE=1);
    localparam N=8;
    reg scan_enable=0;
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
    ick_edge_array #(.NARROW(NARROW),.GATING(GATING),.ISOLATE(ISOLATE)) dut(.*);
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
            if (busy || fault!==0 || out_valid!==0 || group_commit || dut.unused_locked!==0) $fatal(1,"reset");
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
    // Count actual gated edges. A pulse must start and end on a source edge.
    integer pe_edges [0:7], w_edges [0:7];
    for (genvar c=0;c<8;c=c+1) begin: probe
        time start_pe=0, start_w=0;
        initial begin pe_edges[c]=0; w_edges[c]=0; end
        always @(posedge dut.pe_clk[c]) begin
            if (!clk || $time%10!=5) $fatal(1,"partial PE pulse");
            pe_edges[c]=pe_edges[c]+1; start_pe=$time;
        end
        always @(posedge dut.w_clk[c]) begin
            if (!clk || $time%10!=5) $fatal(1,"partial W pulse");
            w_edges[c]=w_edges[c]+1; start_w=$time;
        end
        always @(negedge dut.pe_clk[c]) if ($time>10 && $time-start_pe!=5) $fatal(1,"PE runt");
        always @(negedge dut.w_clk[c]) if ($time>10 && $time-start_w!=5) $fatal(1,"W runt");
    end
    integer wave;
    reg [31:0] tag;
    task automatic fill(input integer number, n, input reg weights, poison);
        integer k, i;
        begin
            wave=number; tag=WINDOW+number;
            for(k=0;k<(weights ? 4096 : 256);k=k+1) begin
                if (weights) put_w(k,0,poison);
                a_valid=k<256; a_count=n[5:0]; a_epoch=E; a_window=tag;
                a_seq=k[9:0]; a_last=k==255;
                if (k<256) begin
                    {a_scale,a_data}=a_rom[256*number+k];
                    for (i=n;i<8;i=i+1) begin
                        a_data[128*i+:128]='x;
                        a_scale[32*i+:32]=32'h7fc00000;
                    end
                    if (poison && k==0) begin
                        a_data[1023:896]={16{8'd127}};
                        a_scale[255:224]=32'h7f7fffff;
                    end
                    if (k%8!=0) a_scale='x;
                end
                @(posedge clk);
                if ((a_valid && !a_ready) || (weights && w_ready!=='1) || busy || fault!==0 ||
                    w_fault!==0 || a_fault!==0 || out_valid!==0) $fatal(1,"bad fill %0d",k);
                @(negedge clk);
            end
            a_valid=0; w_valid=0;
        end
    endtask
    task automatic issue(input integer n,input [7:0] mask,input reg spare);
        integer c;
        reg [255:0] tiles;
        begin
            cmd_valid=1; cmd_count=n[5:0]; cmd_mask=mask;
            cmd_slot=spare ? 8'h55 : 8'haa;
            cmd_epoch=E; cmd_window=tag;
            for(c=0;c<N;c=c+1) tiles[32*c+:32]=32'h213d0000+tile(c,spare);
            cmd_tile=tiles;
            @(posedge clk); if (!cmd_ready) $fatal(1,"issue");
            @(negedge clk); cmd_valid=0; cmd_mask=~mask;
        end
    endtask
    task automatic run_wave(input integer n,input [7:0] mask,input reg spare,
                            input integer mode,input reg prefetch);
        integer c,j,ticks,reads,steps,blocks,wi,waits,pc,wc;
        integer a0[0:7],w0[0:7],seen[0:7];
        reg [7:0] held;
        reg [260:0] retry[0:7];
        reg [255:0] expected;
        reg [7:0] keep;
        reg done;
        integer flips[0:2];
        reg [1279:0] previous[0:2];
        begin
            reads=0; steps=0; ticks=1; done=0; blocks=0; held=0; wi=0; waits=0;
            for (c=0;c<N;c=c+1) begin
                a0[c]=pe_edges[c]; w0[c]=w_edges[c]; seen[c]=0;
            end
            for(c=0;c<3;c=c+1) flips[c]=0;
            issue(n,mask,spare);
            while (!done) begin
                random_word={random_word[30:0],random_word[31]^random_word[21]^random_word[1]^random_word[0]};
                allow_read=mode!=2 || (ticks>37 && random_word[31:30]!=0);
                if (prefetch && wi<4096) put_w(wi,1,0);
                else w_valid=0;
                out_ready=mode==2 ? random_word[7:0] : 8'hff;
                if (mode==1 && blocks<1024) out_ready[0]=0;
                @(posedge clk);
                if (!busy || cmd_ready || a_ready || fault!==0 || failed!==0 || w_fault!==0 ||
                    a_fault!==0 || dut.unused_locked!==mask || (out_valid & ~mask)!==0)
                    $fatal(1,"protocol %0d %0d",job,ticks);
                if (|w_valid) begin
                    if (w_ready!=='1) $fatal(1,"spare fill failed");
                    wi=wi+1;
                end
                if (dut.a_read!==dut.w_read || (dut.a_read && (!allow_read || dut.a_addr!==reads[11:0])))
                    $fatal(1,"read ordering");
                if (dut.a_read) reads=reads+1;
                if (!allow_read) waits=waits+1;
                if (dut.step) begin
                    if (dut.seq_out!==steps[11:0]) $fatal(1,"step");
                    if (dut.low!==((!ISOLATE || |mask[3:0]) ? dut.bus : 1280'd0) ||
                        dut.high!==((!ISOLATE || |mask[7:4]) ? dut.bus : 1280'd0)) $fatal(1,"isolation");
                    if (steps!=0) begin
                        flips[0]=flips[0]+$countones(dut.bus^previous[0]);
                        flips[1]=flips[1]+$countones(dut.low^previous[1]);
                        flips[2]=flips[2]+$countones(dut.high^previous[2]);
                    end
                    previous[0]=dut.bus; previous[1]=dut.low; previous[2]=dut.high;
                    steps=steps+1;
                end
                if (out_valid[0] && !out_ready[0]) blocks=blocks+1;
                if (out_mask!==(8'hff >> (8-n)) || out_wave!==0 || out_epoch!==E || out_window!==tag)
                    $fatal(1,"metadata");
                for (c=0;c<N;c=c+1) begin
                    if (held[c] && (!out_valid[c] || retry[c]!=={out_data[256*c+:256],out_row[4*c+:4],out_last[c]}))
                        $fatal(1,"lost held packet");
                    held[c]=out_valid[c] && !out_ready[c];
                    retry[c]={out_data[256*c+:256],out_row[4*c+:4],out_last[c]};
                    if (out_valid[c]) begin
                        expected=golden[64*tile(c,spare)+16*wave+seen[c]];
                        keep=0;
                        for (j=0;j<8;j=j+1) begin
                            keep[j]=j<n;
                            if(j>=n) expected[32*j+:32]=0;
                        end
                        if (out_row[4*c+:4]!==seen[c][3:0] || out_last[c]!==(seen[c]==15) ||
                            out_data[256*c+:256]!==expected || seen[c]>=16 ||
                            out_tile[32*c+:32]!==cmd_tile[32*c+:32]) $fatal(1,"data %0d %0d %0d",job,c,seen[c]);
                        if (out_ready[c]) begin
                            $fdisplay(logf,"%0d %0d %0d %h %h",job,tile(c,spare),seen[c],keep,out_data[256*c+:256]);
                            seen[c]=seen[c]+1;
                        end
                    end
                end
                done=group_commit;
                if (done && !(|dut.take)) $fatal(1,"empty commit");
                @(negedge clk); ticks=ticks+1;
                if (ticks>14000) $fatal(1,"timeout %0d %0d",steps,reads);
            end
            if (steps!=4096 || reads!=4096 || busy || dut.unused_locked!==0 ||
                group_commit || out_valid!==0 || wi!=(prefetch ? 4096 : 0)) $fatal(1,"bad retire");
            pc=0; wc=0;
            for(c=0;c<8;c=c+1) begin
                if (seen[c]!=(mask[c] ? 16 : 0)) $fatal(1,"row count");
                if (GATING && !scan_enable && !mask[c] &&
                    (pe_edges[c]!=a0[c] || (!prefetch && w_edges[c]!=w0[c]))) $fatal(1,"inactive clock");
                pc=pc+pe_edges[c]-a0[c]; wc=wc+w_edges[c]-w0[c];
            end
            $display("WAVE %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                      job,wave,n,mask,ticks,pc,wc,waits,blocks,flips[0],flips[1],flips[2]);
            job=job+1;
            w_valid=0; allow_read=1; out_ready=0;
        end
    endtask
    integer q;
    initial begin
        $readmemh("w.hex",w_rom); $readmemh("a.hex",a_rom); $readmemh("y.hex",golden);
        logf=$fopen("observed.txt","w");
        if(logf==0) $fatal(1,"file");
        reset(); fill(0,8,1,0);
`ifdef SHORT
        run_wave(8,8'h0f,0,1,0);
        run_wave(8,8'h80,0,2,0);
`else
        run_wave(8,8'hff,0,0,1);
        for(q=1;q<4;q=q+1) begin
            fill(q,8,0,0); run_wave(8,8'hff,0,0,0);
        end
        run_wave(8,8'h0f,0,0,0);
        run_wave(8,8'hf0,0,0,0);
        run_wave(8,8'h01,0,1,0);
        run_wave(8,8'h03,1,0,0);
        run_wave(8,8'h11,1,0,0);
        run_wave(8,8'h11,1,2,0);
        fill(1,5,0,0); run_wave(5,8'h80,1,2,0);
        fill(0,1,0,0); run_wave(1,8'hff,0,0,0);
        scan_enable=1; run_wave(1,8'h01,0,0,0); scan_enable=0;
        // Reset a blocked command and reject the stale activation and W tags.
        issue(1,8'hff,0);
        repeat(4300) @(negedge clk);
        if(out_valid!=='1 || group_commit || !busy) $fatal(1,"blocked reset");
        reset(); issue(1,1,0);
        if(fault!==1 || busy || group_commit) $fatal(1,"stale after reset");
        reset(); fill(0,8,1,1); issue(8,8'hff,0); out_ready='1;
        for(q=0;q<4300;q=q+1) begin
            @(posedge clk); if(group_commit || |out_valid) $fatal(1,"fault published");
        end
        @(negedge clk);
        if(fault!==8'h26 || failed!==1 || busy) $fatal(1,"fault loss");
        reset(); fill(2,4,1,0); run_wave(4,8'hff,0,0,0);
        $display("RECOVERED");
`endif
        $fclose(logf);
        $finish;
    end
endmodule
