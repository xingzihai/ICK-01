`timescale 1ns/1ps
module array_tb;
  reg clk=0,rst_n=0;
  always #5 clk=~clk;
  reg w_valid=0, w_slot=0, w_last=0,w_ok=1;
  reg [31:0] w_epoch=0,w_tile=0;
  reg [11:0] w_seq=0;
  reg [95:0] w_data=0;
  reg [15:0] w_scale=0;
  wire w_ready;
  wire [3:0] w_fault;
  reg a_valid=0, a_last=0, a_ok=1;
  reg [31:0] a_epoch=0, a_window=0;
  reg [5:0] a_count=0;
  reg [9:0] a_seq=0;
  reg [1023:0] a_data=0;
  reg [255:0] a_scale=0;
  wire a_ready;
  wire [3:0] a_fault;
  reg cmd_valid=0, cmd_slot=0;
  reg [31:0] cmd_epoch=0,cmd_tile=0,cmd_window=0;
  reg [5:0] cmd_count=0;
  wire cmd_ready,busy;
  wire [7:0] fault;
  reg out_ready=0;
  wire out_valid,out_last;
  wire [31:0] out_epoch,out_tile,out_window;
  wire [1:0] out_wave;
  wire [3:0] out_row;
  wire [7:0] out_mask;
  wire [255:0] out_data;
  ick_array dut(.*);
  localparam [31:0] EPOCH=32'hc001a1e0;
  reg [111:0] wp [0:16383];
  reg [1279:0] ap [0:4095];
  reg [255:0] yp [0:255];
  reg [31:0] rng=32'h53fa62bc;
  integer logf, job=0;
  function automatic [31:0] key_w(input integer b);
    key_w={15'd7,b[1],14'd0,b[1:0]};
  endfunction
  function automatic [31:0] key_a(input integer b, input integer offset);
    key_a={15'd7,b[1],14'd0,offset[1:0]};
  endfunction

  task automatic reset;
    begin
      rst_n=0; w_valid=0; a_valid=0; cmd_valid=0; out_ready=0;
      repeat(2) @(negedge clk);
      rst_n=1;
      @(negedge clk);
      if (fault!==0 || a_fault!==0 || w_fault!==0 || busy!==0 || out_valid!==0)
        $fatal(1,"bad reset");
    end
  endtask
  task automatic drive_w(input integer b, input integer k);
    begin
      w_valid=1; w_slot=b[0]; w_tile=key_w(b); w_seq=k[11:0];
      w_epoch=EPOCH; w_last=(k==4095); w_ok=1;
      {w_scale,w_data}=wp[4096*b+k];
      if (k%8!=0) w_scale='x;
    end
  endtask
  task automatic drive_a(input integer b,input integer n,input integer offset,input integer k);
    integer t;
    begin
      a_valid=1; a_count=n[5:0]; a_seq=k[9:0]; a_window=key_a(b,offset);
      a_epoch=EPOCH; a_last=(k==((n+7)/8)*256-1); a_ok=1;
      {a_scale,a_data}=ap[1024*b+offset*256+k];
      for(t=0;t<8;t=t+1) if ((k/256)*8+t>=n) begin
          a_scale[32*t+:32]=32'h7fc00000;
          a_data[128*t+:128]='x;
      end
      if (k%8!=0) a_scale='x;
    end
  endtask
  task automatic load(input integer b,input integer n,input integer offset,
                      input reg want_w,input reg want_a);
    integer ticks,k,na;
    begin
      na=want_a ? ((n+7)/8)*256 : 0;
      ticks=want_w ? 4096 : na;
      for (k=0;k<ticks;k=k+1) begin
        if (want_w) drive_w(b,k);
        if (k<na) drive_a(b,n,offset,k); else a_valid=0;
        @(posedge clk);
        if ((a_valid && a_ready!==1) || (w_valid && w_ready!==1) ||
             out_valid!==0 || busy!==0 || fault!==0 || w_fault!==0 || a_fault!==0)
          $fatal(1,"fill blocked b=%d k=%d",b,k);
        @(negedge clk);
      end
      w_valid=0; a_valid=0;
      $display("FILL %0d %0d %0d %0d",job,ticks,want_w ? 4096 : 0,na);
    end
  endtask
  task automatic command(input integer b,input integer n,input integer offset);
    begin
      cmd_valid=1; cmd_slot=b[0]; cmd_epoch=EPOCH;
      cmd_tile=key_w(b); cmd_window=key_a(b,offset); cmd_count=n[5:0];
    end
  endtask

  task automatic execute(input integer b,input integer n,input integer offset,
                         input integer preload,input reg stress,input reg bad_prefetch);
    integer ticks,seen,stalls,issued,sent,rows,ix,j,first,wi,reads;
    reg [7:0] mask;
    reg [255:0] target;
    reg hold;
    reg [366:0] blocked;
    begin
      ticks=1; seen=0; stalls=0; issued=0; sent=0; reads=0;
      rows=((n+7)/8)*16; hold=0; first=-1; wi=0;
      command(b,n,offset);
      @(posedge clk);
      if (cmd_ready!==1 || out_valid!==0) $fatal(1,"command unavailable %0d",job);
      @(negedge clk);
      cmd_valid=0;
      while(seen<rows) begin
        rng={rng[30:0],rng[31]^rng[21]^rng[1]^rng[0]};
        if (preload>=0 && wi<4096 && (!stress || rng[1:0]!=0)) begin
          drive_w(preload,wi);
          if (bad_prefetch && wi==4095) w_ok=0;
        end else w_valid=0;
        out_ready=!stress || (rng[16:15]!=0 && (seen!=0 || stalls>=11));
        @(posedge clk);
        if (busy!==1 || fault!==0 || a_fault!==0 || cmd_ready!==0 || a_ready!==0)
          $fatal(1,"job=%d cycle=%d busy=%b error=%h/%h",job,ticks,busy,fault,a_fault);
        if (w_fault!==0 && !(bad_prefetch && w_fault==7) && !(job==19 && w_fault==7)) $fatal(1,"w_fault=%d",w_fault);
        if (w_valid) begin
          if (w_ready!==1) $fatal(1,"spare fill rejected");
          wi=wi+1;
        end
`ifndef GATE
        if (dut.issue) begin
          if (dut.fetch[11:0]!==issued[11:0] || !dut.locked) $fatal(1,"RAM issue sequence");
          issued=issued+1;
          if (dut.fetch[2:0]==0) reads=reads+1;
        end
        if (dut.step) begin
          if (dut.seq_q!==sent[11:0]) $fatal(1,"lane order");
          sent=sent+1;
        end
