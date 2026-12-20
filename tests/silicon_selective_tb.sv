// Four-state lockstep against the frozen SG13G2 store and an independent ROM.
`timescale 1ns/1ps
module silicon_selective_tb;
    reg clk=0,rst_n=0;
    reg a_valid=0,a_last=0,a_ok=1,allow_fill=1,rd_en=0;
    reg [31:0] a_epoch=0,a_window=0,lookup_epoch=0,lookup_window=0;
    reg [5:0] a_count=0,lookup_count=0;
    reg [9:0] a_seq=0,rd_addr=0;
    reg [1023:0] a_data=0;
    reg [255:0] a_scale=0;
    wire [3:0] a_fault,base_fault;
    wire a_ready,filling,hit,base_ready,base_filling,base_hit;
    wire [1023:0] rd_data,base_data;
    wire [255:0] rd_scale,base_scale;
    ick_silicon_selective_store dut(.*);
    ick_silicon_compact_store baseline(.a_ready(base_ready),.filling(base_filling),.hit(base_hit),
        .a_fault(base_fault),.rd_data(base_data),.rd_scale(base_scale),.*);
    wire [15:0] cen,crd,cwr;
    wire [3:0] sen,srd,swr;
    for (genvar i=0;i<16;i=i+1) begin: data_probe
        assign cen[i]=dut.code[i].u.A_MEN;
        assign crd[i]=dut.code[i].u.A_REN;
        assign cwr[i]=dut.code[i].u.A_WEN;
    end
    for (genvar j=0;j<4;j=j+1) begin: scale_probe
        assign sen[j]=dut.scale[j].u.A_MEN;
        assign srd[j]=dut.scale[j].u.A_REN;
        assign swr[j]=dut.scale[j].u.A_WEN;
    end
    reg [1279:0] rom [0:1023];
    integer cycles=0,reads,heads,code_r,code_w,scale_r,scale_w;
    integer stalls=0,conflicts=0,reset_count=0,checks=0,nonhead=0;
    integer wave=0,lanes=0;
    reg profile=0;
    reg [31:0] seed=32'h51a34b2d;
    reg [1023:0] want_data;
    reg [255:0] want_scale;
    task automatic tick(input reg write_word,read_word);
        reg [15:0] code_read,code_write;
        reg [3:0] scale_read,scale_write;
        reg [1279:0] expected;
        integer i;
        begin
            #4;
            if ({base_ready,base_hit,base_filling,base_fault}!==
                {a_ready,hit,filling,a_fault}) $fatal(1,"pre-edge control %0d",cycles);
            if ({base_data,base_scale}!=={rd_data,rd_scale} ||
                {rd_data,rd_scale}!=={want_data,want_scale}) $fatal(1,"response changed before clock");
            code_read=0; code_write=0; scale_read=0; scale_write=0;
            if (read_word) begin
                expected=rom[wave*256+rd_addr];
                for (i=0;i<8;i=i+1) begin
                    if (i<lanes) begin
                        code_read[2*i+:2]=2'b11;
                        if (rd_addr%8==0) scale_read[i/2]=1;
                    end else begin
                        expected[128*i+:128]=0;
                        expected[1024+32*i+:32]=32'h3f800000;
                    end
                end
                want_data=expected[1023:0];
                if (rd_addr%8==0) want_scale=expected[1279:1024];
            end
            if (write_word) begin
                if (a_ready!==1 || a_valid!==1) $fatal(1,"blocked write");
                code_write='1;
                if (a_seq%8==0) scale_write='1;
            end
            if (cen!==(code_read|code_write) || cwr!==code_write || crd!==code_read ||
                sen!==(scale_read|scale_write) || swr!==scale_write || srd!==scale_read)
                $fatal(1,"IHP pin mismatch n=%0d cycle=%0d rd=%h/%h",lanes,cycles,crd,srd);
            if (profile) begin
                reads=reads+read_word;
                heads=heads+(read_word && rd_addr%8==0);
                code_r=code_r+$countones(crd); code_w=code_w+$countones(cwr);
                scale_r=scale_r+$countones(srd); scale_w=scale_w+$countones(swr);
            end
            if (a_valid && rd_en) begin
                if (a_ready!==0) $fatal(1,"missing read priority");
                conflicts=conflicts+1;
            end
            clk=1; #4;
            if ({base_ready,base_hit,base_filling,base_fault}!==
                {a_ready,hit,filling,a_fault}) $fatal(1,"post-edge control %0d",cycles);
            if ({base_data,base_scale}!=={rd_data,rd_scale} ||
                {rd_data,rd_scale}!=={want_data,want_scale}) $fatal(1,"stale output n=%0d cycle=%0d",lanes,cycles);
            if (read_word && $isunknown(rd_data)) $fatal(1,"unknown active code");
            if (read_word && rd_addr%8==0 && $isunknown(rd_scale)) $fatal(1,"unknown scale");
            if (read_word) checks=checks+1;
            cycles=cycles+1;
            clk=0; #2;
        end
    endtask

    task automatic reset;
        begin
            rst_n=0; a_valid=1; rd_en=1; rd_addr=0; allow_fill=1;
            tick(0,0);
            if (hit!==0 || a_fault!==0 || filling!==0) $fatal(1,"reset");
            rst_n=1; a_valid=0; rd_en=0; reset_count=reset_count+1;
        end
    endtask

    task automatic prepare(input integer n);
        begin
            wave=n%4; lanes=n; rd_en=0; allow_fill=1; a_ok=1;
            a_count=n; a_epoch=32'ha51cd001; a_window=32'h213d00a0+n;
            lookup_count=a_count; lookup_epoch=a_epoch; lookup_window=a_window;
        end
    endtask

    task automatic packet(input integer k);
        integer i;
        begin
            a_seq=k; a_valid=1; a_last=k==255;
            {a_scale,a_data}=rom[256*wave+k];
            for (i=lanes;i<8;i=i+1) begin
                a_data[128*i+:128]='x;
                a_scale[32*i+:32]='x;
            end
            if (k%8) a_scale='x;
        end
    endtask

    task automatic fill(input integer n);
        integer k;
        begin
            prepare(n);
            for (k=0;k<256;k=k+1) begin
                packet(k);
                if (k==87) begin
                    rd_en=1; rd_addr=128; tick(0,0); rd_en=0;
                    allow_fill=0; tick(0,0); allow_fill=1;
                end
                tick(1,0);
                if (hit!==(k==255) || a_fault!==0) $fatal(1,"activation commit");
            end
            a_valid=0;
        end
    endtask

    task automatic read_address(input integer k);
        begin
            seed=seed^(seed<<13); seed=seed^(seed>>17); seed=seed^(seed<<5);
            // Live DMA metadata must have no influence on a stored response.
            a_count=seed[5:0]; a_data='x; a_scale='x; a_valid=seed[7];
            rd_en=1; rd_addr=k;
            tick(0,1);
            rd_en=0; a_valid=0;
            if (hit!==1 || a_fault!==0) $fatal(1,"tag changed");
        end
    endtask

    integer n,k;
    initial begin
        $readmemh("a.hex",rom);
        reset();
        // Begin with a partial response while unselected macros still have X
        // output. Then precondition every macro with real nonzero data.
        fill(1); read_address(0);
        fill(8); read_address(0);
        for (n=1;n<=8;n=n+1) begin
            reads=0; heads=0; code_r=0; code_w=0; scale_r=0; scale_w=0;
            profile=1; fill(n); profile=0;
            // Intentionally read a non-head immediately after changing tags.
            // The scaling response must retain the old lane count and bits.
            read_address(13); nonhead=nonhead+1;
            rd_en=1; rd_addr=256; tick(0,0); rd_addr=1023; tick(0,0); rd_en=0;
            profile=1;
            for (k=0;k<4096;k=k+1) begin
                if (seed[2:0]==3) begin
                    rd_addr=~k; a_count=0; tick(0,0); stalls=stalls+1;
                end
                read_address(k%256);
            end
            profile=0;
            $display("COUNT %0d %0d %0d %0d %0d %0d %0d",n,reads,heads,code_r,scale_r,code_w,scale_w);
            if (n==3 || n==7) reset();
        end
        // A failed replacement and a reset during a partial transfer both
        // invalidate the directory while leaving the previous bus held.
        prepare(2); packet(0); tick(1,0); packet(1); a_seq=99; tick(0,0);
        if (a_fault!==1 || hit!==0) $fatal(1,"malformed transfer");
        reset(); prepare(4); packet(0); tick(1,0); reset();
        rd_en=1; tick(0,0); rd_en=0;
        fill(3); read_address(0);
        $display("PASSED %0d %0d %0d %0d %0d %0d",cycles,checks,stalls,conflicts,nonhead,reset_count);
        $finish;
    end
endmodule
