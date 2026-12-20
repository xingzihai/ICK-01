"""Extract the top experiments or check the frozen record without EDA dependencies."""
import argparse
import json
import re
from collections import Counter
from . import spine_flow as flow, spine_bench as bench, spine_energy as energy
from .pipe_flow import (PVT, BUILD, CON, ROOT, OUT, require, digest, field, write,
                        boundaries, connected, routing, CORNER_V_C_C)
from .pipe_report import check_screen
from .silicon_links import compare, read, exceptions
from .silicon_map import areas, VENDOR

REPORT=OUT/'spine.json'
RUNS=('control','refined','margin','candidate','compact','offset')
SPLIT={'candidate','compact','offset'}


def sources():
    files=[ROOT/'ick/spine.py',*bench.FILES,bench.BASE,ROOT/'rtl/ick_pipe_array.sv',ROOT/'configs/sg13g2.json']
    files.extend(ROOT/'tools'/(name+'.py') for name in (
        'spine_flow','spine_report','spine_bench','spine_energy','pipe_bench','pipe_flow',
        'pipe_report','pipe_map','silicon_links','silicon_flow','silicon_map','silicon_rtl'))
    files.extend(CON/(name+'.tcl') for name in (
        'spine_route','spine_eco','spine_paths','pipe_floor','pipe_place','pipe_pins','pipe_top_pins',
        'pipe_common','pipe_pvt','pipe_route','pipe_pg','pipe_bus','pipe_paths','silicon_empty'))
    files.extend(OUT/(name+'.json') for name in ('pipe_flow','pipe_map','pipe_bench','pipe_bus'))
    return {str(p.relative_to(ROOT)):digest(p) for p in files}


def timing(part,stage,corner,static):
    log=(BUILD/part/(stage+'_'+corner+'.log')).read_text()
    require(log.rstrip().endswith(f'SCREEN_DONE fabric {stage} {corner}'),'incomplete STA')
    blocks=dict(re.findall(r'^BEGIN (\w+)\n(.*?)^END \1$',log,re.M|re.S))
    unconstrained=exceptions(blocks.pop('UNCONSTRAINED'),static)
    require(set(blocks)=={'min_delay','max_delay','min_pulse_width','min_period','max_slew',
            'max_capacitance','clock_gating_setup','clock_gating_hold'},'missing path class')
    counts={}
    for key,body in blocks.items():
        counts[key]=len(re.findall(r'\s-?\d+\.\d+ *(?:\(VIOLATED\))? *$',body,re.M))
    paths={}
    for kind,body in zip(('setup','hold'),log.split('Startpoint: ')[1:],strict=True):
        paths[kind]=dict(start=body.split()[0],end=field(r'^Endpoint: (\S+)',body,str),
            slack_ns=field(r'^ *(-?[\d.]+) +slack \(',body,float),
            buffer_steps=len(re.findall(r'\(sg13g2_buf_\d+\)',body)))
    return dict(period_ns=10,paths=paths,setup_tns_ns=field(r'^tns ([-.\d]+)',log,float),
                setup_skew_ns=field(r'^([-.\d]+) setup skew',log,float),
                hold_skew_ns=field(r'^([-.\d]+) hold skew',log,float),
                violations=counts,unconstrained=unconstrained)


def coverage(directory,stage,static):
    return {corner:timing(directory,stage,corner,static) for corner in PVT}


def probes(d,corner):
    text=(d/f'probe_{corner}.log').read_text()
    require(text.rstrip().endswith('PROBES_DONE'),'incomplete probes')
    result={}
    for name,kind,body in re.findall(r'^CHECK (\w+) (max|min)\n(.*?)^FINISHED',text,re.M|re.S):
        key='setup' if kind=='max' else 'hold'
        result.setdefault(name,{})[key]=field(r'^ *(-?[\d.]+) +slack \(',body,float)
    return result