`endif
        if (hold && (!out_valid || blocked!=={out_epoch,out_tile,out_window,out_wave,out_row,
                                                 out_mask,out_last,out_data}))
          $fatal(1,"lost blocked output");
        hold=out_valid && !out_ready;
        if (hold) begin
          blocked={out_epoch,out_tile,out_window,out_wave,out_row,out_mask,out_last,out_data};
          stalls=stalls+1;
        end
        if (out_valid) begin
          ix=seen/16;
          mask=0;
          target=yp[b*64+offset*16+seen];
          for (j=0;j<8;j=j+1) begin
            mask[j]=(ix*8+j)<n;
            if (!mask[j]) target[32*j+:32]=0;
          end
          if (out_wave!==ix[1:0] || out_row!==seen[3:0] || out_epoch!==EPOCH ||
              out_tile!==key_w(b) || out_window!==key_a(b,offset) || out_mask!==mask ||
              out_last!==(seen==rows-1) || out_data!==target)
            $fatal(1,"bad result job=%0d wave=%0d row=%0d got %h expected %h",job,ix,seen%16,out_data,target);
          if (out_ready) begin
            if (seen==0) first=ticks;
            $fdisplay(logf,"%0d %0d %h %h",job,seen,out_mask,out_data);
            seen=seen+1;
          end
        end
        ticks=ticks+1;
        if (ticks>25000) $fatal(1,"timeout");
        @(negedge clk);
      end
      out_ready=0; w_valid=0;
`ifdef GATE
      // The mapped design exposes only the public protocol. No internal read count.
      issued=-1;
