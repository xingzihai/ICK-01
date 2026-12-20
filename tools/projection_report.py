"""Cross-check evidence for a single RTL revision, independently of build/."""
from hashlib import sha256
import json
from .projection_rtl import ROOT,sources_digest
from .projection_sta import SDC,TCL,digest
from .projection_synth import LIB_SHA
from .projection_budget import report as budget

RESULTS=ROOT/'results'


def require(ok,reason):
    if not ok:
        raise ValueError(reason)


def assemble():
    seen={}
    def load(name):
        path=RESULTS/(name+'.json')
        data=path.read_bytes()
        seen[path.name]=sha256(data).hexdigest()
        return json.loads(data)
    def proj(key):
        return load('projection_'+key)
    rtl=sources_digest()
    m=proj('mapped')
    net=m['netlist_sha256']
    require(m['rtl_sha256']==rtl and m['liberty_sha256']==LIB_SHA and m['ram_bits']==0,
            'stale RTL or library, or storage omitted')
    fixture=proj('fixtures')
    require(fixture['count']==24 and fixture['probe_sha256']==digest(ROOT/'examples/probe.txt')
            and fixture['lock_sha256']==digest(ROOT/'configs/qwen3-8b.json'),'fixture revision')
    gate_count=0
    matched=0
    for dataset,n in [('synthetic',8),('real',24)]:
        iv,vl,gate=[proj(f'{dataset}_{key}') for key in ('iverilog','verilator','gate')]
        for sim,d,count in [('iverilog',iv,n),('verilator',vl,n),('gate',gate,2)]:
            require(d['sim']==sim and d['rtl_sha256']==rtl and d['matched_fp32']==count*64
                    and len(d['timing'])==count and d['cycles_no_stalls']==4121,
                    f'incomplete or stale {dataset} {sim}')
            for i,t in enumerate(d['timing']):
                require(t['tile']==i and t['cycles']==4121+t['input_bubbles']+t['output_stalls']
                        and (t['cycles']==4121 if i%2==0 else t['output_stalls']>=17),
                        'schedule or stall coverage changed')
        require(iv['output_fp32_sha256']==vl['output_fp32_sha256'] and iv['timing']==vl['timing'],
                'RTL simulators disagree')
        require(gate['netlist_sha256']==net,'stale gate result')
        if dataset=='real':
            require(iv['output_fp32_sha256']==fixture['output_fp32_sha256'],'real output changed')
            gate_hash=gate['output_fp32_sha256']
        gate_count+=gate['matched_fp32']
        matched+=iv['matched_fp32']
    activity=proj('activity')
    require(activity['rtl_sha256']==rtl and activity['netlist_sha256']==net
            and activity['liberty_sha256']==LIB_SHA and activity['output_fp32_sha256']==gate_hash
            and activity['matched_fp32']==128
            and not any(x['excluded_unknown_pin_intervals'] for x in activity['phases'].values()),
            'activity window or netlist identity')
    timing=proj('timing')
    screen,stretch=timing['runs']
    require(timing['netlist_sha256']==net and timing['liberty_sha256']==LIB_SHA
            and timing['sdc_sha256']==digest(SDC) and timing['tcl_sha256']==digest(TCL)
            and screen['period_ns']==4 and stretch['period_ns']==1
            and screen['setup']['met'] and screen['hold']['met'] and screen['slew_report_empty']
            and screen['tns_ns']==0 and timing['non_clock_inputs']==800 and timing['outputs']==171,
            'incomplete constraints or 4ns timing screen failed')
    fault=proj('faults')
    formal=proj('formal')
    for manifest in (fault['source_sha256'],formal['sha256']):
        for name,expected in manifest.items():
            require(digest(ROOT/name)==expected,'stale evidence for '+name)
    require(fault['cases']==fault['recovery_tiles']==64 and not fault['rejected_tile_publications']
            and len(fault['outcomes'])==9 and fault['recovery_fp32_comparisons']==4096,'fault coverage')
    proof=formal['safety']
    require(proof['unbounded_safety'] and proof['base_case']==proof['induction_step']=='pass'
            and len(proof['invariants'])==5 and formal['simulation_witness']['faults']==list(range(1,9)),
            'formal coverage')
    checks={}
    for name,key,minimum in [('fadd','vectors',285872),('fmul','cases',368932),('dot_scale','verified',63606)]:
        r=load(name)
        require(r['rtl_sha256']==digest(ROOT/f'rtl/ick_{name}.sv') and r[key]>=minimum
                and not r.get('mismatches',0),'scalar regression '+name)
        checks[name]=r[key]
    require(proj('budget')==budget(),'stale budget')
    return dict(version='0.4',scope='prelayout W6A8 projection block',
                status='block regression passed',production_qualified=False,rtl_sha256=rtl,
                netlist_sha256=net,scalar_checks=checks,fp32_per_rtl_simulator=matched,
                gate_fp32=gate_count,controller_proof='safety only, abstract datapath',
                fault_and_reset_cases=fault['cases'],period_ns=screen['period_ns'],
                setup_ns=screen['setup']['slack_ns'],hold_ns=screen['hold']['slack_ns'],
                one_ns_setup_ns=stretch['setup']['slack_ns'],
                evidence_sha256=seen)


if __name__=='__main__':
    record=assemble()
    (RESULTS/'projection_summary.json').write_text(json.dumps(record,indent=2)+'\n')
    print(record['status'],record['fp32_per_rtl_simulator'],'FP32 values per RTL simulator')