def extract(name):
    d=flow.WORK/name
    split=name in SPLIT
    original=json.loads((OUT/'pipe_flow.json').read_text())
    if name in ('control','refined'):
        require(digest(d/'placed.def')==original['outputs']['fabric/placed.def'],'placement changed')
    # Global routing appends a gcell grid without moving placed instances.
    def placement(f):
        return b''.join(line for line in f.read_bytes().splitlines(keepends=True)
                        if not line.startswith(b'GCELLGRID '))
    require(placement(d/'placed.def')==placement(d/'global.def'),'route placement mismatch')
    log=(d/'route.log').read_text()
    require(log.rstrip().endswith('PART_GR_DONE'),'incomplete route')
    links,static=compare(d,'global')
    _,child=compare(BUILD/'lane','global')
    require(child.get('w_fault[3]')=='sg13g2_tielo','lane changed')
    cells,pins=read(d/'floor.def')
    for i in range(8):
        terminal=f'w_fault[{4*i+3}]'
        require(pins[terminal]==pins[f'cluster[{i}].lane/w_fault[3]'],'W fault not constant')
        static[terminal]='child_tielo'
    count=Counter(cells.values())
    require(count['ick_pipe_lane']==8 and count[VENDOR[0].stem]==20,'top shape')
    pvt=coverage(d,'global',static)
    check_screen(pvt)
    folder=d if name in SPLIT or name=='margin' else flow.FAB
    floor=(folder/'floor.log').read_text()
    require('FLOOR_DONE' in floor and 'PART_PLACED' in (folder/'place.log').read_text()
            and 'Number of I/O w/o sink    0' in floor,'incomplete placement')
    repair=0
    limited=False
    if name=='candidate':
        eco=(d/'eco.log').read_text()
        require('ECO_DONE' in eco,'unfinished hold repair')
        limited='HOLD_LIMIT_REACHED RSZ-0060' in eco
        require(eco.count('[ERROR')==int(limited),'unexpected ECO failure')
        repair=field(r'Inserted (\d+) hold buffers',eco,int)
    require('CAPS_DONE' in (d/'bus.log').read_text(),'incomplete capacitance extraction')
    route=routing(log)
    placed,_=read(d/'global.def')
    library=areas()
    def area(c):
        return round(sum(library[v] for v in c.values() if v.startswith('sg13g2_')),4)
    files=['placed.def','placed.v','floor.def','route.log','global.def','global.odb','partition.lef','fabric.guide','caps.tsv',
           'bus.log','VDD.log','VSS.log']+[s+'_'+c+'.log' for c in PVT for s in ('paths','global','probe')]
    if name=='refined':
        files+=['route.tcl']
    if split or name=='margin':
        files+=['place.log','floor.log','netlist.v','mapped.json','floor.tcl','place.tcl']
    if name=='candidate':
        files+=['eco.log','map.ys','cells.v']
    return dict(routing=route,links=links,pvt=pvt,groups={p:boundaries(d,p) for p in PVT},
                probe={p:probes(d,p) for p in PVT},grid=connected(d),via_warnings=floor.count('PDN-0110'),hold_buffers=repair,
                hold_limit_reached=limited,
                mapped_top_logic_um2=area(cells),placed_top_logic_um2=area(placed),
                outline_dbu=list(map(int,re.search(r'DIEAREA \( 0 0 \) \( (\d+) (\d+) \)',
                                  (d/'placed.def').read_text()).groups())),
                bus=energy.extract(d,split),hashes={f:digest(d/f) for f in files})


