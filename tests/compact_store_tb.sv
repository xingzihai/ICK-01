// The same four-state checker runs against behavioral, SRAM and mapped DUTs.
`timescale 1ns/1ps
module compact_store_tb #(parameter bit NARROW=0);
    reg clk=0,rst_n=0;
    reg a_valid=0,a_last=0,a_ok=1,allow_fill=1,rd_en=0;
    reg [31:0] a_epoch=0,a_window=0,lookup_epoch=0,lookup_window=0;
    reg [5:0] a_count=0,lookup_count=0;
    reg [9:0] a_seq=0,rd_addr=0;
    reg [1023:0] a_data=0;
    reg [255:0] a_scale=0;
    wire [3:0] a_fault;
    wire a_ready,filling,hit;
    wire [1023:0] rd_data;
    wire [255:0] rd_scale;
`ifdef GATE
    ick_compact_store dut(.*);
`else
    ick_compact_store #(.NARROW(NARROW)) dut(.*);
`endif
    reg [1279:0] rom [0:1023];
    reg [1279:0] expected;
    reg known=0,profile=0;
    integer ticks=0,reads=0,writes=0,checks=0,faults=0;
    integer code_r=0,code_w=0,scale_r=0,scale_w=0,bank_0=0,bank_1=0;
    localparam integer WIDTH=NARROW ? 64 : 8;
`ifdef ICK_ARRAY_MACROS
    wire [WIDTH-1:0] ce,we;
    wire se,sw;
    // The generated wiring taps actual ce_in/we_in ports. Use identical
    // monitors for RTL and escaped instance names after Yosys mapping.
    `include "monitor.vh"
