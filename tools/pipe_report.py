"""Offline consistency checks. A successful audit never hides routing or timing violations."""
from pathlib import Path
import json
from .pipe_flow import CORNER_V_C_C, PVT, sources, files
from .pipe_map import TOP, ROOT, OUT, MACROS, digest, write, summarize
from .pipe_bench import verify_bench
from .pipe_energy import verify_energy
from .pipe_bus import verify_bus
from .pipe_lean import verify_lean
from .pipe_relay import verify_relay
from .pipe_weight import verify_weight
from .pipe_reduce import verify_reduce
from .pipe_congestion import verify_congestion, render
from .silicon_capacity import require
from .silicon_pdk import LOCK
from .silicon_report import validate as previous

SUMMARY=OUT/'pipe_summary.json'
MUL=dict(pe=16,lane=8,fabric=1)


def check_mapped(r):
    parts={part:r[part] for part in TOP}
    require(r==summarize(parts),'map totals')
    lock=json.loads(LOCK.read_text())['files']
    for part,top in TOP.items():
        rec=r[part]
        require(rec['top']==top and rec['logic_um2']>0 and rec['macro_um2']>=0,'map partition')
        for name,h in rec['source_sha256'].items():
            if name.startswith('build/silicon/pdk/catalog/'):
                require(lock[name.split('/catalog/')[1]]==h,'library drift')
            else:
                require(digest(ROOT/name)==h,'source drift '+name)
    require(r['lane']['cells'][TOP['pe']]==2 and r['fabric']['cells'][TOP['lane']]==8
            and r['lane']['cells']['sg13g2_slgcp_1']==3,'hierarchy')
    for k,n in MACROS.items():
        require(sum(r[p]['cells'].get(k,0)*MUL[p] for p in TOP)==n,'SRAM '+k)


def check_screen(corners):
    require(set(corners)==set(PVT),'corner list')
    for name,d in corners.items():
        v=d['violations']
        u=d['unconstrained']
        require(d['period_ns']==10 and u['checked']==sum(u['by_driver'].values()) and
                u['dynamic']==0 and set(u['by_driver'])<=
                {'sg13g2_tielo','sg13g2_tiehi','case_scan_0','child_tielo'},'unconstrained signal '+name)
        for path,check in [('setup','max_delay'),('hold','min_delay')]:
            require((d['paths'][path]['slack_ns']<0)==(v[check]>0),'path violation '+check)
        require((d['setup_tns_ns']<0)==(d['paths']['setup']['slack_ns']<0),'setup sum')


def check_flow(flow,m,congestion):
    parts=flow['partitions']
    require(flow['source_sha256']==sources() and flow['corner_V_logicC_sramC']==CORNER_V_C_C and
            set(parts)==set(TOP) and flow['period_ns']==10 and not flow['top_detailed'],'flow inputs')
    require(set(flow['outputs'])==set(files('extracted' in parts['pe'])),'missing physical outputs')
    for p,d in parts.items():
        check_screen(d['pvt'])
        g=d['routing']
        require(g['macros']==dict(pe=0,lane=12,fabric=28)[p] and g['routed_nets']>9000 and
                g['wire_um']>0 and g['via_count']>0 and g['layers']['Total']['overflow']==sum(
                  t['overflow'] for k,t in g['layers'].items() if k!='Total'),'routing '+p)
        require(abs(d['die_mm2']-d['width_um']*d['height_um']/1e6)<1e-7 and d['grid_connected'],'floor '+p)
        link=d['links']
        require(link['mismatches']==0 and link['pins_checked']>24000 and
                link['original']+link['added_buffers']+link['dummy_loads']==link['placed'],'connectivity '+p)
        for f,h in m[p]['outputs'].items():
            require(flow['outputs'][p+'/'+f]==h,'STA netlist handoff')
        if p=='pe':
            if 'extracted' in d: check_screen(d['extracted']['pvt'])
            continue
        rec=congestion['designs'][p]
        require(rec['grt']['layers']['Total']['overflow']==g['layers']['Total']['overflow'],'overflow report')
        for f,h in rec['inputs'].items():
            if f!='global.odb': require(flow['outputs'][p+'/'+f]==h,'congestion input '+f)
        expected=({'control','response','to_pe','gate','weight_addr','interlock','write','source'}
                  if p=='lane' else {'control','activation','act_addr','admission','broadcast','barrier','dma'})
        require(d['ports']==m[p]['pins'] and set(d['path_groups'])==set(PVT),'port count and path coverage')
        for corner,group in d['path_groups'].items():
            require(set(group)==expected and all(set(pair)=={'setup','hold'} for pair in group.values()),
                    'incomplete timing classes '+p+' '+corner)
    require(flow['outputs']['lane/initial_global.def']==flow['outputs']['lane/global.def'] and
            flow['outputs']['lane/initial_abstract.lef']==flow['outputs']['lane/abstract.lef'],'child moved')


