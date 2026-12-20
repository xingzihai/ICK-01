"""A matched SG13G2 experiment removing selected PE feedback multiplexers."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import os
import re

from .pipe_reduce import LIB,CORNERS,run,ROOT,require,digest,IVL
from .shared_common import OUT,write
from .pe_synth import ABC
from .silicon_map import areas

BUILD=ROOT/'build/pipe/lean'
RTL=ROOT/'rtl/ick_pipe_projection.sv'
LANE=ROOT/'rtl/pe04.sv'
FP=ROOT/'rtl/ick_pipe_reduce.sv'
TOP='ick_projection'
LEAN=BUILD/'ick_pipe_projection_lean.sv'
TB=ROOT/'tests/pipe_lean_tb.sv'
FORMAL=ROOT/'tests/pipe_lean_proof.sv'
SDC=ROOT/'constraints/pipe_pe.tcl'
FIXTURE=ROOT/'build/shared/real.npz'
PRIOR=OUT/'pipe_map.json'


def generate():
    s=RTL.read_text()
    for enable,register in [('accept','product[j]'),('valid[0]','quad[j]')]:
        before=f'always @(posedge clk) if ({enable}) {register} <='
        require(s.count(before)==1,'projection source changed')
        s=s.replace(before,f'always @(posedge clk) {register} <=')
    return s


def synth(name):
    d=BUILD/name
    d.mkdir(exist_ok=True,parents=True)
    def rel(p):
        return '"'+os.path.relpath(p,d)+'"'
    files=[LANE,FP,RTL if name=='base' else LEAN]
    lib=rel(LIB['typ'])
    (d/'map.abc').write_text(ABC+'\n')
    (d/'abc.constr').write_text('set_driving_cell sg13g2_buf_2\nset_load 6.0\n')
    ys=['read_verilog -sv '+' '.join(map(rel,files)),
        f'synth -top {TOP} -flatten -run :fine','opt -fast -full','memory_map','opt -full',
        'techmap','opt -fast','check -assert','select -assert-none t:$mem_v2',
        f'dfflibmap -liberty {lib}',f'abc -script map.abc -liberty {lib} -constr abc.constr',
        'clean','hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO',
        f'stat -liberty {lib}','write_json mapped.json',
        'write_verilog -noattr -nohex -nodec -noexpr netlist.v']
    (d/'map.ys').write_text('\n'.join(ys)+'\n')
    run(d,'map.log',['yosys','-s','map.ys'])


def sta(name):
    d=BUILD/name
    # OpenSTA 2.0 rejects concatenated assignment targets. Rewrite from
    # the same mapped JSON using Yosys's scalar left-hand-side mode.
    run(d,'sta_emit.log',['yosys','-p',
        'read_json mapped.json; write_verilog -simple-lhs -noattr -nohex -nodec -noexpr timing.v'])
    constraints='create_clock '+SDC.read_text().split('create_clock ',1)[1].split('add_global_connection',1)[0]
    require('-period 10 ' in constraints and 'set_load 0.025' in constraints,'changed PE interface')
    for c,period in [(s,10) for s in CORNERS]+[('slow',6)]:
        tag=f'{c}_{period}'
        (d/(tag+'.tcl')).write_text(f"""read_liberty "{LIB[c]}"
read_verilog timing.v
link_design {TOP}
{constraints.replace('-period 10 ',f'-period {period} ')}
check_setup -verbose
report_checks -path_delay min_max -digits 5 -fields {{slew capacitance}}
puts SLEW_CHECK
report_check_types -max_transition -all_violators -digits 5
puts STA_DONE
""")
        run(d,tag+'.log',['sta','-no_init','-no_splash','-exit',tag+'.tcl'])


def stage(source,name):
    text=source.read_text()
    valid=text[text.index('        if (!rst_n) valid <= 0;'):text.index('        ends <=')]
    block=text[text.index('        reg signed [13:0] product'):text.index('        wire signed [16:0] x=')]
    booth='booth6_lane m(.w(weights[6*j+:6]),.a(acts[t*128+8*j+:8]),.y(value));'
    require(block.count(booth)==1 and 'else if (valid[1]) begin' in text,'changed observation boundary')
    block=block.replace(booth,'assign value=values[14*j+:14];')
    return f"""module stage_{name}(
        input wire clk,rst_n,accept,input wire [223:0] values,
        output wire [223:0] p,output wire [63:0] q,output reg [2:0] valid);
    always @(posedge clk) begin
{valid}    end
{block}
    for(genvar a=0;a<16;a=a+1) assign p[14*a+:14]=product[a];
    for(genvar b=0;b<4;b=b+1) assign q[16*b+:16]=quad[b];
