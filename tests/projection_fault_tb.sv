// Each input record selects one fault or reset. Every case ends with a
// complete independent tile whose 64 expected values are exactly representable.
`timescale 1ns/1ps
module projection_fault_tb;
    localparam integer SEQ=1, LAST=2, EPOCH=3, BAD_W=4, BAD_A=5,
                       MUL=6, ADD=7, EXTRA=8, MISSING=9, TIMEOUT=10,
                       RESET_LOAD=11, RESET_DRAIN=12, RESET_SEND=13;
    reg clk=0, rst_n=0, in_valid=0, in_last=0, out_ready=0;
    reg [11:0] in_seq=0;
    reg [31:0] in_epoch=0;
    reg [95:0] weights=0;
    reg [511:0] acts=0;
    reg [15:0] weight_scale=0;
    reg [127:0] act_scales=0;
    wire in_ready, out_valid, out_last;
    wire [3:0] out_row, fault;
    wire [31:0] out_epoch;
    wire [127:0] out_data;
    ick_projection dut(.*);
    always #5 clk=~clk;

    integer id=0, kind, pos, lane, code, accepted, draining, sticky, held;
    integer fault_inputs, fault_rows, actual_code, retired;
    reg [31:0] bits;
    reg allow_valid=0, arithmetic_seen=0;

    // Check validity even if the consumer isn't ready. Invalid bus contents
    // outside a handshake must never trigger a scale or sequence fault.
    always @(posedge clk) begin
        if (!allow_valid && (out_valid!==0 || out_last!==0))
            $fatal(1,"case %0d leaked a row before publication",id);
        if (!rst_n && in_ready!==0) $fatal(1,"input enabled under reset");
        if (rst_n && fault==0 && (kind==MUL || kind==ADD) &&
            dut.reduce.v2 && (&dut.reduce.next_sum[30:23])) begin
            if (dut.reduce.lane2!==lane[1:0] || dut.reduce.next_sum!==32'h7f800000)
                $fatal(1,"unexpected overflow lane or sign");
            if (kind==MUL && dut.reduce.product2!==32'h7f800000)
                $fatal(1,"expected multiplication overflow");
            if (kind==ADD && (dut.reduce.product2!==32'h7f000000 ||
                dut.reduce.acc[lane]!==32'h7f000000 || dut.reduce.first2!==0))
                $fatal(1,"expected two finite 2^127 addends");
            arithmetic_seen=1;
        end
    end

    // All tasks enter and return at falling edges. One reset edge must be
    // enough to discard private RAM contents and cancel in-flight arithmetic.
    task reset_and_idle;
        begin
            allow_valid=0; rst_n=0; in_valid=0; out_ready=1;
            @(negedge clk);
            if (fault!==0 || in_ready!==0 || out_valid!==0) $fatal(1,"reset failed");
            in_seq='1; in_epoch='1; in_last=1; weight_scale=0; act_scales=0;
            rst_n=1;
            repeat (20) begin
                @(negedge clk);
                if (fault!==0 || in_ready!==1) $fatal(1,"case %0d stale state",id);
            end
            arithmetic_seen=0;
        end
    endtask

    task load(input integer mode);
        integer limit;
        reg [5:0] w;
        begin
            accepted=0;
            limit=(mode==RESET_LOAD) ? pos : 4096;
            // A rejected tile would produce 4096. Recovery uses all 16
            // distinct row weights 16..31 and four signed activation values.
            in_epoch=(mode==0 ? 32'hc0de0000 : 32'h12340000) + id;
            acts=(mode==0) ? {{16{8'hf8}},{16{8'h04}},{16{8'hfe}},{16{8'h01}}}
                           : {64{8'd1}};
            out_ready=(mode!=RESET_DRAIN && mode!=RESET_SEND);
            in_valid=1;
            while (accepted<limit && fault===0) begin
                in_seq=accepted[11:0];
                in_last=(accepted==4095);
                w=(mode==0) ? {2'b01,in_seq[11:8]^id[3:0]} : 6'd1;
                weights={16{w}};
                if (in_seq[2:0]!=0) begin
                    weight_scale='x; act_scales='x;
                end else if (mode==0 && id[0]) begin
                    // Positive subnormal FP16 times a compensating FP32.
                    weight_scale=16'h0001; act_scales={4{32'h4b800000}};
                end else begin
                    weight_scale=16'h3c00;
                    act_scales=(mode==0) ? {4{32'h00400000}} : {4{32'h3f800000}};
                end
                if (accepted==pos) begin
                    case (mode)
                      SEQ: in_seq=bits[11:0];
                      LAST: in_last=!in_last;
                      EPOCH: in_epoch=in_epoch^bits;
                      BAD_W: weight_scale=bits[15:0];
                      BAD_A: act_scales[32*lane+:32]=bits;
                      MUL: act_scales[32*lane+:32]=32'h7c000000; // 128 * 2^121
                      ADD: act_scales[32*lane+:32]=32'h7b800000; // 128 * 2^120
                      default: ;
                    endcase
                end
                if (mode==ADD && accepted==pos+8)
                    act_scales[32*lane+:32]=32'h7b800000;

                // White-box tests only. Corrupt a single row indication
                // during LOAD, or suppress the final indication in DRAIN.
                if (mode==EXTRA && accepted==pos) force dut.row_valid=1'b1;
                if (mode==MISSING && accepted==pos) force dut.row_valid=1'b0;
                @(posedge clk);
                if (in_ready!==1 || fault!==0)
                    $fatal(1,"case %0d unexpected input stall at %0d",id,accepted);
                @(negedge clk);
                if ((mode==EXTRA && accepted==pos) ||
                    (mode==MISSING && accepted==pos+15)) release dut.row_valid;
                if (mode==MISSING && accepted==pos+15 && dut.wr_row!==0)
                    $fatal(1,"missed row suppression");
                accepted=accepted+1;
                if (mode>=SEQ && mode<=BAD_A && accepted==pos+1 && fault!==code[3:0])
                    $fatal(1,"case %0d input error not caught on acceptance",id);
            end
            in_valid=0;
        end
    endtask

    task inject;
        begin
            load(kind);
            draining=0; held=0; sticky=0;
            if (kind==TIMEOUT) force dut.row_valid=1'b0;
            if (kind==RESET_SEND) allow_valid=1;
            if (kind!=RESET_LOAD) begin
                while (fault===0 && out_valid===0 && draining<20 &&
                       (kind!=RESET_DRAIN || draining<3)) begin
                    if (in_ready!==0) $fatal(1,"input accepted in DRAIN");
                    @(negedge clk);
                    draining=draining+1;
                end
            end
            if (kind==TIMEOUT) release dut.row_valid;
            fault_inputs=accepted; fault_rows=dut.wr_row; actual_code=fault;
            if (fault!==code[3:0]) $fatal(1,"case %0d got fault %h expected %0d",id,fault,code);
            if (code!=0) begin
                if ((kind==MUL || kind==ADD) && !arithmetic_seen)
                    $fatal(1,"did not observe the specified arithmetic error");
                if (kind==TIMEOUT && draining!=16) $fatal(1,"watchdog latency");
                if (pos>=4080 && dut.wr_row!==15) $fatal(1,"missing private rows");
                // Offer fresh inputs, alternate downstream readiness. The
                // original fault must survive and no transaction can occur.
                in_valid=1; in_seq=0; in_last=0; in_epoch=0;
                weight_scale=16'h3c00; act_scales={4{32'h3f800000}};
                repeat (24) begin
                    out_ready=!out_ready;
                    @(posedge clk);
                    if (in_ready!==0 || fault!==code[3:0] || out_valid!==0)
                        $fatal(1,"case %0d fault not sticky",id);
                    @(negedge clk);
                    sticky=sticky+1;
                end
            end else if (kind==RESET_SEND) begin
                repeat (24) begin
                    @(posedge clk);
                    if (out_valid!==1 || out_ready!==0 || out_row!==0 || out_last!==0 ||
                        out_data!=={4{32'h45800000}} || out_epoch!==in_epoch ||
                        fault!==0 || in_ready!==0) $fatal(1,"unstable blocked SEND");
                    @(negedge clk);
                    held=held+1;
                end
            end else if (kind==RESET_DRAIN) begin
                if (dut.state!==3'd1 || draining!=3 || out_valid!==0)
                    $fatal(1,"not in DRAIN");
            end else if (kind!=RESET_LOAD || dut.state!==3'd0 || accepted!=pos)
                $fatal(1,"not in LOAD");
        end
    endtask

    task recover;
        reg [127:0] expected;
        reg [7:0] exponent;
        integer j, waits;
        begin
            reset_and_idle();
            load(0);
            if (accepted!=4096 || fault!==0) $fatal(1,"recovery load failed");
            allow_valid=1;
            waits=0;
            while (out_valid===0 && waits<24) begin
                @(negedge clk);
                waits=waits+1;
            end
            for (retired=0;retired<16;retired=retired+1) begin
                // 4096 * (16 + (row XOR id)) * (-2)^j, optionally scaled
                // by 2^-127. Every bit of the resulting binary32 is known.
                for (j=0;j<4;j=j+1) begin
                    exponent=(id[0] ? 8'd143 : 8'd16) + j[7:0];
                    expected[32*j+:32]={j[0],exponent,retired[3:0]^id[3:0],19'd0};
                end
                @(posedge clk);
                if (out_valid!==1 || out_ready!==1 || out_epoch!==in_epoch ||
                    out_row!==retired[3:0] || out_last!==(retired==15) ||
                    out_data!==expected || fault!==0 || in_ready!==0)
                    $fatal(1,"case %0d recovery row %0d got %h expected %h",id,retired,out_data,expected);
                @(negedge clk);
            end
            allow_valid=0;
            repeat (4) begin
                @(negedge clk);
                if (fault!==0 || in_ready!==1) $fatal(1,"residual state");
            end
        end
    endtask

    integer f, fields;
    initial begin
        f=$fopen("faults.txt","r");
        if (f==0) $fatal(1,"cannot open faults.txt");
        @(negedge clk);
        reset_and_idle();
        fields=$fscanf(f,"%d %d %d %h %d",kind,pos,lane,bits,code);
        while (fields==5) begin
            inject();
            recover();
            $display("CASE %0d %0d %0d %0d %0d %0d %0d %0d",
                     id,actual_code,fault_inputs,fault_rows,draining,sticky,held,retired);
            id=id+1;
            fields=$fscanf(f,"%d %d %d %h %d",kind,pos,lane,bits,code);
        end
        if (!$feof(f) || id==0) $fatal(1,"malformed cases");
        $fclose(f);
        $display("PASS %0d",id);
        $finish;
    end
endmodule
