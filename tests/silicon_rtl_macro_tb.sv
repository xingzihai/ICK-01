// Independent four-state truth-table probe for an unmodified IHP wrapper.
// Verilog names are selected with -DIHP_CELL, -DDEPTH and -DWD.
`timescale 1ns/1ps
module silicon_rtl_macro_tb;
    localparam integer D=`DEPTH, W=`WD, AW=$clog2(D);
    reg clk=0, test_clk=0, test_mode=0;
    reg en=0, wr=0, rd=0, ten=0, twr=0, trd=0;
    reg [AW-1:0] addr=0,taddr=0;
    reg [W-1:0] din=0,mask=0,tdin=0,tmask=0;
    wire [W-1:0] dout;
`ifdef BAD_DLY
    wire delay_pin=1'b0;
`else
    wire delay_pin=1'b1;
`endif
    `IHP_CELL dut(.A_CLK(clk),.A_MEN(en),.A_WEN(wr),.A_REN(rd),.A_DLY(delay_pin),
        .A_ADDR(addr),.A_DIN(din),.A_BM(mask),.A_DOUT(dout),
        .A_BIST_CLK(test_clk),.A_BIST_EN(test_mode),.A_BIST_MEN(ten),.A_BIST_WEN(twr),
        .A_BIST_REN(trd),.A_BIST_ADDR(taddr),.A_BIST_DIN(tdin),.A_BIST_BM(tmask));
    integer checks=0;
    task automatic cycle(input reg bist,input [W-1:0] want);
        begin
            #4;
            if (bist) test_clk=1; else clk=1;
            #3;
            if (dout!==want) $fatal(1,"IHP output %0d %h expected %h",checks,dout,want);
            checks=checks+1;
            test_clk=0; clk=0; #3;
        end
    endtask
    function automatic [W-1:0] pattern(input integer id);
        reg [63:0] v;
        begin
            v=64'h9cb3401ab15327fd ^ (64'h11a36427fe9531b1*id);
            pattern=v[W-1:0];
        end
    endfunction
    integer i;
    reg [W-1:0] expected,partial;
    initial begin
        // Unknown cold contents, both after idle and a real read.
        cycle(0,'x);
        en=1; rd=1; addr=D-1; cycle(0,'x);
        // Write only. The uninitialized DOUT must not take on write data.
        rd=0; wr=1; mask='1;
        for (i=0;i<D;i=i+1) begin
            addr=i; din=pattern(i); cycle(0,'x);
        end
        wr=0; rd=1; din='x; mask='x;
        for (i=D-1;i>=0;i=i-1) begin
            addr=i; cycle(0,pattern(i));
        end
        expected=pattern(0);
        // MEN and REN disable semantics, including unknown address/data.
        en=0; wr=1; rd=1; mask='1; addr=0; din=~expected; cycle(0,expected);
        en=1; wr=0; rd=0; addr='x; cycle(0,expected);
        addr=0; rd=1; cycle(0,expected);
        // All-zero mask forbids a write. Exercise each individual bit.
        mask='0; wr=1; rd=0; cycle(0,expected);
        wr=0; rd=1; cycle(0,expected);
        for (i=0;i<W;i=i+1) begin
            mask='0; mask[i]=1; din=~expected;
            wr=1; rd=0; cycle(0,expected);
            expected[i]=~expected[i];
            wr=0; rd=1; cycle(0,expected);
        end
        // Simultaneous write/read forwards only selected bits.
        partial={W/2{2'b10}};
        din=~expected; mask=partial; wr=1; rd=1;
        expected=expected^partial; cycle(0,expected);
        // Clocks, enables and words on the unselected BIST interface have
        // no effect. Leave an idle selected cycle on both sides of mode changes.
        en=0; wr=0; rd=0; ten=1; twr=1; trd=1; taddr=0; tmask='1; tdin=~expected;
        cycle(1,expected); ten=0; twr=0; trd=0; cycle(0,expected);
        test_mode=1; cycle(1,expected);
        en=1; wr=1; rd=1; addr=0; mask='1; din=0;
        cycle(0,expected); en=0; wr=0; rd=0;
        ten=1; trd=1; cycle(1,expected);
        taddr=D-1; tdin=~pattern(D-1); twr=1; trd=0; cycle(1,expected);
        twr=0; trd=1; expected=tdin; cycle(1,expected);
        ten=0; trd=0; cycle(1,expected);
        test_mode=0; cycle(0,expected);
        en=1; rd=1; addr=D-1; cycle(0,expected);
        // A masked-off X must not corrupt a known bit. An enabled unknown
        // data bit must remain unknown rather than silently becoming zero.
        din='x; mask='0; wr=1; cycle(0,expected);
        mask[0]=1; expected[0]=1'bx; cycle(0,expected);
        wr=0; rd=1; cycle(0,expected);
        $display("MACRO %0d %0d %0d",D,W,checks);
        $finish;
    end
endmodule