endmodule
"""


def prove():
    d=BUILD/'proof'
    d.mkdir(parents=True,exist_ok=True)
    (d/'stages.sv').write_text(stage(RTL,'base')+stage(LEAN,'lean'))
    script=f"""read_verilog -sv stages.sv "{os.path.relpath(FORMAL,d)}"
prep -top pipe_lean_proof -flatten
opt -full
check -assert
sat -seq 3 -prove-skip 2 -prove ok 1 -verify -timeout 45
sat -seq 3 -set-at 1 rst_n 0 -prove-skip 1 -prove ok 1 -verify -timeout 45
"""
    (d/'proof.ys').write_text(script)
    log=run(d,'proof.log',['yosys','-s','proof.ys'])
    require(log.count('SAT proof finished - no model found: SUCCESS!')==2,'proof failure')
    return dict(unconstrained_window_edges=3,reset_prefix=True,lane_products=16,
                stages_sha256=digest(d/'stages.sv'),script_sha256=digest(d/'proof.ys'))


def simulate():
    from .shared_fixtures import load
    from .shared_bench import packets
    d=BUILD/'sim'
    d.mkdir(parents=True,exist_ok=True)
    f=load(FIXTURE)
    packets(d,f)
    words=[bytes.fromhex(s)[::-1] for s in (d/'w.hex').read_text().splitlines()[:4096]]
    acts=[bytes.fromhex(s)[::-1] for s in (d/'a.hex').read_text().splitlines()[:256]]
    with (d/'packets.hex').open('w') as stream:
        for k,w in enumerate(words):
            a=acts[k%256]
            packet=w[:12]+a[:64]+w[12:]+a[128:144]
            require(len(packet)==94,'PE input packet')
            print(packet[::-1].hex(),file=stream)
    (d/'expected.hex').write_text(''.join(row.tobytes()[::-1].hex()+'\n'
        for row in f[-1][0,:4,:].T))
    candidate=d/'lean_projection.sv'
    candidate.write_text(LEAN.read_text().replace('module ick_projection (','module lean_projection ('))
    run(d,'compile.log',['iverilog',*(['-B'+str(IVL)] if IVL.exists() else []),'-g2012',
        '-s',TB.stem,'-o','sim',LANE,FP,RTL,candidate,TB])
    log=run(d,'sim.log',['vvp','-N',*(['-M'+str(IVL)] if IVL.exists() else []),'sim'])
    labels='mode cycles sent taken bubbles stalls samples base_flips lean_flips'.split()
    cases=[dict(zip(labels,map(int,s.split()[1:]),strict=True)) for s in log.splitlines() if s.startswith('TILE ')]
    return dict(cases=cases,packets_sha256=digest(d/'packets.hex'),golden_sha256=digest(d/'expected.hex'),
                fixture_sha256=digest(FIXTURE))


def mapped(name):
    d=BUILD/name
    m=json.loads((d/'mapped.json').read_text())['modules'][TOP]
    counts=Counter(c['type'] for c in m['cells'].values())
    targets={b for k,v in m['netnames'].items()
             if re.fullmatch(r'dot\[\d\]\.(product|quad)\[\d+\]',k) for b in v['bits']}
    ff={}
    graph={}
    for c in m['cells'].values():
        pins=c['connections']
        if c['type'].startswith('sg13g2_df'):
            ff[pins['Q'][0]]=pins['D'][0]
        else:
            out,=[p for p in pins if p in ('X','Y','L_HI','L_LO')]
            graph[pins[out][0]]=[b for p in pins if p!=out for b in pins[p]]
    require(len(targets)==1152 and targets<=set(ff),'missing pipeline bits')
    feedback=0
    for q in targets:
        stack=[ff[q]]
        seen=set()
        while stack:
            b=stack.pop()
            if b in seen: continue
            seen.add(b)
            stack.extend(graph.get(b,()))
        feedback+=q in seen
    units=areas()
    area=round(sum(units[k]*n for k,n in counts.items()),4)
    stat=float(re.findall(r'Chip area for module .*?:\s*([.\d]+)',(d/'map.log').read_text())[-1])
    require(abs(area-stat)<.001,'cell area')
    verilog=(d/'timing.v').read_text()
    aliases={i:q.replace(chr(92),'').replace(' ','') for i,q in
        re.findall(r'sg13g2_dfrbpq_\d+ (\S+) \(\n[^\n]+\n[^\n]+\n\s+.Q\((.+?)\),',verilog)}
    paths={}
    for key in ('typ_10','slow_10','fast_10','slow_6'):
        text=(d/(key+'.log')).read_text()
        require('STA_DONE' in text and not re.search('Warning:|Error:',text),'STA errors')
        timing={}
        for start,end,delay,slack in re.findall(
            r'Startpoint: (\S+).*?Endpoint: (\S+).*?Path Type: (max|min).*?'
            r'([-.\d]+)\s+slack \((?:MET|VIOLATED)\)',text,re.S):
            timing['setup' if delay=='max' else 'hold']=dict(
                start=aliases.get(start,start),end=aliases.get(end,end),slack_ns=float(slack))
        require(len(timing)==2,'unconstrained STA')
        timing['slew_violations']=text.split('SLEW_CHECK')[1].count('(VIOLATED)')
        paths[key]=timing
    return dict(cells=dict(sorted(counts.items())),count=sum(counts.values()),dffs=len(ff),
                logic_um2=area,feedback_bits=feedback,timing=paths,
                outputs={k:digest(d/k) for k in ['mapped.json','timing.v','map.ys','map.abc','abc.constr']})


def sources():
    return {str(p.relative_to(ROOT)):digest(p) for p in (
        RTL,FP,LANE,TB,FORMAL,SDC,Path(__file__).resolve(),PRIOR,OUT/'shared_fixtures.json',
        ROOT/'tools/pipe_reduce.py',ROOT/'tools/pe_synth.py',ROOT/'tools/shared_bench.py',
        ROOT/'tools/shared_fixtures.py',ROOT/'tools/array_dispatch.py')}


def analyze(raw):
    base,lean=raw['base'],raw['lean']
    prior=json.loads(PRIOR.read_text())['pe']
    require(base['cells']==prior['cells'] and base['logic_um2']==prior['logic_um2'],'baseline changed')
    require(base['dffs']==lean['dffs']==5381 and base['feedback_bits']==1152 and
            lean['feedback_bits']==0,'feedback cone')
    require(raw['simulation']['fixture_sha256']==json.loads((OUT/'shared_fixtures.json').read_text())['npz_sha256'],
            'fixture identity')
    cases=raw['simulation']['cases']
    require([c['mode'] for c in cases]==[0,1,2,3] and
            all(c['sent']==4096 and c['taken']==16 for c in cases) and
            all(c['bubbles']==1427 and c['stalls']==19 for c in cases[1:]),'simulation coverage')
    require(cases[1]['base_flips']==cases[1]['lean_flips'] and cases[2]['base_flips']<cases[2]['lean_flips'],
            'activity coverage')
    require(raw['rtl_sha256']==sha256(generate().encode()).hexdigest(),'candidate source')
    area=base['logic_um2']-lean['logic_um2']
    return dict(source_sha256=sources(),raw=raw,
                saved_cells=base['count']-lean['count'],saved_um2=round(area,4),
                saved_percent=round(100*area/base['logic_um2'],6),saved_mm2_for_16=round(16*area/1e6,9),
                changing_bubble_extra_pct=round(100*(cases[2]['lean_flips']/cases[2]['base_flips']-1),5),
                matched_fp32=256,distinct_fp32=64,includes_placement=False,measured_power=False,
                integrated=False,signoff=False)


def collect(sim):
    return analyze(dict(base=mapped('base'),lean=mapped('lean'),proof=prove(),simulation=sim,
                        libraries={k:digest(p) for k,p in LIB.items()},rtl_sha256=digest(LEAN)))


def verify_lean(r):
    require(sha256(json.dumps(r['raw'],sort_keys=True).encode()).hexdigest()==
            'a76b1e973afb9f61b68e47c5d57c385de0d69d9970fccd29bc6ed09d6682eefd',
            'unexpected matched STA, proof or activity data')
    require(r==analyze(r['raw']),'stale PE experiment')
    return True


if __name__=='__main__':
    before=sources()
    BUILD.mkdir(parents=True,exist_ok=True)
    LEAN.write_text(generate())
    for variant in ('base','lean'):
        synth(variant)
        sta(variant)
    result=collect(simulate())
    require(before==sources(),'experiment inputs changed')
    verify_lean(result)
    write(OUT/'pipe_lean.json',result)
    print('saved um2 per PE',result['saved_um2'])
