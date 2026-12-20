`timescale 1ns/1ps
module tile_tb;
  reg clk=0, rst_n=0, cfg_begin=0, cfg_valid=0, cfg_end=0, cfg_ok=0;
  reg swap_req=0, run_req=0, act_valid=0, out_ready=0;
  reg [6:0] cfg_count=0;
  integer load_index=0;
  wire [527:0] cfg_data;
  `ifdef W6
  reg [783:0] compact [0:63];
  wire [527:0] lo,hi;
  w6_expand expand(compact[load_index>>1],lo,hi);
  assign cfg_data = load_index[0] ? hi : lo;
  `else
  reg [527:0] weights [0:127];
  assign cfg_data = weights[load_index];
  `endif
  reg [511:0] acts=0;
  wire cfg_ready, loading, cfg_error, swap_ready, run_ready, busy, act_ready;
  wire [31:0] epoch;
  wire [127:0] partials;
  wire [15:0] scale_out;
  wire [5:0] out_index;
  wire out_last,out_valid;
  ick_tile dut(.*);
  reg [511:0] inputs [0:1023];
  integer f, stalls=0, overlap=0, cycles=0;
  reg held=0;
  reg [182:0] snapshot;
  always #5 clk=~clk;
  always @(posedge clk) begin
    cycles=cycles+1;
    if (cycles>12000) $fatal(1,"timeout");
    if (rst_n) begin
      if (held && (!out_valid || {epoch,out_index,out_last,scale_out,partials}!==snapshot))
        $fatal(1,"data changed under backpressure");
      if (busy && swap_ready) $fatal(1,"swap while busy");
      if (cfg_ready && cfg_valid && busy) overlap=overlap+1;
      held=out_valid && !out_ready;
      if (held) begin
        snapshot={epoch,out_index,out_last,scale_out,partials};
        stalls=stalls+1;
      end
      if (out_valid && out_ready)
        $fdisplay(f,"%d %d %d %h %h",epoch,out_index,out_last,scale_out,partials);
    end else held=0;
  end

  task automatic upload(input integer base, count, send_n, input reg good);
    integer i;
    begin
      cfg_count=count; cfg_begin=1;
      @(negedge clk); cfg_begin=0;
      if (!loading || swap_ready) $fatal(1,"bad load start");
      for(i=0;i<send_n;i=i+1) begin
        cfg_valid=1; load_index=base+i;
        @(posedge clk);
        if (!cfg_ready) $fatal(1,"unexpected loader stall");
        @(negedge clk);
      end
      cfg_valid=0; cfg_end=1; cfg_ok=good;
      @(negedge clk); cfg_end=0; cfg_ok=0;
      if (loading || (cfg_error !== (!good || count!=send_n))) $fatal(1,"bad seal");
    end
  endtask

  task automatic flip(input integer expected);
    begin
      if (!swap_ready) $fatal(1,"not ready to flip");
      swap_req=1;
      @(negedge clk); swap_req=0; #1;
      if (epoch!==expected) $fatal(1,"wrong epoch");
    end
  endtask

  task automatic execute(input integer base, n);
    integer i, step;
    begin
      if (!run_ready) $fatal(1,"unable to issue");
      run_req=1;
      @(negedge clk); run_req=0;
      i=0; step=0;
      while (busy) begin
        if (!act_valid && i<n*8 && step%9!=2) begin
          act_valid=1;
          acts=inputs[base+i];
        end
        out_ready=(step%7>=2) && !(out_last && step%13<5);
        @(posedge clk);
        if (act_valid && act_ready) begin
          i=i+1;
          @(negedge clk); act_valid=0;
        end else @(negedge clk);
        step=step+1;
      end
      if (i!=n*8) $fatal(1,"incorrect consumption");
      out_ready=0;
    end
  endtask

  initial begin
    `ifdef W6
    $readmemh("weights.hex",compact);
    `else
    $readmemh("weights.hex",weights);
    `endif
    $readmemh("activations.hex",inputs);
    f=$fopen("observed.txt","w");
    if (f==0) $fatal(1,"cannot open log");
    repeat (2) @(negedge clk);
    rst_n=1;
    @(negedge clk);
    if (run_ready || swap_ready || busy) $fatal(1,"reset");
    cfg_begin=1; cfg_count=65;
    @(negedge clk); cfg_begin=0;
    if (!cfg_error || loading) $fatal(1,"accepted oversize");
    upload(0,32,32,1);
    flip(1);
    fork
      execute(0,32);
      begin
        repeat (5) @(negedge clk);
        upload(64,64,64,1);
        if (!busy || swap_ready) $fatal(1,"bad concurrent staging");
        // Hold a swap request while A is computing. Only accept after retirement.
        swap_req=1;
        while (!swap_ready) @(negedge clk);
        @(negedge clk); swap_req=0; #1;
      end
    join
    if (epoch!==2) $fatal(1,"deferred switch failed");
    execute(512,64);
    flip(3);
    execute(0,32);
    upload(64,64,63,1);
    if (swap_ready || !cfg_error) $fatal(1,"accepted truncated image");
    upload(64,64,64,0);
    if (swap_ready || !cfg_error) $fatal(1,"accepted rejected image");
    execute(0,32);
    upload(64,1,1,1);
    flip(4);
    execute(512,1);
    // Abort a partially consumed group. Neither slot should be valid afterwards.
    run_req=1;
    @(negedge clk); run_req=0; act_valid=1;
    repeat (3) @(negedge clk);
    rst_n=0; act_valid=0;
    @(negedge clk); rst_n=1;
    @(negedge clk);
    if (busy || run_ready || swap_ready || out_valid || epoch!==0 || !stalls || overlap!=64)
      $fatal(1,"post-reset check or coverage failed");
    $fclose(f);
    $display("PASS tile cycles=%0d stalls=%0d writes_during_run=%0d",cycles,stalls,overlap);
    $finish;
  end
endmodule
