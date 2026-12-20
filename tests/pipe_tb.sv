`timescale 1ns/1ps
module pipe_tb;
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
    ick_pipe_array dut(.*);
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
            if (busy || fault!==0 || out_valid!==0 || group_commit || dut.locks!==0) $fatal(1,"reset");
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
    // Taps are Verilog wires so the same scoreboard runs in both engines.
    integer pe_edges [0:7], w_edges [0:7], act_edges [0:7];
    wire [7:0] local_match,local_live;
    wire [7:0] local_reads, local_pending, local_steps, local_ready;
    wire [11:0] local_seq[0:7], local_addr[0:7], request_addr[0:7];
    wire [1279:0] local_bus[0:7];
    wire [95:0] local_w[0:7];
    wire [15:0] local_s[0:7];
    for (genvar c=0;c<8;c=c+1) begin: probe
        wire pe_clk=dut.cluster[c].lane.pe_clk;
        wire w_clk=dut.cluster[c].lane.w_clk;
        wire act_clk=dut.cluster[c].lane.act_clk;
        assign local_match[c]=dut.cluster[c].lane.match;
        assign local_live[c]=dut.cluster[c].lane.live;
        assign local_reads[c]=dut.cluster[c].lane.read_word;
        assign local_pending[c]=dut.cluster[c].lane.pending;
        assign local_steps[c]=dut.cluster[c].lane.step;
        assign local_ready[c]=&dut.cluster[c].lane.ready;
        assign local_seq[c]=dut.cluster[c].lane.seq_in;
        assign local_addr[c]=dut.cluster[c].lane.next_addr;
        assign request_addr[c]=dut.cluster[c].lane.request_addr;
        assign local_bus[c]=dut.cluster[c].lane.bus;
        assign local_w[c]=dut.cluster[c].lane.weights;
        assign local_s[c]=dut.cluster[c].lane.sw;
        time start_pe=0, start_w=0, start_act=0;
        initial begin pe_edges[c]=0; w_edges[c]=0; act_edges[c]=0; end
        always @(posedge pe_clk) begin
            if (!clk || $time%10!=5) $fatal(1,"partial PE pulse");
            pe_edges[c]=pe_edges[c]+1; start_pe=$time;
        end
        always @(posedge w_clk) begin
            if (!clk || $time%10!=5) $fatal(1,"partial W pulse");
            w_edges[c]=w_edges[c]+1; start_w=$time;
        end
        always @(posedge act_clk) begin
            if (!clk || $time%10!=5) $fatal(1,"partial A pulse");
            act_edges[c]=act_edges[c]+1; start_act=$time;
        end
        always @(negedge pe_clk) if ($time>10 && $time-start_pe!=5) $fatal(1,"PE runt");
        always @(negedge w_clk) if ($time>10 && $time-start_w!=5) $fatal(1,"W runt");
        always @(negedge act_clk) if ($time>10 && $time-start_act!=5) $fatal(1,"A runt");
        // Compare each pulse to the source-edge contract, including reset,
        // forced scan, fills, inactive lanes, issue gaps and output holds.
        reg [2:0] need;
        always @(posedge clk) begin
            need = !rst_n || scan_enable ? 3'b111 :
                {dut.cluster[c].lane.live && (!dut.cluster[c].lane.produced ||
                     (out_valid[c] && out_ready[c])),
                 w_valid[c] || dut.cluster[c].lane.acquire || dut.cluster[c].lane.release_lock ||
                    local_reads[c] || local_pending[c],local_pending[c]};
            #1;
            if ({pe_clk,w_clk,act_clk}!==need)
                $fatal(1,"clock mismatch t=%0t c=%0d got %b need %b",$time,c,{pe_clk,w_clk,act_clk},need);
        end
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
    reg [7:0] bad_tags=0;
    task automatic issue(input integer n,input [7:0] mask,input reg spare);
        integer c;
        reg [255:0] tiles;
        reg [7:0] granted;
        begin
            cmd_valid=1; cmd_count=n[5:0]; cmd_mask=mask;
            cmd_slot=spare ? 8'h55 : 8'haa;
            cmd_epoch=E; cmd_window=tag;
            for(c=0;c<N;c=c+1) begin
                tiles[32*c+:32]=32'h213d0000+tile(c,spare);
                if (bad_tags[c]) tiles[32*c+13]=1;
            end
            cmd_tile=tiles;
            @(posedge clk); if (!cmd_ready) $fatal(1,"issue");
            if (bad_tags!=0 && w_ready!==0) $fatal(1,"same-slot reservation");
            granted=mask & local_match;
            @(negedge clk); cmd_valid=0; cmd_mask=~mask;
            if (busy!==1 || dut.admitting!==1 || dut.locks!==granted || fault!==0 ||
                dut.a_read!==0 || group_commit || |out_valid) $fatal(1,"bad admission");
            if (bad_tags!=0 && w_ready!==bad_tags) $fatal(1,"reservation after lookup");
            @(negedge clk);
            if (dut.admitting!==0) $fatal(1,"stuck admission");
        end
    endtask
    task automatic run_wave(input integer n,input [7:0] mask,input reg spare,
                            input integer mode,input reg prefetch);
        integer c,j,ticks,reads,steps,blocks,wi,waits,pc,wc,ac,first,last_take,isolated;
        integer a0[0:7],w0[0:7],act0[0:7],seen[0:7];
        reg [7:0] held;
        reg [260:0] retry[0:7];
        reg [255:0] expected;
        reg [7:0] keep;
        reg done;
        integer flips,local_flips;
        reg [1279:0] previous,previous_local[0:7],root_response,expect_bus;
        reg [11:0] addr1,addr2;
        reg [7:0] closed;
        reg req1,req2,can_publish;
        reg [111:0] word,scale_word;
        reg [1279:0] a_word,a_head;
        integer idx;
        begin
            reads=0; steps=0; ticks=2; done=0; blocks=0; held=0; wi=0; waits=0;
            for (c=0;c<N;c=c+1) begin
                a0[c]=pe_edges[c]; w0[c]=w_edges[c]; act0[c]=act_edges[c]; seen[c]=0;
            end
            flips=0; local_flips=0; req1=0; req2=0; closed=0; can_publish=0;
            first=0; last_take=0; isolated=0; addr1=0; addr2=0;
            issue(n,mask,spare);
            while (!done) begin
                random_word={random_word[30:0],random_word[31]^random_word[21]^random_word[1]^random_word[0]};
                allow_read=mode!=2 || (ticks>38 && random_word[31:30]!=0);
                if (mode==3) allow_read=(ticks==2 || ticks>13) && !(reads==2048 && waits<30) &&
                                             !(reads==4095 && waits<51) && reads<4096;
                if (prefetch && wi<4096) put_w(wi,1,0);
                else w_valid=0;
                out_ready=mode==2 ? random_word[7:0] : 8'hff;
                if (mode==1 && blocks<1024) out_ready[0]=0;
                @(posedge clk);
                if (!busy || cmd_ready || a_ready || fault!==0 || failed!==0 || w_fault!==0 ||
                    a_fault!==0 || dut.locks!==mask || (out_valid & ~mask)!==0)
                    $fatal(1,"protocol %0d %0d",job,ticks);
                if (|w_valid) begin
                    if (w_ready!=='1) $fatal(1,"spare fill failed");
                    wi=wi+1;
                end
                if (dut.a_read!==(allow_read && reads<4096) || dut.a_addr!==reads[11:0])
                    $fatal(1,"read ordering %0d tick %0d",job,ticks);
                if (local_reads!==(dut.a_read ? mask : 8'd0) ||
                    local_pending!==(req1 ? mask : 8'd0) || local_steps!==(req2 ? mask : 8'd0))
                    $fatal(1,"local issue pipeline j=%0d t=%0d got %h %h %h",
                           job,ticks,local_reads,local_pending,local_steps);
                if ((dut.checked & ~mask)!==0 || dut.drained!==closed ||
                    dut.publish!==can_publish || (!can_publish && out_valid!==0) ||
                    group_commit!==(closed==mask))
                    $fatal(1,"publication barrier j=%0d t=%0d",job,ticks);
                can_publish=(dut.checked==mask);
                if (dut.publish && dut.checked!==mask) $fatal(1,"early publish");
                if (|out_valid && first==0) first=ticks;
                if (req1) begin
                    idx=wave*256+int'(addr1[7:0]);
                    a_word=a_rom[idx]; a_head=a_rom[idx-(idx%8)];
                    root_response={a_head[1279:1024],a_word[1023:0]};
                    for(j=n;j<8;j=j+1) begin
                        root_response[128*j+:128]=0;
                        root_response[1024+32*j+:32]=32'h3f800000;
                    end
                    if (dut.bus!==root_response) $fatal(1,"root activation %0d %0d",job,addr1);
                    if (addr1!=0) flips=flips+$countones(dut.bus^previous);
                    previous=dut.bus;
                    if (!req2 && !dut.a_read) isolated=isolated+1;
                end else if (reads!=0 && dut.bus!==previous) $fatal(1,"root changed in bubble");
                for(c=0;c<8;c=c+1) if (mask[c]) begin
                    if (local_addr[c]!==reads[11:0] || (req1 && request_addr[c]!==addr1))
                        $fatal(1,"W address j=%0d c=%0d t=%0d",job,c,ticks);
                    if (req2) begin
                        idx=tile(c,spare)*4096+int'(addr2);
                        word=w_rom[idx]; scale_word=w_rom[idx-(idx%8)];
                        if (local_seq[c]!==addr2 || !local_ready[c] ||
                            local_w[c]!==word[95:0] || local_s[c]!==scale_word[111:96])
                            $fatal(1,"W response j=%0d c=%0d seq=%0d",job,c,addr2);
                        if (local_bus[c]!==expect_bus) $fatal(1,"local A j=%0d c=%0d seq=%0d",job,c,addr2);
                        if (steps!=0) local_flips=local_flips+$countones(local_bus[c]^previous_local[c]);
                        previous_local[c]=local_bus[c];
                    end else if (!scan_enable && steps!=0 && local_bus[c]!==previous_local[c])
                        $fatal(1,"unrequested local activation update");
                end
                if (req2) begin
                    if (addr2!==steps[11:0]) $fatal(1,"sequence");
                    steps=steps+1;
                end
                if (req1) expect_bus=dut.bus;
                req2=req1; addr2=addr1;
                req1=dut.a_read; addr1=dut.a_addr;
                if (dut.a_read) reads=reads+1;
                if (!allow_read && reads<4096) waits=waits+1;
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
                            if(out_last[c]) begin closed[c]=1; last_take=ticks; end
                            seen[c]=seen[c]+1;
                        end
                    end
                end
                done=group_commit;
                if (done && (out_valid!=0 || ticks!=last_take+1)) $fatal(1,"commit timing");
                @(negedge clk); ticks=ticks+1;
                if (ticks>14000) $fatal(1,"timeout %0d %0d",steps,reads);
            end
            if (steps!=4096 || reads!=4096 || busy || dut.locks!==0 ||
                group_commit || out_valid!==0 || wi!=(prefetch ? 4096 : 0)) $fatal(1,"bad retire");
            pc=0; wc=0; ac=0;
            for(c=0;c<8;c=c+1) begin
                if (seen[c]!=(mask[c] ? 16 : 0)) $fatal(1,"row count");
                if (!scan_enable && !mask[c] &&
                    (pe_edges[c]!=a0[c] || act_edges[c]!=act0[c] || (!prefetch && w_edges[c]!=w0[c]))) $fatal(1,"inactive clock");
                pc=pc+pe_edges[c]-a0[c]; wc=wc+w_edges[c]-w0[c]; ac=ac+act_edges[c]-act0[c];
            end
            if (local_flips!=flips*$countones(mask)) $fatal(1,"broadcast count");
            $display("WAVE %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                      job,wave,n,mask,ticks,pc,wc,ac,waits,blocks,flips,local_flips,first,last_take,isolated);
            job=job+1;
            w_valid=0; allow_read=1; out_ready=0;
        end
    endtask
    task automatic quiet_fault(input integer span);
        integer total,c;
        begin
            total=0;
            for(c=0;c<8;c=c+1) total=total+pe_edges[c]+w_edges[c]+act_edges[c];
            repeat(span) begin
                @(negedge clk);
                if (dut.locks!==0 || local_live!==0 || local_pending!==0 || local_steps!==0 ||
                    dut.a_read!==0 || group_commit || out_valid!==0 || busy || cmd_ready)
                    $fatal(1,"post-fault activity");
            end
            for(c=0;c<8;c=c+1) total=total-pe_edges[c]-w_edges[c]-act_edges[c];
            if (total!=0) $fatal(1,"post-fault clocks %0d",-total);
            $display("QUIET %0d %0d %0d %0d",fault,failed,span,-total);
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
        for(q=0;q<600;q=q+1) begin
            @(posedge clk); if(group_commit || |out_valid) $fatal(1,"fault published");
        end
        @(negedge clk);
        if(fault!==8'h26 || failed!==1 || busy) $fatal(1,"fault loss");
        quiet_fault(256);
        reset(); fill(2,4,1,0);
        // Two miss tags and six successful leases. A same-slot offer is
        // deferred on all eight lanes, even when the matching tag is absent.
        bad_tags=8'h81; put_w(0,0,0); issue(4,8'hff,0); w_valid=8'h7e; bad_tags=0;
        if (fault!==1 || failed!==8'h81 || busy || !dut.cancel || dut.locks!==8'h7e)
            $fatal(1,"partial lock fault");
        // Missed slots accepted on the admission edge. Hold the remainder
        // through cancellation until all six matching slots can also write.
        if (w_ready!==8'h81) $fatal(1,"write before cancel");
        @(negedge clk);
        if (dut.locks!==0 || w_ready!==8'hff) $fatal(1,"leases after cancel");
        @(negedge clk); w_valid=0;
        if (w_fault!==0) $fatal(1,"lost or duplicate W writes");
        quiet_fault(16);
        reset(); fill(2,4,1,0);
        // Reject a missing activation window after all W slots were locked.
        tag=tag+1; issue(4,8'h24,0);
        if (fault!==2 || failed!==8'h24 || busy || !dut.cancel || dut.locks!==8'h24)
            $fatal(1,"A miss release");
        @(negedge clk); quiet_fault(16);
        reset(); fill(2,4,1,0); run_wave(4,8'hff,0,0,0);
        $display("RECOVERED BLOCKED STALE NONFINITE");
        // Cancel on the first pending SRAM response and retry stale tags.
        issue(4,8'h81,0); @(negedge clk);
        if (local_pending!==8'h81 || local_steps!=0) $fatal(1,"pending cancel point");
        reset(); issue(4,8'h81,0);
        if (fault!==1 || failed!==8'h81 || busy || group_commit) $fatal(1,"pending cancel");
        reset(); fill(1,2,1,0); run_wave(2,8'h81,0,3,0);
        $display("RECOVERED PENDING");
        // Cancel with a live PE and both response stages occupied.
        issue(2,8'ha5,0); repeat(2049) @(negedge clk);
        if (local_pending!==8'ha5 || local_steps!==8'ha5) $fatal(1,"live cancel point");
        reset(); fill(0,3,1,0); run_wave(3,8'ha5,0,2,0);
        $display("RECOVERED LIVE");
        fill(2,6,0,0); run_wave(6,8'h42,0,3,0);
        fill(3,7,0,0); run_wave(7,8'hff,0,2,0);
`endif
        $fclose(logf);
        $finish;
    end
endmodule
