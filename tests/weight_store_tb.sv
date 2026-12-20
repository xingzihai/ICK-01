// Directed dual-slot tests. No writes to DUT internals. Each tag and
// address produces a distinct word, so the active reader can be checked
// independently of the fill sequence or current lookup pins.
`timescale 1ns/1ps
module weight_store_tb;
    reg clk=0, rst_n=0;
    reg w_valid, w_slot, w_last, w_ok;
    reg [31:0] w_epoch, w_tile;
    reg [11:0] w_seq;
    reg [95:0] w_data;
    reg [15:0] w_scale;
    wire w_ready;
    wire [3:0] w_fault;
    reg lock_valid, lock_slot, release_lock, rd_en;
    reg [31:0] lock_epoch, lock_tile;
    reg [11:0] rd_addr;
    wire lock_match, locked;
    wire [95:0] rd_data;
    wire [15:0] rd_scale;
    ick_weight_store dut(.*);
    always #5 clk=~clk;

    localparam [31:0] A=32'h01000001, B=32'h82345678,
                      C=32'hffffffff, D=32'h00000000;
    function automatic [31:0] epoch(input [31:0] tag);
        epoch={tag[8:0],tag[31:9]} ^ 32'h803172a1;
    endfunction
    function automatic [95:0] word_at(input [31:0] tag, input [11:0] a);
        reg [31:0] x;
        begin
            x=tag ^ {a,a,8'h93};
            word_at={x+32'hf0123456,{a,~a,tag[15:8]},x*32'h91a425f5};
        end
    endfunction
    function automatic [15:0] scale_at(input [31:0] tag, input [11:0] a);
        case (a[11:3])
          9'd0: scale_at=16'h0001; // smallest positive subnormal
          9'd511: scale_at=16'h7bff; // largest finite
          default: scale_at={7'b0011100,a[11:3]^tag[8:0]};
        endcase
    endfunction

    integer cycles=0, grants=0, commits=0, reads=0, heads=0, holds=0;
    integer concurrent=0, blocked=0, after_error=0, failures=0;
    reg [31:0] lease_tag;
    reg [95:0] expected_data;
    reg [15:0] expected_scale;
    reg known_data=0, known_scale=0;

    task idle;
        begin
            w_valid=0; w_slot=0; w_epoch='x; w_tile='x; w_seq='x;
            w_data='x; w_scale='x; w_last='x; w_ok='x;
            lock_valid=0; lock_slot=0; lock_epoch=epoch(A); lock_tile=A;
            release_lock=0; rd_en=0; rd_addr='x;
        end
    endtask
    task probe(input reg slot, input [31:0] tag, input reg request);
        begin
            lock_slot=slot; lock_epoch=epoch(tag); lock_tile=tag;
            lock_valid=request;
        end
    endtask
    task offer(input reg slot, input [31:0] tag, input [11:0] seq);
        begin
            w_valid=1; w_slot=slot; w_tile=tag; w_epoch=epoch(tag);
            w_seq=seq; w_last=&seq; w_ok=w_last ? 1'b1 : 1'bx;
            w_data=word_at(tag,seq);
            w_scale=(seq[2:0]==0) ? scale_at(tag,seq) : 16'hxxxx;
        end
    endtask

    // Drive at a falling edge. Check arbitration before the next rising
    // edge's updates, then compare the synchronous response half a cycle later.
    task step(input reg ready, input reg hit, input reg next_locked, input [3:0] error);
        begin
            @(posedge clk);
            if (lock_match!==hit || ((w_valid || !rst_n || w_fault!=0) && w_ready!==ready))
                $fatal(1,"cycle %0d ready/hit=%b%b expected=%b%b",cycles,w_ready,lock_match,ready,hit);
            if ((dut.bank[0].wr && dut.bank[0].rd) || (dut.bank[1].wr && dut.bank[1].rd))
                $fatal(1,"same-bank read and write");
            if (rst_n && locked && rd_en) begin
                expected_data=word_at(lease_tag,rd_addr);
                known_data=1; reads=reads+1;
                if (rd_addr[2:0]==0) begin
                    expected_scale=scale_at(lease_tag,rd_addr);
                    known_scale=1; heads=heads+1;
                end
                if (w_valid && w_ready && error==0) concurrent=concurrent+1;
                if (w_fault!=0) after_error=after_error+1;
            end else if (known_data) holds=holds+1;
            if (rst_n && lock_valid && hit && !locked) begin
                lease_tag=lock_tile;
                grants=grants+1;
            end
            if (rst_n && w_valid && !w_ready && w_fault==0) blocked=blocked+1;
            if (w_valid && w_ready && w_last && error==0) commits=commits+1;
            @(negedge clk);
            if (locked!==next_locked || w_fault!==error)
                $fatal(1,"cycle %0d locked/fault=%b/%h expected=%b/%h",cycles,locked,w_fault,next_locked,error);
            if (known_data && rd_data!==expected_data)
                $fatal(1,"cycle %0d read %h expected %h",cycles,rd_data,expected_data);
            if (known_scale && rd_scale!==expected_scale)
                $fatal(1,"cycle %0d scale %h expected %h",cycles,rd_scale,expected_scale);
            cycles=cycles+1;
            idle();
        end
    endtask

    task reset;
        begin
            rst_n=0; offer(0,D,0); probe(0,A,1); rd_en=1; rd_addr=8;
            step(0,0,0,0);
            rst_n=1;
            probe(0,A,1); rd_en=1; rd_addr=16; step(1,0,0,0);
            probe(1,B,1); step(1,0,0,0);
        end
    endtask
    task fill_empty(input reg slot, input [31:0] tag);
        integer i;
        begin
            for (i=0;i<4096;i=i+1) begin
                offer(slot,tag,i[11:0]); probe(slot,tag,1);
                step(1,0,0,0);
            end
        end
    endtask

    task traffic;
        integer i;
        begin
            reset();
            fill_empty(0,A);
            probe(0,A,0); step(1,1,0,0);
            probe(0,A,1); lock_epoch=lock_epoch^32'h80000000; step(1,0,0,0);
            probe(0,A,1); lock_tile=lock_tile^32'h80000000; step(1,0,0,0);
            probe(1,A,1); step(1,0,0,0);

            // The pending first beat stays unchanged for the entire lease.
            offer(0,B,0); probe(0,A,1); step(0,1,1,0);
            for (i=0;i<4096;i=i+1) begin
                offer(0,B,0); probe(0,A,0); rd_en=1; rd_addr=i[11:0];
                release_lock=(i==4095);
                step(0,1,i!=4095,0);
            end
            // The old tag disappears on acceptance, not on a blocked offer.
            offer(0,B,0); probe(0,A,0); step(1,1,0,0);
            probe(0,A,1); step(1,0,0,0);
            for (i=1;i<4096;i=i+1) begin
                offer(0,B,i[11:0]); probe(0,B,1); step(1,0,0,0);
            end

            // Simultaneous acquisition and fill of opposite banks. The
            // acquisition edge itself does not accept a read. Pause input
            // occasionally while changing lookup pins and issuing reads.
            offer(1,C,0); probe(0,B,1); rd_en=1; rd_addr=0; step(1,1,1,0);
            for (i=1;i<4096;i=i+1) begin
                if (i%71==0) begin
                    probe(1,C,1); rd_en=1; rd_addr=~i[11:0]; step(1,0,1,0);
                end
                offer(1,C,i[11:0]); probe(1,C,1);
                rd_en=1; rd_addr=i[11:0]-12'd1; step(1,0,1,0);
            end
            probe(1,C,1); rd_en=1; rd_addr=4095; release_lock=1; step(1,1,0,0);
            probe(1,C,1); rd_en=1; rd_addr=0; step(1,1,1,0);
            probe(0,B,1); rd_en=1; rd_addr=2053; step(1,1,1,0);
            // Reverse direction. A lookup for the other, previously valid
            // tag must not divert a read from C.
            for (i=0;i<4096;i=i+1) begin
                offer(0,D,i[11:0]); probe(0,B,1);
                rd_en=1; rd_addr=i[11:0]; step(1,i==0,1,0);
            end
            probe(0,D,1); release_lock=1; step(1,1,0,0);
            probe(0,D,1); step(1,1,1,0);
            // Address jumps, a pause at every page boundary and a partial
            // overwrite of C. Reset cancels both outstanding operations.
            for (i=0;i<4096;i=i+1) begin
                if (i%1024==0) begin
                    probe(1,C,0); step(1,i==0,1,0);
                end
                if (i<1234) offer(1,B,i[11:0]);
                probe(1,B,1); rd_en=1;
                rd_addr=(i[11:0]*12'd173)+12'd1023;
                step(1,0,1,0);
            end
            reset();
            probe(0,D,1); step(1,0,0,0);
            probe(1,C,1); step(1,0,0,0);
            // Refill the interrupted slot from address zero.
            fill_empty(1,B);
            probe(1,B,1); step(1,1,1,0);
            for (i=0;i<4096;i=i+1) begin
                probe(1,B,0); rd_en=1; rd_addr=i[11:0]; step(1,1,1,0);
            end
        end
    endtask

    task inject(input [3:0] code, input integer pos, input [15:0] value);
        integer i;
        reg src;
        begin
            src=failures[0];
            reset();
            fill_empty(src,A);
            if (code==7) fill_empty(!src,C);
            probe(src,A,1); step(1,1,1,0);
            for (i=0;i<=pos;i=i+1) begin
                probe(!src,B,1); offer(!src,B,i[11:0]);
                rd_en=1; rd_addr=i[11:0];
                if (i==pos) begin
                    case (code)
                      1: w_seq=value[11:0];
                      2: w_last=!w_last;
                      3: w_epoch=w_epoch^32'h80000000;
                      4: w_scale=value;
                      5: w_tile=w_tile^32'h80000000;
                      6: w_slot=src; // corrupt the destination mid-stream
                      7: w_ok=0;
                      default: $fatal(1,"unknown fault");
                    endcase
                end
                step(1,0,1,i==pos ? code : 4'd0);
            end
            // The loader halts. Keep reading A and check that neither the
            // replacement nor any previous tag in the failed slot is usable.
            for (i=0;i<32;i=i+1) begin
                offer(!src,D,0); probe(!src,i[0] ? B : C,1);
                rd_en=1; rd_addr=i[11:0]+12'd2032;
                release_lock=(i==31); step(0,0,i!=31,code);
            end
            offer(!src,D,0); probe(src,A,1); step(0,1,1,code);
            for (i=0;i<8;i=i+1) begin
                offer(!src,D,0); probe(src,A,0);
                rd_en=1; rd_addr=i[11:0]; step(0,1,1,code);
            end
            $display("FAULT %0d %0d %04h %0d",code,pos,value,src);
            failures=failures+1;
        end
    endtask

    initial begin
        idle();
        @(negedge clk);
        traffic();
        inject(1,0,1);
        inject(1,71,70);
        inject(2,17,0);
        inject(2,4095,0);
        inject(3,2049,0);
        inject(4,0,16'h0000);
        inject(4,8,16'h8000);
        inject(4,16,16'hbc00);
        inject(4,24,16'h8001);
        inject(4,32,16'h7c00);
        inject(4,40,16'hfc00);
        inject(4,48,16'h7c01);
        inject(4,4088,16'h7e00);
        inject(5,4095,0);
        inject(6,83,0);
        inject(7,4095,0);
        reset();
        fill_empty(0,A);
        probe(0,A,1); step(1,1,1,0);
        probe(0,A,0); rd_en=1; rd_addr=4088; step(1,1,1,0);
        $display("PASS %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                 cycles,commits,grants,reads,heads,holds,concurrent,blocked,after_error,failures);
        $finish;
    end
endmodule
