"""Offline audit of v0.8, including negative evidence and mixed-corner limitations."""
from pathlib import Path
import json

from .shared_common import ROOT,OUT,digest,write
from .edge_report import validate as edge
from .silicon_rtl import sources as rtl_sources, PINNED
from .silicon_rtl_source import verify as generated
from .silicon_capacity import verify_capacity,require
from .silicon_map import MACROS,PE
from .silicon_flow import PVT,files,sources as flow_sources
from .silicon_pdk import LOCK
from .silicon_selective import verify_selective
from .silicon_energy import verify_energy
from .silicon_delta import verify_delta
from .silicon_bank import verify as verify_bank
from .silicon_wbank import verify_wbank
from .silicon_grid import verify_grid
from .silicon_grid_ir import verify_grid_ir
from .silicon_power import verify_power_grid

SUMMARY=OUT/'silicon_summary.json'


def mapped(m,capacity,lock):
    for path,h in m['source_sha256'].items():
        if path.startswith('build/silicon/pdk/catalog/'):
            require(lock['files'][path.split('/catalog/')[1]]==h,'macro revision')
        else:
            require(digest(ROOT/path)==h,'source drift '+path)
    net,pe=m['fabric'],m['pe']
    require(all(net['cells'][k]==n for k,n in {**MACROS,PE:16,'sg13g2_slgcp_1':16}.items()) and
            net['cells']['sg13g2_and2_2']>=2560 and m['explicit_dont_use']==['sg13g2_slgcp_1'] and
            m['cells']==16*sum(pe['cells'].values())+sum(net['cells'].values())-16 and
            m['sram_KiB']*1024==capacity['physical_B'] and net['macro_um2']==capacity['lef_um2'] and
            abs(m['total_um2']-16*pe['logic_um2']-net['logic_um2']-net['macro_um2'])<0.001,'technology map')


def check_pvt(pvt,top):
    require(set(pvt)==set(PVT),'wrong corners')
    for s in pvt.values():
        u=s['unconstrained']
        require(s['period_ns']==10 and u['dynamic']==0 and u['checked']==sum(u['by_driver'].values())
            and u['by_driver']==({'sg13g2_tielo':10581,'sg13g2_tiehi':4609,'case_scan_0':16}
                                 if top else {}),'unconstrained data or wrong clock')
        for k,check in [('setup','max_delay'),('hold','min_delay')]:
            bad=s['paths'][k]['slack_ns']<0
            require(bad==(s['violations'][check]>0),'inconsistent '+k)
        require((s['setup_tns_ns']<0)==(s['paths']['setup']['slack_ns']<0),'setup sum')


def check_flow(r,m):
    refined=r['refined_congestion_iterations'] is not None
    require(r['source_sha256']==flow_sources() and not r['top_detailed'] and
            set(r['outputs'])==set(files(refined,'detailed' in r['pe'])) and
            r['trial_congestion_iterations']==0 and r['pvt_V_logicC_sramC']==
            dict(typ=[1.20,25,25],slow=[1.08,125,125],fast=[1.32,-40,-55]),'STA coverage')
    for part in ('pe','fabric'):
        require(all(r['outputs'][part+'/'+k]==v for k,v in m[part]['outputs'].items()),'map handoff')
    pe=r['pe']
    require(pe['routing']['macros']==0 and pe['routing']['layers']['Total']['overflow']==0
            and pe['links']['mismatches']==0 and pe['links']['pins_checked']>120000,'PE')
    check_pvt(pe['pvt'],False)
    if 'detailed' in pe: check_pvt(pe['detailed']['pvt'],False)
    for part,layout in r['layouts'].items():
        place=layout['placement']
        link=layout['links']
        require(place['grid_connected'] and place['io']==5744 and place['cts_roots']==18 and
                place['die_mm2']==place['width_um']*place['height_um']/1e6 and
                link['original']+link['added_buffers']+link['dummy_loads']==link['placed'] and
                link['mismatches']==0 and link['pins_checked']>130000,'placement')
        require(set(layout['paths_typ'])=={'activation','weight','control','gate','act_addr',
            'weight_addr','interlock'} and all(set(t)=={'setup','hold'} for t in layout['paths_typ'].values()),
            'internal timing')
        if part=='fabric': check_pvt(layout['placed'],True)
        require(('refined' in layout)==(refined and part=='local'),'unreported experiment')
        if 'refined' in layout:
            paths=layout['refined_paths']
            require(set(paths)==set(PVT) and all(set(p)==set(layout['paths_typ']) and
                all(set(x)=={'setup','hold'} for x in p.values()) for p in paths.values()),'missing refined paths')
        for k in ('trial','refined'):
            if k not in layout: continue
            check_pvt(layout[k]['pvt'],True)
            route=layout[k]['routing']
            require(route['macros']==116 and route['routed_nets']>90000 and route['via_count']>0 and
                    route['wire_um']>0 and route['layers']['Total']['overflow']==sum(
                       v['overflow'] for name,v in route['layers'].items() if name!='Total'),'global routes')


