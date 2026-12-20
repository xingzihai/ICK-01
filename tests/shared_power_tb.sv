// Sample the actual 33 single-port macro interfaces for one calibrated window.
// Upstream keeps scale stable across non-head beats and W data off this bus.
// Read schedule matches the unblocked 4x4122 cycles of the v0.5 cluster.
`timescale 1ns/1ps
module shared_power_tb;
    reg clk=0,rst_n=0,a_valid=0,rd_en=0;
    reg [9:0] a_seq=0,rd_addr=0;
    reg [1023:0] a_data;
    reg [255:0] a_scale;
    wire a_ready,hit,filling;
    wire [3:0] a_fault;
    wire [1023:0] rd_data;
    wire [255:0] rd_scale;
    reg [1279:0] packets [0:1023];
    always #2 clk=~clk;
    ick_activation_store dut(.clk(clk),.rst_n(rst_n),.a_valid(a_valid),.a_ready(a_ready),
        .a_epoch(32'd23),.a_window(32'd76),.a_count(6'd32),.a_seq(a_seq),
        .a_last(&a_seq),.a_ok(1'b1),.a_data(a_data),.a_scale(a_scale),.a_fault(a_fault),
        .allow_fill(a_valid),.filling(filling),.lookup_epoch(32'd23),
        .lookup_window(32'd76),.lookup_count(6'd32),.hit(hit),
        .rd_en(rd_en),.rd_addr(rd_addr),.rd_data(rd_data),.rd_scale(rd_scale));

    wire [9:0] addr=dut.slice[0].code_ram.addr_in;
    wire we=dut.slice[0].code_ram.we_in;
    wire ce=dut.slice[0].code_ram.ce_in;
    wire se=dut.scale_ram.ce_in;
    genvar b;
    generate for (b=0;b<32;b=b+1) begin: monitor
        always @(posedge clk) if (rst_n) begin
            if (dut.slice[b].code_ram.addr_in!==addr ||
                dut.slice[b].code_ram.we_in!==we ||
                dut.slice[b].code_ram.ce_in!==ce ||
                dut.slice[b].code_ram.wd_in!==a_data[32*b+:32] ||
                dut.slice[b].code_ram.w_mask_in!==32'hffffffff)
                $fatal(1,"asymmetric code macro or invalid pin value");
        end
    end endgenerate
    integer fd;
    task automatic monitor_cycle;
        begin
            @(posedge clk);
            if (a_fault!==0 || (a_valid && !a_ready) ||
                dut.scale_ram.we_in!==we || dut.scale_ram.addr_in!==addr[9:3] ||
                dut.scale_ram.wd_in!==a_scale || !(&dut.scale_ram.w_mask_in))
                $fatal(1,"invalid scale macro or protocol");
            $fwrite(fd,"%h %h %h %h ",addr,we,ce,se);
            @(negedge clk);
            if (a_valid) $fdisplay(fd,"W %h %h",a_data,a_scale);
            else if (!hit || filling) $fatal(1,"window lost");
            else if (rd_en) $fdisplay(fd,"R %h %h",rd_data,rd_scale);
            else if ($isunknown(rd_data) && $isunknown(rd_scale)) $fdisplay(fd,"I");
            else $fdisplay(fd,"H %h %h",rd_data,rd_scale);
        end
    endtask
    integer i,w;
    initial begin
        $readmemh("payload.hex",packets);
        fd=$fopen("pins.txt","w");
        if (fd==0) $fatal(1,"pin log unavailable");
        {a_scale,a_data}=packets[0];
        repeat(2) @(negedge clk);
        rst_n=1;
        a_valid=1;
        for (i=0;i<1024;i=i+1) begin
            a_seq=i[9:0];
            {a_scale,a_data}=packets[i];
            monitor_cycle();
        end
        a_valid=0;
        monitor_cycle(); // cmd
        for (w=0;w<4;w=w+1) begin
            rd_en=1;
            for (i=0;i<4096;i=i+1) begin
                rd_addr={w[1:0],i[7:0]};
                monitor_cycle();
            end
            rd_en=0; rd_addr={w[1:0],8'd0};
            repeat(26) monitor_cycle();
        end
        $fclose(fd);
        $finish;
    end
endmodule
