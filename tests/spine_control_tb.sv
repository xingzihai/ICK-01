// Command-only harness. The Python driver prepends lane/store port declarations
// from the production sources. No SRAM arithmetic or macro timing is modeled.
`timescale 1ns/1ps
module sg13g2_and2_2(input A,B, output X);
    assign X = A & B;
endmodule
module spine_control_tb;
    reg clk=0,rst_n=0,cmd_valid=0;
    always #5 clk=~clk;
    reg [7:0] cmd_mask=0,cmd_slot=0,w_valid=0;
    reg [31:0] cmd_epoch=0;
    reg [255:0] cmd_tile=0;
    reg [1023:0] data;
    wire [7:0] w_ready;
    wire cmd_ready, busy;
    wire [7:0] fault;
    ick_spine_array dut(.clk(clk),.rst_n(rst_n),.cmd_valid(cmd_valid),
        .cmd_mask(cmd_mask),.cmd_slot(cmd_slot),.cmd_epoch(cmd_epoch),.cmd_tile(cmd_tile),
        .cmd_count(6'd8),.cmd_window(32'd0),.cmd_ready(cmd_ready),.allow_read(1'b1),
        .w_valid(w_valid),.w_ready(w_ready),.a_data(data),.a_scale(data[255:0]),
        .busy(busy),.fault(fault));
    wire [7:0] inputs_seen,leases;
    for (genvar i=0;i<8;i=i+1) begin: observe
        assign inputs_seen[i]=dut.cluster[i].lane.w_valid;
        assign leases[i]=dut.cluster[i].lane.acquire;
        always @(posedge clk) if (rst_n && leases[i]) begin
            if (dut.cluster[i].lane.cmd_tile!==i ||
                dut.cluster[i].lane.cmd_epoch!==32'hda75 ||
                dut.cluster[i].lane.cmd_slot!==((i%2)==1)) $fatal(1,"command torn");
        end
    end
    integer m,j;
    reg [7:0] mask;
    initial begin
        for (m=0;m<256;m=m+1) begin
            mask=m[7:0];
            @(negedge clk);
            if (leases!==0 || busy!==0 || dut.locks!==0 || fault!==0)
                $fatal(1,"stale lease");
            rst_n=1; cmd_valid=1; cmd_mask=mask; cmd_slot=8'haa;
            cmd_epoch=32'hda75; w_valid='1;
            for (j=0;j<8;j=j+1) cmd_tile[32*j+:32]=j;
            data={32{32'hcafe1234}};
            @(posedge clk);
            if (!cmd_ready || w_ready!==~mask || inputs_seen!==~mask)
                $fatal(1,"write reservation");
            @(negedge clk);
            cmd_valid=0; cmd_mask=~mask; cmd_slot=~cmd_slot;
            cmd_epoch='1; cmd_tile='1; w_valid=0;
            if (leases!==mask || dut.a_read || !busy) $fatal(1,"dispatch mask");
            @(negedge clk);
            if (leases!==0 || dut.locks!==mask || dut.a_read) $fatal(1,"admission");
            @(negedge clk);
            if (m==0) begin
                if (fault!==6 || busy || dut.a_read) $fatal(1,"empty command");
            end else begin
                if (fault!==0 || !busy || !dut.a_read) $fatal(1,"valid command");
                for (j=0;j<2;j=j+1) begin
                    // Toggle all bits for representative masks and one bit
                    // otherwise. Inspect the entire two branches on every edge.
                    if (m==1 || m==4 || m==255) data=~data;
                    else data[0]=~data[0];
                    #1;
                    if (dut.west!==((mask&8'h33)!=0 ? {data[255:0],data} : 1280'b0) ||
                        dut.east!==((mask&8'hcc)!=0 ? {data[255:0],data} : 1280'b0))
                        $fatal(1,"isolation mask %h",mask);
                end
            end
            rst_n=0;
        end
        @(negedge clk);
        $display("SPINE_OK 256 masks");
        $finish;
    end
endmodule
