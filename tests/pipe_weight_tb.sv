// Independent FIFO scoreboard. The source array is an external Qwen3 W6
// packet stream. No priming of DUT flops or memories through testbench writes.
`timescale 1ns/1ps
module pipe_weight_tb;
    reg clk=0, rst_n=0, advance=0;
    reg w_valid=0, w_slot=0, w_last=0, w_ok=1;
    reg [31:0] w_epoch=37,w_tile=0;
    reg [11:0] w_seq=0;
    reg [95:0] w_data;
    reg [15:0] w_scale;
    reg lock_valid=0, lock_slot=0, release_lock=0, rd_en=0;
    reg [31:0] lock_epoch=37, lock_tile=0;
    reg [11:0] rd_addr=0;
    wire w_ready,lock_match,locked;
    wire [3:0] w_fault;
    wire [95:0] rd_data;
    wire [15:0] rd_scale;
    ick_pipe_weight_store dut(.*);
    wire ref_ready,ref_match,ref_locked;
    wire [3:0] ref_fault;
    wire [95:0] ref_data;
    wire [15:0] ref_scale;
    ick_silicon_weight_store baseline(.rd_en(rd_en && advance),.rd_data(ref_data),
        .rd_scale(ref_scale),.lock_match(ref_match),.locked(ref_locked),
        .w_ready(ref_ready),.w_fault(ref_fault),.*);

    // Observe every response register, including all unselected pages.
    wire [383:0] pages;
    wire [31:0] scales;
    wire [3:0] page_ce,raw_read;
    wire [1:0] scale_ce,raw_head;
    for (genvar b=0;b<2;b=b+1) begin: taps
        assign scales[16*b+:16]=dut.bank[b].scale_q;
        assign scale_ce[b]=dut.bank[b].capture_scale;
        assign raw_head[b]=dut.bank[b].scale_ram.A_REN;
        for (genvar p=0;p<2;p=p+1) begin: per_page
            assign pages[96*(2*b+p)+:96]=dut.bank[b].page[p].response;
            assign page_ce[2*b+p]=dut.bank[b].page[p].capture_page;
            assign raw_read[2*b+p]=dut.bank[b].page[p].wide.A_REN;
        end
    end

    reg [111:0] rom[0:32767];
    reg [383:0] want_pages;
    reg [31:0] want_scales;
    reg [95:0] want_data, queued_data;
    reg [15:0] want_scale, queued_scale;
    reg have=0, qslot, qpage, qhead, lease;
    reg profile=0;
    integer cycles=0, issued=0, retired=0, heads=0, concurrent=0;
    integer stalled=0, stalled_valid=0, stalled_write=0, bubbles=0, aborted=0;
    integer same_slot_replace=0, release_read=0, reacquired=0;
    integer page_flips, scale_flips, bus_flips, activations, scale_activations;
    reg [31:0] seed=32'ha2f7304e;

    task automatic tick;
        reg [383:0] old_pages;
        reg [31:0] old_scales;
        reg [111:0] old_bus, bus_diff;
        reg read_word, write_word, capture, head;
        reg [3:0] want_ce;
        reg [1:0] want_se;
        reg [111:0] value;
        begin
            #4;
            if ({w_ready,lock_match,locked,w_fault}!=={ref_ready,ref_match,ref_locked,ref_fault})
                $fatal(1,"directory mismatch cycle %0d",cycles);
            if ({rd_data,rd_scale,pages,scales}!=={want_data,want_scale,want_pages,want_scales})
                $fatal(1,"combinational bypass cycle %0d",cycles);
            if (w_valid && !w_ready) $fatal(1,"unexpected blocked write");
            if (lock_valid && !lock_match) $fatal(1,"expected lock match");
            old_pages=pages; old_scales=scales; old_bus={rd_data,rd_scale};
            capture=rst_n && advance && have;
            read_word=rst_n && advance && rd_en && locked;
            write_word=w_valid && w_ready;
            head=rd_addr[2:0]==0;
            want_ce=capture ? (4'b1 << {qslot,qpage}) : 0;
            want_se=capture && qhead ? (2'b1 << qslot) : 0;
            if ({page_ce,scale_ce}!=={want_ce,want_se})
                $fatal(1,"response enables cycle %0d",cycles);
            if (raw_read!==(read_word ? (4'b1 << {lease,rd_addr[11]}) : 4'd0) ||
                raw_head!==((read_word && head) ? (2'b1 << lease) : 2'd0))
                $fatal(1,"SRAM read enables cycle %0d",cycles);
            if (capture) begin
                if (queued_data!==ref_data || (qhead && queued_scale!==ref_scale))
                    $fatal(1,"pending SRAM differs from independent packet cycle %0d",cycles);
                want_data=queued_data;
                want_pages[96*{qslot,qpage}+:96]=queued_data;
                if (qhead) begin
                    want_scale=queued_scale;
                    want_scales[16*qslot+:16]=queued_scale;
                    heads=heads+1;
                end
                if (profile) begin
                    activations=activations+1;
                    if (qhead) scale_activations=scale_activations+1;
                end
                retired=retired+1;
            end
            if (have && write_word && w_slot==qslot) same_slot_replace=same_slot_replace+1;
            if (have && rst_n && lock_valid && !locked) reacquired=reacquired+1;
            if (!rst_n) begin
                if (have) aborted=aborted+1;
                have=0;
            end else if (!advance) begin
                stalled=stalled+1;
                if (have) stalled_valid=stalled_valid+1;
                if (write_word) stalled_write=stalled_write+1;
            end else begin
                have=read_word;
                if (have) begin
                    value=rom[{lease,rd_addr}];
                    qslot=lease; qpage=rd_addr[11]; qhead=head;
                    queued_data=value[95:0]; queued_scale=value[111:96];
                    issued=issued+1;
                    if (write_word) concurrent=concurrent+1;
                    if (release_lock) release_read=release_read+1;
                end else if (locked) bubbles=bubbles+1;
            end
            if (lock_valid && !locked && rst_n) lease=lock_slot;
            clk=1; #4;
            if ({rd_data,rd_scale,pages,scales}!=={want_data,want_scale,want_pages,want_scales})
                $fatal(1,"late, lost or wrong response cycle %0d %h != %h",cycles,rd_data,want_data);
            if ({locked,w_fault}!=={ref_locked,4'd0} || ref_fault!==0 || dut.pending!==have)
                $fatal(1,"post-edge control cycle %0d",cycles);
            if (profile) begin
                if ((^{old_pages,old_scales,pages,scales,old_bus,rd_data,rd_scale})===1'bx)
                    $fatal(1,"unknown measured bit");
                page_flips=page_flips+$countones(pages^old_pages);
                scale_flips=scale_flips+$countones(scales^old_scales);
                bus_diff={rd_data,rd_scale}^old_bus;
                bus_flips=bus_flips+$countones(bus_diff);
            end
            cycles=cycles+1;
            clk=0; advance=0; w_valid=0; lock_valid=0; release_lock=0; rd_en=0;
            rd_addr='x; w_data='x; w_scale='x; w_seq='x; w_last='x;
        end
    endtask

    task automatic offer(input reg slot,input integer k);
        begin
            w_slot=slot; w_tile=slot; w_seq=k; w_last=k==4095; w_valid=1;
            {w_scale,w_data}=rom[slot*4096+k];
            if (k%8!=0) w_scale='x;
        end
    endtask
    task automatic acquire(input reg slot);
        begin
            lock_valid=1; lock_slot=slot; lock_tile=slot; tick();
        end
    endtask
    task automatic request(input integer k);
        begin
            rd_addr=k; rd_en=1; advance=1; tick();
        end
    endtask
    task automatic sweep(input reg slot,input reg measure);
        integer i;
        begin
            acquire(slot);
            profile=measure;
            activations=0; scale_activations=0; page_flips=0; scale_flips=0; bus_flips=0;
            for (i=0;i<4096;i=i+1) begin
                seed=seed*1664525+1013904223;
                if (measure && seed[26:24]==0) begin
                    rd_en=1; rd_addr=~i; tick();
                end
                if (measure && seed[22:20]==0) begin
                    advance=1; tick();
                end
                // Fill the other slot on every accepted read.
                if (measure) offer(!slot,i);
                request(i);
            end
            advance=1; release_lock=1; tick();
            if (measure)
                $display("PROFILE %0d %0d %0d %0d %0d %0d",slot,activations,scale_activations,
                         page_flips,scale_flips,bus_flips);
            profile=0;
        end
    endtask

    integer i;
    initial begin
        $readmemh("w.hex",rom);
        tick(); rst_n=1;
        for (i=0;i<8192;i=i+1) begin offer(i/4096,i%4096); tick(); end
        sweep(0,0); sweep(1,0); // initialize every page and scale register
        sweep(0,1); sweep(1,1);
        // Return a group head from slot 0 while slot 1 is already leased.
        // Rewrite the old slot, including the same output address, during
        // a stall. The request to address 2049 is deliberately not a head.
        acquire(0); release_lock=1; request(0);
        rom[0]={rom[0][111:96]^16'h0001,~rom[0][95:0]};
        offer(0,0); acquire(1);
        for (i=1;i<4096;i=i+1) begin offer(0,i); tick(); end
        request(2049); request(2047); request(2048); request(0);
        advance=1; release_lock=1; tick();
        // Repeat the stalled return with bank and page both reversed.
        acquire(1); release_lock=1; request(4088); acquire(0);
        request(1); request(4095); request(0);
        // Cancel a response while stalled and again on a would-be advance.
        rst_n=0; tick(); rst_n=1; advance=1; tick();
        for (i=0;i<4096;i=i+1) begin offer(1,i); tick(); end
        acquire(1); request(2048); rst_n=0; advance=1; tick();
        rst_n=1; advance=1; tick();
        if (issued!=retired+aborted || aborted!=2 || have) $fatal(1,"accounting");
        $display("PASS %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                 cycles,issued,retired,heads,concurrent,stalled,stalled_valid,stalled_write,
                 bubbles,aborted,same_slot_replace,release_read,reacquired);
        $finish;
    end
endmodule
