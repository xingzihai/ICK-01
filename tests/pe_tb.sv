// Shared protocol bench. One matrix = 16 rows x 32 groups x 8 accepted beats.
// All four requests share every 16-coefficient beat. Scale sampled on first beat.
`timescale 1ns/1ps
module pe_tb;
  reg clk=0, rst_n=0, in_valid=0, out_ready=0, reuse=0;
  reg [95:0] weights=0;
  reg [511:0] acts=0;
  reg [15:0] scale_in=0;
  wire in_ready, out_valid;
  wire [127:0] partials;
  wire [15:0] scale_out;
  wire need_acts;
  `DUT dut(.*);
  reg [623:0] vectors [0:16383];
  reg [143:0] baseline [0:2047];
  reg [143:0] held_data;
  reg held=0;
  integer logf;
  reg [31:0] rng=32'h3a12ba35;
  reg [15:0] sink_rng=16'hc41d;
  always #5 clk=~clk;
  always @(posedge clk) begin
    if (rst_n) begin
      if (held && (out_valid!==1'b1 || {scale_out,partials}!==held_data))
        $fatal(1,"unstable output under stall");
      held = out_valid && !out_ready;
      if (held) held_data={scale_out,partials};
      if ((out_valid!==0 && out_valid!==1) || (in_ready!==0 && in_ready!==1))
        $fatal(1,"unknown handshake");
    end else held=0;
  end

  task automatic reset_unit;
    begin
      rst_n=0;
      in_valid=0;
      out_ready=0;
      repeat (2) @(negedge clk);
      rst_n=1;
      @(negedge clk);
      if (out_valid!==0) $fatal(1,"reset did not clear output");
      `ifdef RESIDENT
        reuse=1;
        in_valid=1;
        @(posedge clk);
        if(in_ready!==0) $fatal(1,"cold reuse accepted");
        @(negedge clk);
        reuse=0;
        in_valid=0;
      `endif
    end
  endtask

  // Abort a full output queue and require all data to be discarded.
  task automatic interrupt_output;
    integer sent, age;
    begin
      sent=0; age=0; out_ready=0;
      while (!out_valid) begin
        in_valid=sent<8;
        {scale_in,acts,weights}=vectors[sent];
        @(posedge clk);
        if (in_valid && in_ready) sent=sent+1;
        @(negedge clk);
        age=age+1;
        if (age>100) $fatal(1,"stalled output never arrived");
      end
      in_valid=0;
      repeat (3) @(negedge clk);
      if (!out_valid || sent!=8) $fatal(1,"invalid blocked packet");
      reset_unit();
    end
  endtask

  task automatic matrix(input integer pass);
    integer sent, seen, clocks, stalls, accepted, first, last, loads, idx;
    reg stress;
    begin
      sent=0; seen=0; clocks=0; stalls=0; first=-1; last=-1; loads=0;
      stress = pass>=2;
      `ifdef RESIDENT
      reuse = pass[0];
      `endif
      while (seen<512) begin
        rng={rng[30:0],rng[31]^rng[21]^rng[1]^rng[0]};
        if (!in_valid && sent<4096 && (!stress || rng[3:2]!=0)) begin
          idx=sent;
          `ifdef ACT_REPLAY
            // Group-major stream: keep a 128-column tile for 16 rows.
            idx=((sent/8)%16)*256+(sent/128)*8+(sent%8);
          `endif
          {scale_in,acts,weights}=vectors[4096*pass+idx];
          `ifdef ACT_REPLAY
            if ((sent/8)%16!=0) acts='x;
          `endif
          if (reuse) begin weights='x; scale_in='x; end
          in_valid=1;
        end
        sink_rng={sink_rng[14:0],sink_rng[15]^sink_rng[13]^sink_rng[12]^sink_rng[10]};
        out_ready = !stress || sink_rng[1:0]!=0;
        @(posedge clk);
        accepted = in_valid && in_ready;
        `ifdef ACT_REPLAY
          if (accepted && need_acts!==((sent/8)%16==0)) $fatal(1,"bad activation request");
          if (accepted && need_acts) loads=loads+1;
        `else
          if (accepted) loads=loads+1;
        `endif
        if (out_valid && !out_ready) stalls=stalls+1;
        if (out_valid && out_ready) begin
          if (sent<(seen+1)*8) $fatal(1,"premature output");
          if (seen==0) first=clocks;
          last=clocks;
          baseline[512*pass+seen]={scale_out,partials};
          $fdisplay(logf,"%0d %0d %h %h",pass,seen,scale_out,partials);
          seen=seen+1;
        end
        if (accepted) sent=sent+1;
        clocks=clocks+1;
        if (clocks>120000) $fatal(1,"timeout");
        @(negedge clk);
        if (accepted) in_valid=0;
      end
      if(sent!=4096 || (stress && stalls==0)) $fatal(1,"insufficient coverage");
      $display("MATRIX %0d %0d %0d %0d %0d %0d",pass,clocks,first,last,stalls,loads);
      out_ready=1;
      repeat (4) begin
        @(posedge clk);
        if (out_valid) $fatal(1,"extra output");
        @(negedge clk);
      end
    end
  endtask

  `ifdef RESIDENT
    // Load, replay, replace and replay with no bubble at matrix boundaries.
    task automatic continuous_replay;
      integer idx, seen, age;
      begin
        reset_unit();
        out_ready=1; seen=0; age=0; idx=0;
        while (seen<2048) begin
          in_valid=idx<16384;
          if (in_valid) begin
            reuse=idx[12];
            {scale_in,acts,weights}=vectors[idx];
            if (reuse) begin weights='x; scale_in='x; end
          end
          @(posedge clk);
          if (in_valid && !in_ready) $fatal(1,"bubble at input %0d",idx);
          if (in_valid) idx=idx+1;
          if (out_valid) begin
            if ({scale_out,partials}!==baseline[seen]) $fatal(1,"boundary mismatch %0d",seen);
            seen=seen+1;
          end
          age=age+1;
          if (age>16400) $fatal(1,"replay timeout");
          @(negedge clk);
        end
        if (idx!=16384) $fatal(1,"replay ended early");
        // A stray write during a new replay must never be accepted.
        in_valid=1; reuse=1;
        @(posedge clk);
        if (!in_ready) $fatal(1,"hot replay refused");
        @(negedge clk);
        reuse=0;
        @(posedge clk);
        if (in_ready) $fatal(1,"mid-replay mode switch accepted");
        @(negedge clk);
        reset_unit();
      end
    endtask
  `endif

  integer n;
  initial begin
    $readmemh("vectors.hex",vectors);
    logf=$fopen("observed.txt","w");
    if (logf==0) $fatal(1,"cannot open results");
    reset_unit();
    // Interrupt a half-written group. Any stale data will affect pass 0.
    in_valid=1;
    weights={16{6'b100000}};
    acts={64{8'h80}};
    repeat (3) @(negedge clk);
    reset_unit();
    interrupt_output();
    for(n=0;n<4;n=n+1) matrix(n);
    `ifdef RESIDENT
      continuous_replay();
    `endif
    reset_unit();
    $fclose(logf);
    $finish;
  end
endmodule
