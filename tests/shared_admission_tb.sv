`timescale 1ns/1ps
// Exercise shared-tag admission, simultaneous writes, and unused receivers.
module shared_admission_tb;
    reg clk=0, rst_n=0;
    always #5 clk=~clk;
    localparam [31:0] E=32'hff200001, A=32'h11110001;
    localparam [63:0] T={32'h11110005,32'h11110004};
    reg [1:0] w_valid=0,w_slot=0,w_last=0,w_ok='1;
    wire [1:0] w_ready;
    wire [7:0] w_fault;
    reg [63:0] tags=T;
    reg [11:0] index=0;
    reg a_valid=0,a_last=0;
    wire a_ready;
    wire [3:0] a_fault;
    reg cmd_valid=0;
    reg [1:0] members='1;
    reg [31:0] window=A;
    reg [63:0] cmd_tags=T;
    wire cmd_ready,busy,commit;
    wire [7:0] fault;
    wire [1:0] failed,out_valid;
    ick_shared_array #(.N(2),.RELAY(1)) dut(
        .clk(clk),.rst_n(rst_n),.w_valid(w_valid),.w_ready(w_ready),.w_slot(w_slot),
        .w_last(w_last),.w_ok(w_ok),.w_epoch({E,E}),.w_tile(tags),.w_seq({index,members==1 ? 12'd0 : index}),
        .w_data(192'd0),.w_scale({2{16'h3c00}}),.w_fault(w_fault),
        .a_valid(a_valid),.a_ready(a_ready),.a_epoch(E),.a_window(A),.a_count(6'd8),
        .a_seq(members==1 ? 10'd0 : index[9:0]),.a_last(a_last),.a_ok(1'b1),.a_data(1024'd0),
        .a_scale({8{32'h3f800000}}),.a_fault(a_fault),.cmd_valid(cmd_valid),
        .cmd_ready(cmd_ready),.cmd_mask(members),.cmd_slot(2'b00),.cmd_epoch(E),
        .cmd_window(window),.cmd_tile(cmd_tags),.cmd_count(6'd8),.allow_read(1'b0),
        .out_ready(2'b11),.busy(busy),.fault(fault),.failed(failed),.out_valid(out_valid),
        .group_commit(commit));
    integer k,j;
    task automatic prepare(input [63:0] tiles);
        begin
            rst_n=0; w_valid=0; cmd_valid=0; a_valid=0;
            @(negedge clk); rst_n=1;
            members=3; tags=tiles; cmd_tags=tiles; window=A; w_slot=0; w_ok=3;
            for (k=0;k<4096;k=k+1) begin
                w_valid='1; index=k[11:0]; w_last={2{k==4095}};
                a_valid=k<256; a_last=k==255;
                @(posedge clk);
                if (w_ready!==3 || (a_valid && !a_ready) || fault!==0 || busy || out_valid!==0 ||
                    (k>0 && k<256 && cmd_ready)) $fatal(1,"bad admission during fill");
                @(negedge clk);
            end
            index=0; w_valid=0; w_last=0; cmd_valid=1;
        end
    endtask
    task automatic reject(input [7:0] code,input [1:0] mask);
        begin
            @(posedge clk); if (!cmd_ready) $fatal(1,"command rejected without handshake");
            @(negedge clk); cmd_valid=0;
            repeat (4) begin
                @(posedge clk);
                if (fault!==code || failed!==mask || dut.unused_locked!==0 || busy ||
                    cmd_ready || out_valid!==0 || commit || a_ready) $fatal(1,"non-atomic rejection");
            end
            @(negedge clk);
            $display("REJECT %0d %0d",code,mask);
        end
    endtask
    initial begin
        prepare(T); cmd_tags[32]=~cmd_tags[32]; reject(1,2);
        prepare(T); window=A+1; reject(2,3);
        prepare(T^64'h0001000000000000); reject(3,2);
        prepare(T); members=1; cmd_tags[63:32]='x;
        // Simultaneous replacement of both slots. Cluster 0 must win the
        // lock, the unselected cluster may accept and replace its slot.
        w_valid='1; a_valid=1;
        @(posedge clk);
        if (!cmd_ready || w_ready!==2 || a_ready) $fatal(1,"same-edge race");
        @(negedge clk); cmd_valid=0;
        for (j=1;j<4096;j=j+1) begin
            index=j[11:0]; w_last={j==4095,1'b0};
            w_ok[1]=j!=4095;
            @(posedge clk);
            if (w_ready!==2 || dut.unused_locked!==1 || !busy || a_ready || fault!==0 ||
                dut.a_read || dut.w_read || dut.step || commit) $fatal(1,"barrier ownership");
            @(negedge clk);
        end
        w_valid=1;
        repeat (20) @(negedge clk);
        if (w_fault!==8'h70 || fault!==0 || !busy || dut.unused_locked!==1 ||
            a_fault!==0 || commit) $fatal(1,"spare error isolation");
        rst_n=0; @(negedge clk);
        if (busy || fault!==0 || dut.unused_locked!==0 || commit || w_fault!==0)
            $fatal(1,"reset after spare error");
        $display("CONFLICT 4096");
        $finish;
    end
endmodule
