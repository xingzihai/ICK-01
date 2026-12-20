// RESERVE_ON_REQUEST protects the current address even on a lookup miss.
// Reads and fills of the other slot can still proceed independently.
`timescale 1ns/1ps
module pipe_weight_reserve_tb;
    reg clk=0,rst_n=0,advance=1;
    reg w_valid=0,w_slot=0,w_last=0,w_ok=1;
    reg [31:0] w_epoch=1,w_tile=5;
    reg [11:0] w_seq=0,rd_addr=0;
    reg [95:0] w_data=0;
    reg [15:0] w_scale=16'h3c00;
    reg lock_valid=0,lock_slot=0,release_lock=0,rd_en=0;
    reg [31:0] lock_epoch=1,lock_tile=4;
    wire w_ready,lock_match,locked;
    wire [3:0] w_fault;
    wire [95:0] rd_data;
    wire [15:0] rd_scale;
    ick_pipe_weight_store #(.RESERVE_ON_REQUEST(1)) dut(.*);
    integer cycles=0,blocked=0,granted=0,written=0;
    task automatic tick(input reg ready,hit,next_locked);
        begin
            #4;
            if (w_ready!==ready || lock_match!==hit) $fatal(1,"reservation %0d",cycles);
            if (w_valid && !ready && rst_n) blocked=blocked+1;
            if (w_valid && ready) written=written+1;
            if (lock_valid && hit && !locked) granted=granted+1;
            clk=1; #4;
            if (locked!==next_locked || w_fault!==0) $fatal(1,"lock/fault %0d",cycles);
            clk=0; cycles=cycles+1;
        end
    endtask
    integer k;
    initial begin
        tick(0,0,0);
        rst_n=1; w_valid=1; lock_valid=1;
        // Every blocked beat is reoffered unchanged in the following cycle,
        // with a miss against the other slot. Includes both page boundaries.
        for (k=0;k<4096;k=k+1) begin
            w_seq=k[11:0]; w_data={8{k[11:0]}}; w_last=(k==4095);
            lock_slot=0; tick(0,0,0);
            lock_slot=1; tick(1,0,0);
        end
        // A mismatch must defer the same-slot rewrite without invalidating
        // its old tag. The matching retry locks it and blocks the write.
        lock_slot=0; w_seq=0; w_data='1; w_last=0;
        tick(0,0,0);
        lock_tile=5; tick(0,1,1);
        lock_valid=0; rd_en=1; rd_addr=4095; tick(0,1,1);
        rd_en=0; release_lock=1; tick(0,1,0);
        if (rd_data!=='1) $fatal(1,"held 4095");
        // Concurrent grant and first opposite-slot write. While locked, a
        // second attempted lease cannot displace the reader; it reserves its
        // requested write this cycle even when acquisition is impossible.
        release_lock=0; lock_valid=1; w_slot=1; tick(1,1,1);
        lock_slot=1; w_seq=1; rd_en=1; rd_addr=16; tick(0,0,1);
        lock_valid=0; rd_en=0; tick(1,0,1);
        if (rd_data!=={8{12'd16}} || rd_scale!==16'h3c00) $fatal(1,"wrong slot response");
        rst_n=0; tick(0,0,0);
        $display("RESERVE %0d %0d %0d %0d",cycles,blocked,written,granted);
        $finish;
    end
endmodule
