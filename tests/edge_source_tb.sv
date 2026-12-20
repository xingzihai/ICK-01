`timescale 1ns/1ps
module edge_source_tb;
    reg clk=0,rst_n=0,s_valid=0,a_ready=0;
    wire s_ready,a_valid;
    reg [31:0] s_epoch=0,s_window=0;
    reg [5:0] s_count=0;
    reg [9:0] s_seq=0;
    reg s_last=0,s_ok=0;
    reg [1023:0] s_data=0;
    reg [255:0] s_scale=0;
    wire [31:0] a_epoch,a_window;
    wire [5:0] a_count;
    wire [9:0] a_seq;
    wire a_last,a_ok;
    wire [1023:0] a_data;
    wire [255:0] a_scale;
    ick_edge_source dut(.*);

    wire [81:0] a_meta={a_epoch,a_window,a_count,a_seq,a_last,a_ok};
    reg [81:0] meta;
    reg [1023:0] data;
    reg [255:0] scale;
    reg [1023:0] prior_in=0;
    reg [255:0] prior_scale=0;
    reg pending=0,initialized=0;
    integer cycles,accepted,delivered,canceled,blocked,idle,updates;
    integer in_d,in_s,out_d,out_s,idle_out,nonhead_out;
    reg [31:0] rng=32'h9f36a751;

    task automatic clear_stats;
        begin
            cycles=0; accepted=0; delivered=0; canceled=0; blocked=0; idle=0; updates=0;
            in_d=0; in_s=0; out_d=0; out_s=0; idle_out=0; nonhead_out=0;
        end
    endtask
    task automatic advance_rng;
        begin
            rng=rng^(rng<<13); rng=rng^(rng>>17); rng=rng^(rng<<5);
        end
    endtask
    task automatic beat(input integer index);
        integer j;
        begin
            s_epoch=32'h912aa304+(index/256);
            s_window=32'h634f0001+(index/256);
            s_count=1+((index/256)%8);
            s_seq=index%256;
            s_last=s_seq==255;
            s_ok=(index!=511);
            for (j=0;j<32;j=j+1) begin
                advance_rng();
                s_data[32*j+:32]=rng;
            end
            if (s_seq[2:0]==0) begin
                for (j=0;j<8;j=j+1) begin
                    advance_rng();
                    s_scale[32*j+:32]={8'h3f,rng[23:0]};
                end
            end else s_scale=~s_scale;
        end
    endtask
    task automatic noise;
        begin
            s_valid=0;
            s_epoch=~s_epoch; s_window=~s_window; s_count=~s_count;
            s_seq=~s_seq; s_last=~s_last; s_ok=~s_ok;
            s_data=~s_data; s_scale=~s_scale;
        end
    endtask

    task automatic tick;
        reg push,pop,head;
        reg [1023:0] old_data;
        reg [255:0] old_scale;
        integer d,s;
        begin
            #3;
            if (a_valid!==(pending && rst_n) || s_ready!==(rst_n && (!pending || a_ready)))
                $fatal(1,"handshake cycle %0d",cycles);
            if (initialized && {a_meta,a_data,a_scale}!=={meta,data,scale})
                $fatal(1,"pre-edge payload cycle %0d",cycles);
            push=s_valid && s_ready;
            pop=a_valid && a_ready;
            head=push && s_seq%8==0;
            cycles=cycles+1;
            accepted=accepted+push;
            delivered=delivered+pop;
            blocked=blocked+(a_valid && !a_ready);
            idle=idle+(!s_valid);
            updates=updates+head;
            canceled=canceled+(pending && !rst_n);
            old_data=a_data; old_scale=a_scale;
            // Score one queue entry. Retire the old transaction before
            // accepting its replacement, including simultaneous pop/push.
            if (pop || !rst_n) pending=0;
            if (push) begin
                if (pending) $fatal(1,"queue overflow");
                pending=1;
                meta={s_epoch,s_window,s_count,s_seq,s_last,s_ok};
                data=s_data;
                if (head) scale=s_scale;
            end
            clk=1; #3;
            if (a_valid!==(rst_n && pending)) $fatal(1,"occupancy");
            if ((initialized || push) && {a_meta,a_data,a_scale}!=={meta,data,scale})
                $fatal(1,"post-edge payload cycle %0d",cycles);
            // Ignore the undefined initial register image for both traces.
            if (initialized) begin
                in_d=in_d+$countones(s_data^prior_in);
                in_s=in_s+$countones(s_scale^prior_scale);
                d=$countones(a_data^old_data);
                s=$countones(a_scale^old_scale);
                out_d=out_d+d; out_s=out_s+s;
                if (!push) idle_out=idle_out+d+s;
                if (push && !head) nonhead_out=nonhead_out+s;
            end
            prior_in=s_data; prior_scale=s_scale;
            if (head) initialized=1;
            clk=0; #4;
        end
    endtask

    task automatic summarize(input string label);
        begin
            if (pending || accepted!=delivered+canceled || idle_out || nonhead_out)
                $fatal(1,"trace accounting %s",label);
            $display("SOURCE %s %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
                     label,cycles,accepted,delivered,canceled,blocked,idle,updates,
                     in_d,in_s,out_d,out_s,idle_out,nonhead_out);
            clear_stats();
        end
    endtask

    integer i;
    reg taken;
    initial begin
        clear_stats();
        tick(); rst_n=1; clear_stats();
        a_ready=1; s_valid=1;
        for (i=0;i<256;i=i+1) begin
            beat(i); tick();
            if (delivered!=i || accepted!=i+1) $fatal(1,"throughput");
        end
        noise(); tick(); summarize("full_rate");

        // Every invalid beat toggles every bus bit, even scale bits.
        for (i=0;i<512;i=i+1) begin
            a_ready=i[0]; noise(); tick();
        end
        summarize("idle");

        // Upstream does not change a valid beat until it is accepted.
        i=0;
        while (i<2048) begin
            advance_rng();
            a_ready=rng[2] || rng[3];
            if (!s_valid) begin
                if (rng[0] || rng[1]) begin
                    beat(i); s_valid=1;
                end else noise();
            end
            #1; taken=s_valid && s_ready; tick();
            if (taken) begin i=i+1; s_valid=0; end
            if (cycles>20000) $fatal(1,"no progress");
        end
        a_ready=1; noise(); tick(); summarize("random");

        // Cancel a full entry and an unaccepted replacement on reset.
        a_ready=0; s_valid=1; beat(0); tick();
        beat(1); repeat(8) tick();
        rst_n=0; a_ready=1; tick();
        rst_n=1; noise(); tick();
        s_valid=1; beat(256); tick();
        noise(); tick(); summarize("cancel");
        $finish;
    end
endmodule
