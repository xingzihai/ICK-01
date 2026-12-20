`timescale 1ns/1ps
module multicast_tb;
  reg clk=0,rst_n=0;
  always #5 clk=~clk;
  reg s_valid=0;
  wire s_ready;
  reg [31:0] s_dest=0,s_slot=0,s_epoch=0,s_tile=0;
  reg [11:0] s_seq=0;
  reg s_last=0,s_ok=1;
  reg [95:0] s_data=0;
  reg [15:0] s_scale=0;
  wire [1:0] m_group;
  wire [7:0] m_valid,m_slot;
  wire [7:0] m_ready;
  wire [31:0] m_epoch,m_tile;
  wire [11:0] m_seq;
  wire m_last,m_ok;
  wire [95:0] m_data;
  wire [15:0] m_scale;
  wire busy,fault;
  ick_weight_multicast dut(.*);

  reg [7:0] enable=0;
  reg lock_valid=0,rd_en=0,release_lock=0;
  reg [11:0] rd_addr=0;
  wire [31:0] rdy,hit,locked;
  wire [95:0] data [0:31];
  wire [15:0] scale [0:31];
  wire [3:0] err [0:31];
  assign m_ready=rdy[{m_group,3'd0}+:8] & enable;
  genvar c;
  generate for (c=0;c<32;c=c+1) begin: cluster
    wire take=m_group==c[4:3] && m_valid[c%8] && enable[c%8];
    ick_weight_store store(.clk(clk),.rst_n(rst_n),
      .w_valid(take),.w_ready(rdy[c]),.w_slot(m_slot[c%8]),
      .w_epoch(m_epoch),.w_tile(m_tile),.w_seq(m_seq),
      .w_last(m_last),.w_ok(m_ok),.w_data(m_data),.w_scale(m_scale),.w_fault(err[c]),
      .lock_valid(lock_valid && s_dest[c]),.lock_slot(s_slot[c]),
      .lock_epoch(s_epoch),.lock_tile(s_tile),.lock_match(hit[c]),.locked(locked[c]),
      .release_lock(release_lock),.rd_en(rd_en && s_dest[c]),.rd_addr(rd_addr),
      .rd_data(data[c]),.rd_scale(scale[c]));
  end endgenerate

  function automatic [95:0] payload(input integer j);
    payload={s_tile,j,(j^32'h73965cab)+s_epoch};
  endfunction
  function automatic [15:0] head_scale(input integer j);
    head_scale={7'h32,j[11:3]};
  endfunction
  task automatic reset;
    begin
      rst_n=0; s_valid=0; enable=0; rd_en=0; release_lock=0; lock_valid=0;
      repeat(2) @(negedge clk);
      if (busy || fault || s_ready || m_valid!=0 || hit!=0 || locked!=0) $fatal(1,"reset");
      rst_n=1;
    end
  endtask

  reg [31:0] rng=32'h9504704e;
  task automatic fanout(input [31:0] mask,input [31:0] slots,input reg stress,input integer trace);
    integer sent,cycles,acks,j,k,stalls,readback;
    reg [7:0] blocked;
    reg [199:0] held;
    begin
      reset();
      s_dest=mask; s_slot=slots; s_epoch=trace; s_tile=trace+100;
      sent=0; cycles=0; acks=0; stalls=0; blocked=0;
      while (sent<4096 || busy) begin
        rng={rng[30:0],rng[31]^rng[21]^rng[1]^rng[0]};
        enable=stress ? (rng[7:0]|rng[15:8]|rng[23:16]) : 8'hff;
        if (!s_valid) s_valid=(sent<4096) && (!stress || rng[27:26]!=0);
        s_seq=sent[11:0]; s_last=(sent==4095);
        s_data=payload(sent); s_scale=head_scale(sent);
        @(posedge clk);
        if (fault || cycles>80000) $fatal(1,"route failed");
        if (blocked!=0 && ((blocked&m_valid)!=blocked ||
            held!=={m_group,m_slot,m_epoch,m_tile,m_seq,m_last,m_ok,m_data,m_scale}))
          $fatal(1,"blocked output moved");
        blocked=m_valid & ~m_ready;
        held={m_group,m_slot,m_epoch,m_tile,m_seq,m_last,m_ok,m_data,m_scale};
        if (blocked!=0) stalls=stalls+1;
        for (j=0;j<8;j=j+1)
          if (m_valid[j] && m_ready[j]) acks=acks+1;
        for (j=0;j<32;j=j+1)
          if (err[j]!==0) $fatal(1,"store %d fault %d",j,err[j]);
        cycles=cycles+1;
        if (s_valid && s_ready) begin
          sent=sent+1;
          @(negedge clk); s_valid=0;
        end else @(negedge clk);
      end
      if (hit!==mask || (!stress && cycles!=16385)) $fatal(1,"late/missing publication");
      lock_valid=1;
      @(negedge clk); lock_valid=0;
      if (locked!==mask) $fatal(1,"locks");
      rd_en=1; readback=0;
      for (k=0;k<4096;k=k+1) begin
        rd_addr=k[11:0];
        @(negedge clk);
        for (j=0;j<32;j=j+1) if (mask[j]) begin
          if (data[j]!==payload(k) || scale[j]!==head_scale(k)) $fatal(1,"readback %d %d",k,j);
          readback=readback+1;
        end
      end
      if (acks!=readback) $fatal(1,"lost or duplicated copy");
      rd_en=0; release_lock=1;
      @(negedge clk); release_lock=0;
      $display("FANOUT %0d %0d %0d %0d %0d %0d",trace,sent,cycles,acks,readback,stalls);
    end
  endtask

  initial begin
    fanout(32'hffffffff,32'h3ca5feed,0,0);
    fanout(32'hffffffff,32'h8d17a2fc,1,1);
    fanout(32'h95000300,32'h223366aa,1,2);
    reset();
    s_valid=1; s_dest='1; s_seq=0; s_last=0; enable=0;
    @(negedge clk);
    if (!busy || m_valid!=8'hff || s_ready) $fatal(1,"blocked");
    reset();
    s_valid=1; s_dest=0;
    @(negedge clk);
    if (busy || !fault || s_ready || m_valid!=0) $fatal(1,"empty route");
    reset();
    $display("RESET_OK");
    $finish;
  end
endmodule