`else
      if (issued!=rows*256 || sent!=issued || reads!=issued/8 || dut.locked!==0)
          $fatal(1,"internal issue count");
`endif
      if (busy!==0 ||
          ticks!=1+4122*(rows/16)+stalls || (preload>=0 && wi!=4096) ||
          (bad_prefetch && w_fault!=7)) $fatal(1,"bad accounting job %0d",job);
      $display("JOB %0d %0d %0d %0d %0d %0d %0d %0d %0d",job,b,n,offset,ticks,first,stalls,wi,issued);
      job=job+1;
    end
  endtask

  task automatic reject(input integer code);
    begin
      @(posedge clk);
      if (!cmd_ready) $fatal(1,"missing command handshake");
      @(negedge clk);
      cmd_valid=0;
      repeat(8) begin
        @(posedge clk);
        if (fault!==code[7:0] || busy || cmd_ready || out_valid) $fatal(1,"bad reject");
      end
      @(negedge clk);
      $display("REJECT %0d",code);
    end
  endtask
  task automatic bad_activation(input integer code);
    integer k;
    begin
      reset();
      for (k=0;k<256;k=k+1) begin
        drive_a(0,8,0,k);
        if (code==2 && k==0) a_count=33;
        if (code==1 && k==255) a_seq=254;
        if (code==3 && k==255) a_last=0;
        if (code==4 && k==255) a_window=a_window+1;
        if (code==5 && k==248) a_scale[255:224]=32'h7f800000;
        if (code==6 && k==255) a_ok=0;
        @(negedge clk);
        if (a_fault!=0) k=256;
      end
      a_valid=0;
      repeat (8) begin
        @(posedge clk);
        if (a_fault!==code[3:0] || cmd_ready || a_ready || out_valid || busy) $fatal(1,"bad A fault");
      end
      @(negedge clk);
      $display("AFAULT %0d",code);
    end
  endtask
  // A finite scale overflows only the upper engine, only on wave 1.
  // Wave 0 was delivered, but no completion marker may escape.
  task automatic late_failure;
    integer ticks,seen;
    reg [111:0] old_w;
    reg [1279:0] old_a;
    begin
      reset();
      old_w=wp[0]; old_a=ap[256];
      wp[0]={16'h3c00,{16{6'd1}}};
      ap[256][128*7+:128]={16{8'd127}};
      ap[256][1024+32*7+:32]=32'h7f7fffff;
      load(0,16,0,1,1);
      wp[0]=old_w; ap[256]=old_a;
      command(0,16,0);
      @(negedge clk); cmd_valid=0; out_ready=1;
      seen=0;
      for (ticks=0;ticks<8400;ticks=ticks+1) begin
        @(posedge clk);
        if (out_last || (out_valid && (out_wave!==0 || out_row!==seen[3:0])))
          $fatal(1,"late failure leaked");
        if (out_valid) seen=seen+1;
      end
      if (seen!=16 || fault!==8'h26 || busy || out_valid || cmd_ready)
        $fatal(1,"wrong fault on wave 1, seen=%d fault=%h",seen,fault);
      $display("ABORT 26 16");
      @(negedge clk);
    end
  endtask
  integer k;
  initial begin
    $readmemh("weights.hex",wp);
    $readmemh("activations.hex",ap);
    $readmemh("expected.hex",yp);
    logf=$fopen("observed.txt","w");
    if (logf==0) $fatal(1,"missing log");
    reset();
`ifdef SHORT
    load(0,9,0,1,1);
    execute(0,9,0,1,0,0);
    execute(1,9,0,-1,1,0);
`else
    // Timed main trace: two activation windows, four W tiles, 32 tokens each.
    load(0,32,0,1,1);
    execute(0,32,0,1,0,0);
    execute(1,32,0,2,0,0);
    load(2,32,0,0,1);
    execute(2,32,0,3,0,0);
    execute(3,32,0,-1,0,0);
    // Read the same two slots in reverse order without further DMA.
    execute(3,32,0,-1,1,0);
    execute(2,32,0,-1,1,0);
    // Same main trace without overlapping weight transfers.
    reset();
    for (k=0;k<4;k=k+1) begin
      load(k,32,0,1,k%2==0);
      execute(k,32,0,-1,0,0);
    end
    // A smaller window can sweep one tile in four independent commands.
    for (k=0;k<4;k=k+1) begin
      load(3,8,k,0,1);
      execute(3,8,k,-1,0,0);
    end
    load(2,1,0,0,1); execute(2,1,0,-1,1,0);
    load(2,4,0,0,1); execute(2,4,0,-1,0,0);
    load(2,9,0,0,1); execute(2,9,0,-1,1,0);
    load(2,16,0,0,1); execute(2,16,0,-1,0,0);
    load(2,31,0,0,1); execute(2,31,0,3,1,1);
    // Bad spare verification may not invalidate or corrupt the live slot.
    execute(2,31,0,-1,0,0);
    command(3,31,0); reject(1);
    reset(); command(0,32,0); reject(1);
    begin : load_after_reset
      reset(); load(0,8,0,1,1); command(0,8,0); cmd_epoch=EPOCH+1; reject(1);
      reset(); load(0,8,0,1,1); command(0,7,0); reject(2);
      reset(); load(0,8,0,1,1); command(0,8,1); reject(2);
      reset(); load(0,8,0,1,0); load(2,8,0,0,1);
      command(0,8,0); cmd_window=key_a(2,0); reject(3);
    end
    for (k=1;k<=6;k=k+1) bad_activation(k);
    late_failure();
    reset(); load(0,8,0,1,1); command(0,8,0);
    @(negedge clk); cmd_valid=0;
    repeat(120) @(negedge clk);
    if (!busy || !dut.locked) $fatal(1,"reset not in active wave");
    reset(); command(0,8,0); reject(1);
    reset(); load(0,8,0,1,1); execute(0,8,0,-1,0,0);
`endif
    $fclose(logf);
    $finish;
  end
endmodule
