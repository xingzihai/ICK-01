"""Exercise the extra reservation edge without editing frozen v0.9 vectors."""
from . import pipe_bench as old
import json
from .spine_flow import ROOT, WORK, RTL, OUT, require

BASE = ROOT/'tests/pipe_tb.sv'
FILES = [*old.FILES[:-1],RTL]


def testbench():
    s=BASE.read_text()
    changes=[
        ('ick_pipe_array dut', 'ick_spine_array dut'),
        ('w_valid[c] || dut.cluster', 'dut.cluster[c].lane.w_valid || dut.cluster'),
        ('''            granted=mask & local_match;
            @(negedge clk); cmd_valid=0; cmd_mask=~mask;''',
         '''            @(negedge clk); cmd_valid=0; cmd_mask=~mask;
            // Host is free to overwrite ALL inputs immediately after acceptance.
            cmd_slot=~cmd_slot; cmd_tile=~tiles; cmd_epoch=~E;
            cmd_window=~tag; cmd_count=0;
            if (!busy || !dut.dispatch || dut.grant!==mask || dut.admitting ||
                dut.locks!==0 || dut.a_read || group_commit || |out_valid)
                $fatal(1,"capture reservation");
            @(posedge clk);
            if (bad_tags!=0 && w_ready!==0) $fatal(1,"dispatch reservation");
            granted=mask & local_match;
            @(negedge clk); cmd_tile=tiles;'''),
        ('ticks=2;', 'ticks=3;'), ('ticks>38','ticks>39'),
        ('ticks==2 || ticks>13','ticks==3 || ticks>14'),
        ('if (req1) begin\n                    idx=wave', '''if (dut.west!==((|(mask & 8'h33)) ? dut.bus : 1280'b0) ||
                    dut.east!==((|(mask & 8'hcc)) ? dut.bus : 1280'b0))
                    $fatal(1,"inactive branch not isolated");
                if (req1) begin
                    idx=wave'''),
        ('// Cancel on the first pending', '''// Cancel with a grant pending, before any slot is locked.
        cmd_valid=1; cmd_mask=8'hff; cmd_slot=8'haa;
        @(negedge clk);
        if (!dut.dispatch || dut.grant!==8'hff) $fatal(1,"no grant before reset");
        reset();
        if (dut.dispatch || dut.admitting || dut.grant!==0) $fatal(1,"grant survived reset");
        fill(2,4,1,0);
        $display("CAPTURE_RESET_OK");
        // Cancel on the first pending''')]
    for before,after in changes:
        require(s.count(before)==1,'testbench anchor '+before)
        s=s.replace(before,after)
    return s


def validate(r):
    baseline=json.loads((OUT/'pipe_bench.json').read_text())
    for key in ('array','cross'):
        expected=baseline[key]
        for row in expected['jobs']:
            for field in ('first','last_take','cycles'):
                row[field]+=1
            if key=='array' and row['job']==12:  # forced scan
                for field in ('compute_edges','activation_edges','weight_edges'):
                    row[field]+=8
        require(r[key]==expected,'legacy reference or event mismatch '+key)


def run():
    folder=WORK/'rtl'
    folder.mkdir(exist_ok=True,parents=True)
    tb=folder/'pipe_tb.sv'
    tb.write_text(testbench())
    # Bind the original packet and reference harness only for the duration of this run.
    saved=old.BUILD,old.TB,old.FILES
    old.BUILD,old.TB,old.FILES=folder,tb,FILES
    try:
        fixture=old.base.load(old.base.FIXTURE)
        result={}
        for short,key in [(False,'array'),(True,'cross')]:
            old.simulate(short)
            result[key]=old.evidence(short,fixture)
            (folder/'replay.json').write_text(json.dumps(result,indent=2))
        require('CAPTURE_RESET_OK' in (folder/'full/run.log').read_text(),'capture reset missing')
        validate(result)
    finally:
        old.BUILD,old.TB,old.FILES=saved


if __name__=='__main__':
    run()
