// Four inferred memories are externalized by Yosys, before memory_dff.
// Their read values are free inputs. The physical write ports, synchronous
// read registers, tag directory, reader and all arbitration remain in the DUT.
module weight_properties (
    input wire clk, rst_n, w_valid, w_slot, w_last, w_ok,
    input wire [31:0] w_epoch, w_tile,
    input wire [11:0] w_seq,
    input wire [95:0] w_data, mem_d0, mem_d1,
    input wire [15:0] w_scale, mem_s0, mem_s1,
    input wire lock_valid, lock_slot, release_lock,
    input wire [31:0] lock_epoch, lock_tile,
    input wire rd_en,
    input wire [11:0] rd_addr,
    output wire reset_ok, fault_ok, directory_ok, lock_ok, arbitration_ok,
    output wire write_ok, read_ok, ok
);
    wire w_ready, lock_match, locked;
    wire [3:0] w_fault;
    wire [95:0] rd_data;
    wire [15:0] rd_scale;
    wire [1:0] valid;
    wire [63:0] tag0, tag1;
    wire reader, writer;
    wire [11:0] cursor;
    wire [95:0] de0, de1, dw0, dw1;
    wire [15:0] se0, se1, sw0, sw1;
    wire [11:0] da0, da1, dra0, dra1;
    wire [8:0] sa0, sa1, sra0, sra1;
    ick_weight_store dut(
        .clk(clk), .rst_n(rst_n), .w_valid(w_valid), .w_ready(w_ready),
        .w_slot(w_slot), .w_epoch(w_epoch), .w_tile(w_tile), .w_seq(w_seq),
        .w_last(w_last), .w_ok(w_ok), .w_data(w_data), .w_scale(w_scale),
        .w_fault(w_fault), .lock_valid(lock_valid), .lock_slot(lock_slot),
        .lock_epoch(lock_epoch), .lock_tile(lock_tile), .lock_match(lock_match),
        .release_lock(release_lock), .locked(locked), .rd_en(rd_en),
        .rd_addr(rd_addr), .rd_data(rd_data), .rd_scale(rd_scale),
        .valid(valid), .tag0(tag0), .tag1(tag1),
        .reader(reader), .writer(writer), .cursor(cursor),
        .\bank[0].weights.WR_EN (de0), .\bank[1].weights.WR_EN (de1),
        .\bank[0].scales.WR_EN (se0), .\bank[1].scales.WR_EN (se1),
        .\bank[0].weights.WR_ADDR (da0), .\bank[1].weights.WR_ADDR (da1),
        .\bank[0].scales.WR_ADDR (sa0), .\bank[1].scales.WR_ADDR (sa1),
        .\bank[0].weights.WR_DATA (dw0), .\bank[1].weights.WR_DATA (dw1),
        .\bank[0].scales.WR_DATA (sw0), .\bank[1].scales.WR_DATA (sw1),
        .\bank[0].weights.RD_ADDR (dra0), .\bank[1].weights.RD_ADDR (dra1),
        .\bank[0].scales.RD_ADDR (sra0), .\bank[1].scales.RD_ADDR (sra1),
        .\bank[0].weights.RD_DATA (mem_d0), .\bank[1].weights.RD_DATA (mem_d1),
        .\bank[0].scales.RD_DATA (mem_s0), .\bank[1].scales.RD_DATA (mem_s1)
    );

    // Independent per-slot progress counters. Only 4096 is publishable,
    // 1..4095 is private staging, and reset or malformed input leaves zero.
    reg started = 0, fresh = 0;
    reg [12:0] n0, n1;
    reg [63:0] id0, id1, lease_id;
    reg [3:0] fault;
    reg held, owner;
    wire partial0 = n0 != 0 && n0 < 4096;
    wire partial1 = n1 != 0 && n1 < 4096;
    wire [12:0] next_word = partial0 ? n0 : partial1 ? n1 : 0;
    wire target = partial0 ? 0 : partial1 ? 1 : w_slot;
    wire [63:0] target_id = target ? id1 : id0;
    wire hit = rst_n && (lock_slot ? n1 : n0) == 4096 &&
               (lock_slot ? id1 : id0) == {lock_epoch, lock_tile};
    wire get_lock = !held && lock_valid && hit;
    wire protected0 = (held && !owner) || (get_lock && !lock_slot);
    wire protected1 = (held && owner) || (get_lock && lock_slot);
    wire ready = rst_n && !fault && !(target ? protected1 : protected0);
    wire take = w_valid && ready;
    wire head = next_word[2:0] == 0;
    wire last = next_word == 4095;
    wire [3:0] reason =
        w_seq != next_word ? 1 :
        w_last != last ? 2 :
        next_word != 0 && w_slot != target ? 6 :
        next_word != 0 && w_epoch != target_id[63:32] ? 3 :
        next_word != 0 && w_tile != target_id[31:0] ? 5 :
        head && (!w_scale || w_scale > 16'h7bff) ? 4 :
        last && !w_ok ? 7 : 0;
    wire put0 = take && !reason && !target;
    wire put1 = take && !reason && target;
    wire read = rst_n && held && rd_en;
    wire read_scale = read && rd_addr[2:0] == 0;
    reg [95:0] expected_data;
    reg [15:0] expected_scale;

    always @(posedge clk) begin
        fresh <= !rst_n;
        if (!rst_n) begin
            started <= 1;
            n0 <= 0;
            n1 <= 0;
            held <= 0;
            fault <= 0;
        end else begin
            if (held) held <= !release_lock;
            else if (get_lock) begin
                held <= 1;
                owner <= lock_slot;
                lease_id <= {lock_epoch, lock_tile};
            end
            if (take) begin
                fault <= reason;
                if (target) begin
                    n1 <= reason ? 0 : next_word + 1'b1;
                    if (!next_word) id1 <= {w_epoch, w_tile};
                end else begin
                    n0 <= reason ? 0 : next_word + 1'b1;
                    if (!next_word) id0 <= {w_epoch, w_tile};
                end
            end
        end
        // No output clearing is required on reset. A successful read on
        // the release edge still produces its registered response.
        expected_data <= read ? (owner ? mem_d1 : mem_d0) : rd_data;
        expected_scale <= read_scale ? (owner ? mem_s1 : mem_s0) : rd_scale;
    end

    assign reset_ok = (rst_n || (!lock_match && !w_ready && !(|{de0,de1,se0,se1}))) &&
        (!fresh || (started && !locked && !reader && !writer && !cursor && !valid && !w_fault));
    assign fault_ok = !started || (fault == w_fault && fault <= 7 && (!fault || !w_ready));
    assign directory_ok = !started || (
        n0 <= 4096 && n1 <= 4096 && !(partial0 && partial1) &&
        valid[0] == (n0 == 4096) && valid[1] == (n1 == 4096) &&
        (!n0 || tag0 == id0) && (!n1 || tag1 == id1) &&
        (fault || (cursor == next_word && (!next_word || writer == target))) &&
        lock_match == hit);
    assign lock_ok = !started || (locked == held &&
        (!held || (reader == owner && (owner ? n1 : n0) == 4096 &&
                   (owner ? id1 : id0) == lease_id)));
    assign arbitration_ok = !started || (w_ready == ready &&
        (!protected0 || !(|{de0,se0})) && (!protected1 || !(|{de1,se1})));
    assign write_ok = !started || (
        de0 == {96{put0}} && de1 == {96{put1}} &&
        se0 == {16{put0 && head}} && se1 == {16{put1 && head}} &&
        (!put0 || (da0 == w_seq && dw0 == w_data &&
                   (!head || (sa0 == w_seq[11:3] && sw0 == w_scale)))) &&
        (!put1 || (da1 == w_seq && dw1 == w_data &&
                   (!head || (sa1 == w_seq[11:3] && sw1 == w_scale)))));
    assign read_ok = !started || (
        rd_data == expected_data && rd_scale == expected_scale &&
        (!read || (owner ? dra1 : dra0) == rd_addr) &&
        (!read_scale || (owner ? sra1 : sra0) == rd_addr[11:3]));
    assign ok = reset_ok && fault_ok && directory_ok && lock_ok &&
                arbitration_ok && write_ok && read_ok;
endmodule
