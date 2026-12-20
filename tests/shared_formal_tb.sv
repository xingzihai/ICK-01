// Standalone full-length reachability test for the SAT monitor's protocol.
// A and W streams use 4096 beats. Each selected sink consumes 16 output rows.
`timescale 1ns/1ps
module shared_formal_tb #(parameter bit RELAY=1);
  reg clk=0, rst_n=0, run=0, allow_read=0;
  always #5 clk<=~clk;
  reg [7:0] members=0, can_take=0, produced=0, last_row=0, sink_ready=0;
  wire a_read,w_read,advance,step,wave_done;
  wire [11:0] a_addr,w_addr,seq_out;
  wire [7:0] valid,take;
  ick_shared_flow #(.N(8),.RELAY(RELAY)) dut(.*);

  reg [31:0] rng=32'h6a50ef12;
  integer stalls=0, blocked=0, total_steps=0, deliveries=0, edges=0;
  integer row[0:7];
  task automatic feed(input integer target, input reg stress);
    integer a,w,s,cycles;
    begin
      a=0; w=0; s=0; cycles=0;
      run=1; produced=0; last_row=0; sink_ready=0;
      while (s<target) begin
        rng={rng[30:0], rng[31]^rng[21]^rng[1]^rng[0]};
        allow_read=!stress || |rng[25:24];
        can_take=stress ? rng[7:0] | rng[15:8] | rng[23:16] : members;
        @(posedge clk);
        if (wave_done || (|valid) || (|take) || cycles>50000) $fatal(1,"bad feed or timeout");
        if (step) begin
          if (s>=w || seq_out!==s[11:0] || (|(members & ~can_take))) $fatal(1,"bad consume");
          s=s+1;
        end else if (s<w) begin
          if (advance || w_read || a_read || seq_out!==s[11:0]) $fatal(1,"bad stall");
          stalls=stalls+1;
        end
        if (w_read) begin
          if (w_addr!==w[11:0] || w>=4096 || (RELAY && w>=a)) $fatal(1,"bad W");
          w=w+1;
        end
        if (a_read) begin
          if (a_addr!==a[11:0] || a>=4096 || !allow_read) $fatal(1,"bad A");
          a=a+1;
        end
        if (w>a || a-w>RELAY || s>w || w-s>1) $fatal(1,"bad occupancy");
        cycles=cycles+1;
        @(negedge clk);
      end
      if (!stress && cycles!=target+1+int'(RELAY)) $fatal(1,"wrong no-stall latency");
      if (target==4096) begin
        if (a!=4096 || w!=4096) $fatal(1,"partial fetch");
        total_steps=total_steps+s;
      end
    end
  endtask

  task automatic drain;
    reg [7:0] done, finishing;
    integer i,cycles;
    begin
      for (i=0;i<8;i=i+1) row[i]=0;
      done=0; cycles=0; allow_read=1; can_take=8'hff;
      // Keep completed senders asserting produced and last_row. A repeated
      // final transfer would be visible to the independent row scoreboard.
      while (done!=members) begin
        produced=8'hff;
        for (i=0;i<8;i=i+1) begin
          last_row[i]=(row[i]>=15);
          sink_ready[i]=(cycles>=i*4) && (i==0 || ((cycles+i)%5!=2));
        end
        @(posedge clk);
        if (cycles>100 || a_read || w_read || step) $fatal(1,"wrapped or timed out");
        if (valid!==(members & ~done) || take!==(members & ~done & sink_ready))
          $fatal(1,"wrong retirement mask");
        if (|(valid & ~sink_ready)) blocked=blocked+1;
        finishing=0;
        for (i=0;i<8;i=i+1) if (take[i]) begin
          row[i]=row[i]+1;
          deliveries=deliveries+1;
          if (row[i]==16) finishing[i]=1;
          if (row[i]>16) $fatal(1,"duplicate row");
        end
        done=done|finishing;
        if (wave_done!==(done==members)) $fatal(1,"wrong barrier");
        if (wave_done) edges=edges+1;
        cycles=cycles+1;
        @(negedge clk);
      end
      produced=0; last_row=0; sink_ready=0;
    end
  endtask

  task automatic abort_wave(input reg reset);
    begin
      run=0; rst_n=!reset;
      @(posedge clk);
      if (a_read || w_read || step || (|valid) || (|take) || wave_done) $fatal(1,"traffic on abort");
      @(negedge clk); rst_n=1;
    end
  endtask

  initial begin
    abort_wave(1);
    members=8'hff;
    feed(11,0); abort_wave(1);
    feed(23,0); abort_wave(0);
    feed(4096,0); drain();
    // No idle cycle between commands of the same membership.
    feed(4096,1); drain();
    abort_wave(0);
    members=8'h81;
    feed(4096,1); drain();
    if (total_steps!=12288 || deliveries!=288 || edges!=3 || stalls==0 || blocked==0)
      $fatal(1,"coverage");
    $display("FLOW %0d %0d %0d %0d %0d %0d",RELAY,total_steps,deliveries,edges,stalls,blocked);
    $finish;
  end
endmodule