`endif

    // Scalar transaction intent is supplied by the test, independently of
    // the DUT's rd, wr, head, bank select and scale gating logic.
    task automatic tick(input reg write_req,read_req);
        reg [WIDTH-1:0] enabled;
        reg [9:0] index;
        integer i;
        begin
            #4;
            ticks=ticks+1;
            index=write_req ? a_seq : rd_addr;
`ifdef ICK_ARRAY_MACROS
            enabled=0;
            if (write_req || read_req) begin
                if (NARROW) enabled='1;
                else enabled=index[7] ? 8'hf0 : 8'h0f;
            end
            if (ce!==enabled || (we&ce)!==(write_req ? enabled : {WIDTH{1'b0}}))
                $fatal(1,"code macro control t=%0d ce=%h we=%h want=%h",ticks,ce,we,enabled);
            if (se!==((read_req || write_req) && index[2:0]==0) || (se && sw!==write_req))
                $fatal(1,"scale macro control t=%0d",ticks);
            if (profile) begin
                for (i=0;i<WIDTH;i=i+1) if (ce[i]) begin
                    if (we[i]) code_w=code_w+1;
                    else begin
                        code_r=code_r+1;
                        if (!NARROW && i<4) bank_0=bank_0+1;
                        if (!NARROW && i>=4) bank_1=bank_1+1;
                    end
                end
                if (se && sw) scale_w=scale_w+1;
                if (se && !sw) scale_r=scale_r+1;
            end
`endif
            if (profile && write_req) writes=writes+1;
            if (profile && read_req) reads=reads+1;
            clk=1;
            #4;
            if (known) begin
                if ({rd_scale,rd_data}!==expected)
                    $fatal(1,"read/hold mismatch t=%0d addr=%0d n=%0d window=%h",ticks,rd_addr,a_count,a_window);
                checks=checks+1;
            end
            clk=0;
            #2;
        end
    endtask

    task automatic reset;
        begin
            rst_n=0; a_valid=0; rd_en=0; allow_fill=1; a_ok=1;
            tick(0,0);
            if ({hit,filling,a_ready,a_fault}!==0) $fatal(1,"reset");
            rst_n=1;
        end
    endtask

    task automatic select_wave(input integer wave,n);
        begin
            a_epoch=32'h613690dd;
            a_window=32'h213d1000+wave;
            a_count=n;
            lookup_epoch=a_epoch; lookup_window=a_window; lookup_count=a_count;
        end
    endtask

    task automatic drive(input integer wave,k);
        integer i;
        begin
            a_valid=1; a_seq=k; a_last=k==255;
            {a_scale,a_data}=rom[256*wave+k];
            for (i=0;i<8;i=i+1) if (i>=a_count) begin
                a_data[128*i+:128]='x;
                a_scale[32*i+:32]=32'h7fc00001;
            end
            if (k%8!=0) a_scale='x;
        end
    endtask

    task automatic fill(input integer wave,n);
        integer k;
        begin
            select_wave(wave,n);
            for (k=0;k<256;k=k+1) begin
                drive(wave,k);
                if (k==87) begin
                    // Hold the same beat through both kinds of backpressure.
                    allow_fill=0; #1;
                    if (a_ready!==0) $fatal(1,"allow_fill priority");
                    tick(0,0);
                    allow_fill=1; rd_en=1; rd_addr=8; #1;
                    if (a_ready!==0) $fatal(1,"mid-fill collision");
                    tick(0,0);
                    rd_en=0;
                end
                #1;
                if (a_ready!==1) $fatal(1,"fill blocked k=%0d",k);
                tick(1,0);
                if (a_fault!==0 || hit!==(k==255) || filling!==(k!=255))
                    $fatal(1,"commit k=%0d fault=%0d",k,a_fault);
            end
            a_valid=0;
            lookup_epoch=~a_epoch; #1;
            if (hit!==0) $fatal(1,"epoch alias");
            lookup_epoch=a_epoch; lookup_window=~a_window; #1;
            if (hit!==0) $fatal(1,"window alias");
            lookup_window=a_window; lookup_count=9; #1;
            if (hit!==0) $fatal(1,"count alias");
            lookup_count=a_count; #1;
            if (hit!==1) $fatal(1,"missing tag");
        end
    endtask

    task automatic check_read(input integer wave,k);
        integer i;
        begin
            rd_en=1; rd_addr=k;
            expected=rom[256*wave+k];
            for (i=0;i<8;i=i+1) if (i>=a_count) begin
                expected[128*i+:128]=0;
                expected[1024+32*i+:32]=32'h3f800000;
            end
            known=1;
            tick(0,1);
            if (a_ready!==0 || hit!==1 || a_fault!==0) $fatal(1,"read state");
        end
    endtask

    task automatic replay(input integer wave,repetitions);
        integer j,k;
        begin
            for (j=0;j<repetitions;j=j+1) begin
                for (k=0;k<256;k=k+1) begin
                    if (k==127 || k==128 || k==255) begin
                        // Move the live address onto the opposite bank while
                        // disabled. The *last completed* read must remain held.
                        rd_en=0; rd_addr=(k-1)^128; tick(0,0);
                    end
                    if (k==193) begin
                        drive(wave,0); a_epoch=~a_epoch;
                    end
                    check_read(wave,k);
                    if (k==193) begin
                        a_valid=0; a_epoch=~a_epoch;
                    end
                end
            end
            rd_en=0;
        end
    endtask

    task automatic bad_beat(input integer id,k,input [3:0] reason);
        integer j;
        begin
            reset();
            select_wave(0,8);
            for (j=0;j<k;j=j+1) begin
                drive(0,j); tick(1,0);
            end
            drive(0,k);
            case (id)
                0: a_seq=256;
                1: a_seq=k-1;
                2: a_count=0;
                3: a_count=9;
                4: a_count=63;
                5,6: a_last=!a_last;
                7: a_epoch=a_epoch+1;
                8: a_window=a_window+1;
                9: a_count=7;
                10: a_scale[31:0]=0;
                11: a_scale[63:32]=32'hbf800000;
                12: a_scale[255:224]=32'h7f800000;
                13: a_scale[159:128]=32'h7fc00000;
                14: a_ok=0;
                15: begin a_seq=1; a_last=1; a_count=0; end
                default: $fatal(1,"unknown test");
            endcase
            #1;
            if (a_ready!==1) $fatal(1,"bad beat never accepted");
            tick(0,0);
            if (a_fault!==reason || a_ready!==0 || hit!==0)
                $fatal(1,"fault id=%0d got=%0d want=%0d",id,a_fault,reason);
            select_wave(0,8); drive(0,0); a_ok=1;
            tick(0,0);
            if (a_fault!==reason || a_ready!==0 || hit!==0) $fatal(1,"unsticky fault");
            rd_en=1; rd_addr=0; tick(0,0);
            faults=faults+1;
        end
    endtask

    integer w,n,j;
    initial begin
        $readmemh("a.hex",rom);
        reset();
        rd_en=1; rd_addr=0; tick(0,0); rd_en=0;
        profile=1;
        for (w=0;w<4;w=w+1) begin
            fill(w,8);
            replay(w,16);
        end
        profile=0;
        // Verify address high bits never alias, with and without a collision.
        for (j=1;j<=3;j=j+1) begin
            rd_en=1; rd_addr=256*j; a_valid=j[0];
            tick(0,0);
            if (hit!==1 || a_ready!==0 || a_fault!==0) $fatal(1,"address guard");
        end
        a_valid=0;
        // Deliberately alternate banks on adjacent clocks; group starts only.
        for (j=0;j<128;j=j+8) begin
            check_read(3,j);
            check_read(3,128+j);
        end
        rd_en=0;
        for (n=1;n<=7;n=n+1) begin
            fill(n%4,n);
            replay(n%4,1);
        end
        // Attempt an invalid replacement of a valid window. The old tag
        // must no longer hit even though the data bus still holds its value.
        drive(3,0); a_last=1; tick(0,0);
        if (hit!==0 || a_fault!==3) $fatal(1,"bad replacement");
        reset();
        select_wave(0,8);
        drive(0,0); tick(1,0);
        if (filling!==1) $fatal(1,"mid-fill reset setup");
        reset();
        bad_beat(0,0,1);  bad_beat(1,129,1);
        bad_beat(2,0,2);  bad_beat(3,0,2); bad_beat(4,0,2);
        bad_beat(5,7,3);  bad_beat(6,255,3);
        bad_beat(7,1,4);  bad_beat(8,2,4); bad_beat(9,3,4);
        bad_beat(10,0,5); bad_beat(11,8,5); bad_beat(12,128,5); bad_beat(13,248,5);
        bad_beat(14,255,6); bad_beat(15,0,1);
        reset();
        fill(0,8); replay(0,1);
        $display("RESULT %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",ticks,reads,writes,
                 checks,faults,code_r,code_w,scale_r,scale_w,bank_0,bank_1);
        $finish;
    end
endmodule