def validate():
    manifest={}
    def load(name):
        f=OUT/(name+'.json')
        manifest[f.name]=digest(f)
        r=json.loads(f.read_text())
        require(not r.get('signoff',False),'unsafe signoff flag')
        return r
    baseline=load('edge_summary')
    require(baseline==edge(),'v0.7 baseline changed')
    lock=json.loads(LOCK.read_text())
    generated()
    rtl=load('silicon_rtl')
    require(rtl['source_sha256']==rtl_sources() and rtl['model_sha256']==PINNED and
            rtl['inventory']['macro_cells']==MACROS and rtl['inventory']['macro_count']==100 and
            not rtl['bist_enabled_in_array'] and rtl['delay_pin']==1,'SRAM ports')
    for key,mode,n in [('array','wide',6752),('cross','cross',640)]:
        old=load('edge_'+mode)
        v=rtl[key]
        require(v['matched']==n and rtl['array']['fixture_sha256']==old['fixture_sha256'] and all(v[k]==old[k] for k in
            ('matched','jobs','main_sha256','trace_sha256')),'replay '+mode)
    require(rtl['weights']['concurrent_read_write_cycles']>28000 and
            rtl['activations']['fault_cases']==16 and rtl['activations']['profile_reads']==16384,'fault tests')
    cap=load('silicon_capacity')
    verify_capacity(cap)
    store=cap['cases']['current']
    m=load('silicon_map')
    mapped(m,store,lock)
    sel=load('silicon_selective')
    verify_selective(sel)
    energy=load('silicon_energy')
    verify_energy(energy)
    delta=load('silicon_delta')
    verify_delta(delta)
    tt=energy['corners']['typ']
    for row,op in zip(tt['selective'],sel['cases'],strict=True):
        require(row['reads']==op['code_macro_reads']+op['scale_macro_reads'],'wrong conditional read count')
    bank=load('silicon_bank')
    verify_bank(bank)
    weight=load('silicon_wbank')
    verify_wbank(weight)
    verify_power_grid(load('silicon_power'))
    flow=load('silicon_flow')
    check_flow(flow,m)
    summaries={}
    for part,prefix in [('fabric',''),('local','local_')]:
        grid=load('silicon_'+prefix+'grid')
        verify_grid(grid)
        ir=load('silicon_'+prefix+'grid_ir')
        verify_grid_ir(ir,local=part=='local')
        f=OUT/f'silicon_{prefix}layout.html'
        manifest[f.name]=digest(f)
        layout=flow['layouts'][part]
        require(flow['outputs'][part+'/placed.def'] in f.read_text() and
            all(flow['outputs'][part+'/'+item]==grid['sources'][item] for item in ('floor.def','partition.lef'))
            and len(grid['omitted_crossings'])==layout['placement']['pdn_warnings'],'layout handoff')
        trial=layout['trial']
        summaries[part]=dict(**layout['placement'],added_buffers=layout['links']['added_buffers'],
            wire_um=trial['routing']['wire_um'],vias=trial['routing']['via_count'],
            overflow=trial['routing']['layers']['Total']['overflow'],
            slack_setup_hold_ns={c:[p['paths'][k]['slack_ns'] for k in ('setup','hold')]
                                 for c,p in trial['pvt'].items()},
            static_upper_mV_1A={p:max(x['sweep'][-1]['upper_mV'].values()) for p,x in ir['combined'].items()},
            static_upper_mV_sram_only={p:x['sram_tt_mV'] for p,x in ir['combined'].items()})
    refined=flow['layouts']['local'].get('refined')
    revised=None
    if refined:
        q=refined['routing']
        revised=dict(wire_um=q['wire_um'],vias=q['via_count'],overflow=q['layers']['Total']['overflow'],
            slack_setup_hold_ns={c:[p['paths'][k]['slack_ns'] for k in ('setup','hold')]
                                 for c,p in refined['pvt'].items()})
    return dict(version='0.8',report_sha256=digest(Path(__file__)),inputs=manifest,pdk=lock['commit'],
        matched=rtl['array']['matched'],reference_main=rtl['array']['main_sha256'],
        silicon_sram=store['macros'],group_KiB=m['sram_KiB'],sram_mm2=store['lef_um2']/1e6,
        mapped_mm2=m['total_um2']/1e6,activation_bank_6ns_screen=True,
        weight_bank_10ns_screen=True,weight_bank_slow_6ns_setup_ns=weight['fixed']['slow_6ns']['setup']['slack_ns'],
        selective_area=delta['delta'],conditional_sram_only=tt['selective'],initial_routes=summaries,
        local_after_one_iteration=revised,refined_iterations=flow['refined_congestion_iterations'],top_detailed=False,production_qualified=False,
        mixed_temperature_fast=True,measured_on_silicon=False,gpu_advantage_verified=False)


if __name__=='__main__':
    result=validate()
    write(SUMMARY,result)
    print('v0.8',result['matched'],'FP32,',result['silicon_sram'],'SRAM, production qualified:',
          result['production_qualified'])