def summarize(rec):
    require(rec['sources']==sources() and rec['corners']==CORNER_V_C_C,'source or corner drift')
    bench.validate(rec['rtl'])
    reference=json.loads((OUT/'pipe_flow.json').read_text())
    prior=json.loads((OUT/'pipe_bus.json').read_text())
    runs=rec['runs']
    require(set(runs)==set(RUNS),'missing matched runs')
    require(runs['control']['hashes']['placed.def']==reference['outputs']['fabric/placed.def'],
            'wrong baseline')
    require(runs['refined']['hashes']['placed.def']==runs['control']['hashes']['placed.def'],
            'placement changed for refinement')
    require(runs['margin']['hashes']['netlist.v']==reference['outputs']['fabric/netlist.v'],
            'margin netlist mismatch')
    rows={}
    for name,d in runs.items():
        check_screen(d['pvt'])
        require((name=='candidate')==(d['hold_buffers']>0) and
                (name=='candidate' or not d['hold_limit_reached']),'hold repair attribution')
        require(d['outline_dbu']==[11808000,6955200] and d['grid'] and not d['links']['mismatches']
                and d['links']['pins_checked']>=49154,'layout or connections')
        require(all(re.fullmatch(r'[0-9a-f]{64}',h) for h in d['hashes'].values()),'artifact identity')
        require(d['hashes']['partition.lef']==reference['outputs']['fabric/partition.lef'],'abstract mismatch')
        require(0 < d['mapped_top_logic_um2'] < d['placed_top_logic_um2'],'area accounting')
        r=d['routing']
        layers=r['layers']
        require(r['macros']==28 and len(layers)==6 and
                sum(v['overflow'] for k,v in layers.items() if k!='Total')==layers['Total']['overflow'],
                'route accounting')
        timing={}
        for p in PVT:
            require(set(d['groups'][p])=={'control','activation','act_addr','admission',
                                            'broadcast','barrier','dma'},'path groups')
            expected={'acquire','issue','release_lock','publish','w_valid','w_ready','tag'}
            if name in SPLIT:
                expected.add('isolation')
            require(set(d['probe'][p])==expected and
                    all(set(v)=={'setup','hold'} for v in d['probe'][p].values()),'missing probe')
            timing[p]=[d['pvt'][p]['paths'][k]['slack_ns'] for k in ('setup','hold')]
        jobs=energy.replay(d['bus'],prior['flips'],rec['rtl']['array']['jobs'],name in SPLIT)
        rows[name]=dict(profile_nJ=[j['profile_nJ'] for j in jobs],
                        iterations=9 if name=='refined' else 5,overflow=layers['Total']['overflow'],wire_um=r['wire_um'],
                        placed_top_logic_um2=d['placed_top_logic_um2'],setup_hold_ns=timing,
                        job_nJ=[j['nJ'] for j in jobs],two_edges_nJ=jobs[0]['two_edges_nJ'])
    for f in ('netlist.v','mapped.json','partition.lef'):
        require(len({runs[n]['hashes'][f] for n in SPLIT})==1,'different logic')
    for name in RUNS:
        rows[name]['unstalled_cycles']=rec['rtl']['array']['jobs'][0]['cycles'] if name in SPLIT else 4142
    return dict(runs=rows,period_ns=10,cycles=rec['rtl']['array']['jobs'][0]['cycles'],
                detailed=False,signoff=False,measured_power=False,release_to_fab=False)


def collect():
    flow.verify_inputs()
    rtl=flow.WORK/'rtl'
    for label in ('full','cross'):
        require('WAVE ' in (rtl/label/'run.log').read_text(),'missing simulation')
    require((rtl/'pipe_tb.sv').read_text()==bench.testbench() and
            'CAPTURE_RESET_OK' in (rtl/'full/run.log').read_text(),'testbench mismatch')
    replay=json.loads((rtl/'replay.json').read_text())
    bench.validate(replay)
    for key,folder in [('array','full'),('cross','cross')]:
        require(digest(rtl/folder/'observed.txt')==replay[key]['trace_sha256'],'packet mismatch')
    rec=dict(sources=sources(),corners=CORNER_V_C_C,rtl=replay,
             traces={f:digest(rtl/f) for f in ('pipe_tb.sv','full/run.log','cross/run.log')},
             runs={k:extract(k) for k in RUNS})
    rec['summary']=summarize(rec)
    return rec


def verify(rec):
    require(rec['summary']==summarize(rec),'summary drift or unsupported claim')
    return rec['summary']


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    actions=ap.add_mutually_exclusive_group()
    actions.add_argument('--collect',action='store_true')
    actions.add_argument('--artifacts',action='store_true')
    args=ap.parse_args()
    if args.collect:
        write(REPORT,collect())
    record=json.loads(REPORT.read_text())
    if args.artifacts:
        require(record==collect(),'local evidence mismatch')
    summary=verify(record)
    for name,row in summary['runs'].items():
        setup,hold=row['setup_hold_ns']['slow']
        print(f"{name:10s} overflow={row['overflow']:6d} slow setup/hold={setup:+.3f}/{hold:+.3f} ns "
              f"single-token bus={row['job_nJ'][12]:.2f} nJ")
    print('Offline checks passed. No timing or physical signoff.')
