    integer upper[0:7],before_high[0:7];
    for (genvar k=0;k<8;k=k+1) begin: count_high
        time rise=0;
        initial upper[k]=0;
        always @(posedge dut.upper_clk[k]) begin
            if (!clk || $time%10!=5) $fatal(1,"unaligned upper");
            rise=$time; upper[k]=upper[k]+1;
        end
        always @(negedge dut.upper_clk[k])
            if ($time>10 && $time-rise!=5) $fatal(1,"short upper");
    end
    task automatic sample_start;
        for(integer k=0;k<8;k=k+1) before_high[k]=upper[k];
    endtask
    task automatic sample_end(input integer n,pc,ticks);
        integer pulses;
        begin
            pulses=0;
            for(integer k=0;k<8;k=k+1) pulses=pulses+upper[k]-before_high[k];
            if(pulses!=(scan_enable ? ticks*8 : (n<=4 ? 0 : pc))) $fatal(1,"unexpected upper clock");
            $display("HIGH %0d %0d %0d",job,n,pulses);
        end
    endtask
