`timescale 1ns/1ps
module silicon_bank_tb;
  reg clk = 0, rst_n = 0, valid = 0, write = 0;
  reg [7:0] addr = 0;
  reg [63:0] wdata = 0, wmask = 0;
  wire rvalid;
  wire [63:0] rdata;
  ick_silicon_bank dut(.clk(clk), .rst_n(rst_n), .valid(valid), .write(write),
    .addr(addr), .wdata(wdata), .wmask(wmask), .rvalid(rvalid), .rdata(rdata));

  reg [63:0] mem[0:255];
  reg active, writing, returning;
  reg [7:0] index;
  reg [63:0] payload, mask, expected;
  integer cycles = 0, reads = 0, writes = 0;
  task automatic step(input reg reset_n, input reg en, input reg wr,
                      input reg [7:0] a, input reg [63:0] d, input reg [63:0] m);
    begin
      rst_n = reset_n; valid = en; write = wr; addr = a; wdata = d; wmask = m;
      #3; clk = 1;
      #1;
      if (rvalid !== (reset_n && returning))
        $fatal(1,"valid mismatch at cycle %0d",cycles);
      if (rvalid) begin
        if ((^expected === 1'bx) || rdata !== expected)
          $fatal(1,"cycle %0d expected %h got %h", cycles, expected, rdata);
        reads = reads + 1;
      end
      returning = reset_n && active && !writing;
      if (returning) expected = mem[index];
      if (reset_n && active && writing) begin
        mem[index] = (mem[index] & ~mask) | (payload & mask);
        writes = writes + 1;
      end
      active = reset_n && en; writing = wr;
      index = a; payload = d; mask = m;
      #2; clk = 0;
      cycles = cycles + 1;
    end
  endtask

  integer i;
  reg [63:0] state = 64'h58c0_2ea6_db17_391d;
  reg [63:0] profile;
  task automatic traffic(input integer n);
    begin
      state = state ^ (state << 13);
      state = state ^ (state >> 7);
      state = state ^ (state << 17);
      step(1,profile != "idle",profile == "write",profile == "idle" ? 0 : n,
           profile == "write" ? state : 64'b0,'1);
    end
  endtask
  initial begin
    #1;
    step(0,1,1,0,0,'1);
    step(0,0,0,0,0,0);
    if ($value$plusargs("PROFILE=%s",profile)) begin
      if (profile != "read" && profile != "write" && profile != "idle")
        $fatal(1,"invalid profile");
      for (i=0;i<256;i=i+1) begin
        state = state ^ (state << 13);
        state = state ^ (state >> 7);
        state = state ^ (state << 17);
        step(1,1,1,i,state,'1);
      end
      for (i=0;i<4;i=i+1) step(1,1,0,i,0,'1);
      for (i=252;i<256;i=i+1) traffic(i);
      #1;
      $dumpfile("activity.vcd");
      $dumpvars(0,dut);
      for (i=0;i<256;i=i+1) traffic(i);
      $display("PROFILE_OK %s",profile);
      $finish;
    end
    for (i=0;i<256;i=i+1)
      step(1,1,1,i,64'h01ff_0200_4080_807f ^ (64'h0101_0101_0101_0101*i),'1);
    for (i=255;i>=0;i=i-1) step(1,1,0,i,0,0);
    for (i=0;i<64;i=i+1) begin
      step(1,1,1,i,~mem[i],64'b1<<i);
      step(1,1,0,i,0,0);
    end
    step(1,1,1,7,0,0);
    step(1,1,0,7,0,0);
    step(1,1,1,7,~mem[7],'1);
    step(0,1,1,7,~mem[7],'1);
    step(1,1,0,7,0,0);
    for (i=0;i<2048;i=i+1) begin
      state = state ^ (state << 13);
      state = state ^ (state >> 7);
      state = state ^ (state << 17);
      step(i%173 != 0,state[21] || state[19],state[14],state[7:0],state,{state[31:0],state[63:32]});
    end
    for (i=0;i<256;i=i+1) step(1,1,0,i,0,0);
    step(1,0,0,0,0,0); step(1,0,0,0,0,0);
    $display("BANK_OK cycles=%0d writes=%0d reads=%0d",cycles,writes,reads);
    $finish;
  end
endmodule
