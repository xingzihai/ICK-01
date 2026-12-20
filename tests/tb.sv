`timescale 1ns/1ps
module tb #(parameter W_BITS=4);
  reg clk=0, rst_n, in_valid, out_ready;
  reg [16*W_BITS-1:0] weights;
  reg [511:0] acts;
  reg [15:0] scale_in;
  wire in_ready, out_valid;
  wire [127:0] partials;
  wire [15:0] scale_out;
  reg exp_ready, exp_valid;
  reg [127:0] exp_result;
  reg [15:0] exp_scale;
  integer f, n, cycles=0, checks=0, stalls=0;
  w4a8_group #(.W_BITS(W_BITS)) dut(.*);
  initial begin
    f=$fopen("vectors.txt","r");
    if (f==0) $fatal(1,"missing vectors");
    while (!$feof(f)) begin
      n=$fscanf(f,"%b %b %b %h %h %h %b %b %h %h",rst_n,in_valid,out_ready,
                 weights,acts,scale_in,exp_ready,exp_valid,exp_result,exp_scale);
      if (n==10) begin
        #4;
        if (rst_n) begin
          if (in_ready!==exp_ready || out_valid!==exp_valid)
            $fatal(1,"incorrect handshake at cycle %0d",cycles);
          if (out_valid && (partials!==exp_result || scale_out!==exp_scale))
            $fatal(1,"data error at cycle %0d: got %h expected %h",cycles,partials,exp_result);
          if (out_valid && out_ready) checks=checks+1;
          if (out_valid && !out_ready) stalls=stalls+1;
        end
        #1 clk=1;
        #5 clk=0;
        cycles=cycles+1;
      end else if (n>0 || !$feof(f)) $fatal(1,"truncated vector");
    end
    if (checks!=512 || stalls==0) $fatal(1,"missing results or stalls");
    $display("PASS W%0d: %0d groups, %0d dot products, %0d cycles, %0d stalled output cycles",
             W_BITS,checks,4*checks,cycles,stalls);
    $finish;
  end
endmodule