def validate():
    manifest={}
    def load(key):
        f=OUT/(key+'.json')
        manifest[f.name]=digest(f)
        r=json.loads(f.read_text())
        require(not r.get('signoff',False),'unsafe acceptance flag')
        return r
    old=load('silicon_summary')
    require(previous()==old,'baseline changed')
    base=load('silicon_flow')
    m=load('pipe_map')
    check_mapped(m)
    bench=load('pipe_bench')
    verify_bench(bench)
    verify_weight(load('pipe_weight'))
    verify_reduce(load('pipe_reduce'))
    power=load('pipe_energy')
    verify_energy(power)
    bus=load('pipe_bus')
    verify_bus(bus)
    lean=load('pipe_lean')
    verify_lean(lean)
    relay=load('pipe_relay')
    verify_relay(relay)
    c=load('pipe_congestion')
    verify_congestion(c)
    view=OUT/'pipe_congestion.html'
    require(view.read_text()==render(c),'stale viewer')
    manifest[view.name]=digest(view)
    flow=load('pipe_flow')
    check_flow(flow,m,c)
    parts=flow['partitions']
    prev=base['layouts']['local']['refined']
    previous_overflow=prev['routing']['layers']['Total']['overflow']
    overflow={p:d['routing']['layers']['Total']['overflow'] for p,d in parts.items()}
    # Expanded sums count each repeated child. They are diagnostics on
    # different routing grids and never a substitute for a flat DRC run.
    total=sum(MUL[k]*v for k,v in overflow.items())
    slacks={p:{k:{name:v['slack_ns'] for name,v in d['paths'].items()}
               for k,d in rec['pvt'].items()} for p,rec in parts.items()}
    return dict(version='0.9',inputs=manifest,report_sha256=digest(Path(__file__)),
        fp32=bench['array']['matched'],four_state_cross=bench['cross']['matched'],
        cycles=bench['array']['jobs'][0]['cycles'],macro_count=sum(MACROS.values()),sram_KiB=m['sram_KiB'],
        mapped_mm2=m['total_um2']/1e6,previous_mapped_mm2=old['mapped_mm2'],
        outline_mm2=parts['fabric']['die_mm2'],previous_outline_mm2=base['layouts']['local']['placement']['die_mm2'],
        overflow=overflow,expanded_overflow=total,previous_refined_overflow=previous_overflow,
        pe_local_charge_increase_pct=power['delta']['percent'],
        distribution_nJ=[bus['jobs'][j] for j in (0,6,12)],lean_area_candidate_mm2=lean['saved_mm2_for_16'],
        relay_top_overflow=relay['routing']['layers']['Total']['overflow'],
        relay_top_ns={c:[v['setup'],v['hold']] for c,v in relay['pvt'].items()},
        global_slack_ns=slacks,global_overflow_zero=(total==0),
        timing_met=all(min(v.values())>=0 for part in slacks.values() for v in part.values()),
        top_detailed=False,signoff=False,measured_power=False,release_to_fab=False)


if __name__=='__main__':
    r=validate()
    write(SUMMARY,r)
    print('v0.9',r['fp32'],'FP32, expanded overflow',r['expanded_overflow'],
          'timing met',r['timing_met'],'signoff',r['signoff'])
