"""Offline acceptance of the gated, single-wave cluster and its physical experiments."""
import json
from pathlib import Path
from .edge_common import ROOT, OUT, edge_id, digest
from .shared_common import write
from .edge_bench import JOBS,CROSS,TB
from .edge_decode import generate,TARGET
from .edge_schedule import report as schedule
from .edge_rc_energy import verify_rc_energy
from .edge_pad_rc import verify_pad_rc
from .edge_padding_energy import verify_padding_energy
from .shared_report import validate as shared_check
from .array_map import LIB_SHA


def require(condition,reason):
    if not condition:
        raise ValueError(reason)


def check_bench(r,mode,wide,old):
    short=mode=='cross'
    require(r['mode']==mode and r['script_sha256']==digest(ROOT/'tools/edge_bench.py')
            and r['tb_sha256']==digest(TB) and r['fixture_sha256']==wide['fixture_sha256']
            and r['matched']==(640 if short else 6752) and r['recovered']==(not short),'bench source or recovery')
    if not short:
        require(r['main_sha256']==old['verified']['main_sha256'] and
                r['trace_sha256']==wide['trace_sha256'],'output mismatch')
    jobs=CROSS if short else JOBS
    for i,(x,(w,n,m,_)) in enumerate(zip(r['jobs'],jobs,strict=True)):
        require((x['job'],x['wave'],x['tokens'],x['mask'])==(i,w,n,m),'job order')
        bypass=mode=='bypass'
        for side,mask in [('low',15),('high',240)]:
            require(x['source_toggles']>0 and x[side+'_toggles']==
                    (x['source_toggles'] if bypass or mask&m else 0),'branch isolation')
        random=i in ((1,) if short else (9,10))
        blocked=i==(0 if short else 6)
        cycles=x['cycles']
        if random:
            require(cycles>4123 and x['input_stalls']>0,'empty stall trial')
        else:
            require(cycles==4123+1024*blocked and x['blocked0']==1024*blocked,'backpressure')
        if bypass or i==12:
            require(x['compute_edges']==x['weight_edges']==8*cycles,'gating bypass')
        elif not random:
            require(x['compute_edges']==4121*m.bit_count() and
                    x['weight_edges']==4098*m.bit_count(),'unwanted pulse')
        if not short:
            for key in ('cycles','input_stalls','blocked0','source_toggles'):
                require(x[key]==wide['jobs'][i][key],'workload changed')


def check_store(r,wide,kind,ann):
    pg=r['power_grid']
    routed=kind!='store'
    require(r['script_sha256']==digest(ROOT/'tools/edge_store.py') and
            r['tcl_sha256']==digest(ROOT/'constraints/edge_store.tcl') and
            r['check_sha256']==digest(ROOT/'constraints/edge_store_check.tcl') and
            pg['script_sha256']==digest(ROOT/'tools/edge_pdn.py') and
            pg['verifier_sha256']==digest(ROOT/'tools/physical07_verify.py') and
            r['source_sha256']==wide['mapped_sha256'],'stale store')
    require(r['stage']==('detailed' if routed else 'global') and
            pg['def_sha256']==r['outputs']['routed.def' if routed else 'placed.def'] and
            pg['connected'] and r['pg_connected_openroad'] and r['macros']==pg['macro_count']==9 and
            r['period_ns']==4 and r['zero_delay_replay']==wide['activity'] and
            not r['warnings'],'physical replay')
    result={k:r[k] for k in ('stage','die_um2','area_um2','setup_ns','hold_ns','violations',
                              'automatic_hold_buffer_limit_hit','hold_buffers','pdn_missing_via_warnings')}
    if not routed:
        require(r['automatic_hold_buffer_limit_hit'] and r['hold_ns']<0 and
                r['violations']['min_delay']>0,'lost failing baseline')
        return result
    require(ann['script_sha256']==digest(ROOT/'tools/edge_annotation.py') and
            all(ann['files'][k]==r['outputs'][k] for k in ('store.spef','routed.def','detailed.log'))
            and ann['loaded_nets']==r['extracted_nets'] and
            ann['loaded_nets']+ann['single_terminal_nets']==ann['signal_nets'] and
            ann['partially_missing']==ann['loaded_missing']==ann['drc_history'][-1]==0 and
            r['route_drc_empty'] and r['route_drc_count']==0,'route coverage')
    require(not r['automatic_hold_buffer_limit_hit'] and r['padding']['script_sha256']==
            digest(ROOT/'tools/edge_boundary.py') and r['padding']['count']==sum(r['boundary_cells'].values()),
            'delay chains')
    result.update(inserted_delays=r['padding']['count'],wire_um=ann['wire_um'],vias=ann['vias'],
                  loaded_nets=ann['loaded_nets'],drc=0,
                  positive_nominal_screen=min(r['hold_ns'],r['setup_ns'])>0 and not any(r['violations'].values()))
    return result


def validate():
    inputs={}
    def load(name,script=None):
        f=OUT/(name+'.json')
        inputs[f.name]=digest(f)
        r=json.loads(f.read_text())
        if isinstance(r.get('source_sha256'),dict):
            for k,v in r['source_sha256'].items():
                require(digest(ROOT/k)==v,'stale '+k)
        if script:
            require(r['script_sha256']==digest(ROOT/'tools'/(script+'.py')),'script '+script)
        for k,v in [('rtl_sha256',edge_id()),('lib_sha256',LIB_SHA),('signoff',False)]:
            if name!='shared_summary':
                require(r.get(k,v)==v,name+' '+k)
        return r
    old=load('shared_summary')
    require(old==shared_check(),'shared baseline changed')
    wide=load('edge_wide')
    for name in ('wide','narrow','bypass','cross'):
        check_bench(load('edge_'+name),name,wide,old)
    decode=load('edge_decode')
    require(TARGET.read_text()==generate() and decode['matched']==11360 and not decode['timing_verified']
            and decode['unchanged_trace_sha256']==wide['trace_sha256'] and
            decode['main_sha256']==wide['main_sha256'] and decode['scan_edges']==32984 and
            decode['clock_edges']==[dict(tokens=i,cycles=4123,lower=32968,upper=32968*(i>4))
                                    for i in range(1,9)],'upper half')
    source=load('edge_source')
    modes=source['modes']
    require(not source['included_in_array'] and not source['includes_area'] and
            source['latency_cycles']==1 and modes['full_rate']['cycles']==257 and
            modes['full_rate']['delivered']==256 and modes['idle']['input_data_flips']+
            modes['idle']['input_scale_flips']==655360 and modes['random']['delivered']==2048 and
            modes['random']['blocked']>0 and modes['cancel']['canceled']==1 and
            all(x['idle_output_flips']==x['nonhead_scale_flips']==0 and
                x['delivered']+x['canceled']==x['accepted'] for x in modes.values()),'DMA output holding')
    gate=load('edge_gate')
    require(gate['pairs']==255**2 and gate['passed_pulses']==122402 and not gate['delayed_cells'],'gate sweep')
    memory=load('compact_store')
    olda,a,b=memory['cases']
    require(memory['port_signature_matches'] and memory['fixture_sha256']==wide['fixture_sha256'] and
            [x['physical_B'] for x in (olda,a,b)]==[132*1024,36*1024,36*1024] and
            all(x['logical_B']==33*1024 and x['mapped_replay_passed'] for x in (a,b)) and
            a['activity']['code_macro_reads']*16==b['activity']['code_macro_reads']==1048576,'storage')
    mapping=load('edge_map','edge_map')
    ctrl=load('edge_control','edge_control')
    require(ctrl['map_sha256']==digest(OUT/'edge_map.json') and
            ctrl['stub_sha256']==mapping['stub_sha256']==digest(ROOT/'rtl/edge_cells.sv') and
            ctrl['tcl_sha256']==digest(ROOT/'constraints/edge_control.tcl') and
            all(digest(ROOT/'tools'/p)==h for p,h in ctrl['dependencies_sha256'].items()),'timing dependencies')
    area=[]
    for case,post in zip(mapping['cases'],ctrl['cases'],strict=True):
        require(case['mapped_sha256']==post['raw_sha256'] and case['physical_sram_B']==820*1024 and
                case['clock_gates']==16 and case['split_and']==2560 and post['passes_screen'],'gate map')
        for screen in post['screens']:
            require(screen['passes_timing_screen'] and screen['dynamic_unconstrained']==0 and
                    min(screen['setup_ns'],screen['hold_ns'],screen['clock_gating_setup_ns'],
                        screen['clock_gating_hold_ns'])>0 and len(screen['clock_gating_paths'])==16,'clock screen')
        area.append(post['cell_plus_macro_um2'])
    layout=load('physical07','physical07')
    road=load('physical07_road','physical07_road')
    require(layout['tcl_sha256']==road['long_sta_sha256']==digest(ROOT/'constraints/physical07.tcl') and
            road['layout_sha256']==layout['script_sha256'] and
            road['tcl_sha256']==digest(ROOT/'constraints/physical07_road.tcl') and
            road['tile_sta_sha256']==digest(ROOT/'constraints/physical07_tile_sta.tcl') and
            road['verifier_sha256']==digest(ROOT/'tools/physical07_verify.py') and
            layout['tiled']['bits']==1280 and not layout['tiled']['seam_spacing_errors'] and
            road['tile']['routing_violations']==0,'slice')
    for x in (road['tile'],road['long']):
        require(x['nets']==x['extracted_nets']==x['timing']['loads_checked'] and
                not any(x['audit'][k] for k in ('opens','shorts','placement_overlaps','pin_map_errors')) and
                min(p['slack_ns'] for p in x['timing']['paths'].values())>0,'slice route')
    load('isolation_energy')
    rc=load('edge_rc_energy')
    verify_rc_energy(rc)
    verify_padding_energy(load('edge_padding_energy'))
    data_cost={}
    for name,key in [('padded','edge_pad_rc'),('trim','edge_trim_rc')]:
        pad_rc=load(key)
        require(pad_rc['variant']==name,'input path variant')
        verify_pad_rc(pad_rc)
        data_cost[name]=dict(depths=pad_rc['depth_histogram'],mean_leak_uW=pad_rc['mean_leak_uW'],
            fill_dynamic_nJ=[v['profiles']['hold_scale'][0]['dynamic_nJ'] for v in pad_rc['cases']],
            random_idle_nJ_4123=[v['random_idle_dynamic_per_cycle_nJ']*4123 for v in pad_rc['cases']])
    sched=load('edge_schedule')
    require(sched==schedule(),'schedule mismatch')
    trials={'store':check_store(load('edge_store_global'),a,'store',None)}
    for kind in ('padded','trim'):
        trials[kind]=check_store(load('edge_'+kind+'_detailed'),a,kind,load('edge_'+kind+'_annotation'))
    require(all(trials[k]['positive_nominal_screen'] for k in ('padded','trim')) and
            trials['trim']['die_um2']<trials['padded']['die_um2'],'unclosed physical experiment')
    view=OUT/'edge_layout.html'
    require(all(result['outputs']['routed.def'] in view.read_text()
                for result in (load('edge_padded_detailed'),load('edge_trim_detailed'))),'stale DEF viewer')
    inputs[view.name]=digest(view)
    corner=ctrl['cases'][0]['screens'][0]
    masks=rc['traces'][1]['masks']
    return dict(version='0.7',rtl_sha256=edge_id(),inputs=inputs,report_sha256=digest(Path(__file__)),
                main_sha256=wide['main_sha256'],fp32_main=4096,fp32_with_replays=wide['matched'],
                old_execution_cycles=old['preferred_direct']['cycles'],execution_cycles=sum(x['cycles'] for x in wide['jobs'][:4]),
                blocked_trial=wide['jobs'][6],mask_pairs=gate['pairs'],activation_KiB=[132,36],group_KiB=[916,820],
                prelayout_area_um2=area,prior_group_estimate_um2=old['preferred_direct']['local_repair_included_um2'],
                prelayout_2C={k:corner[k] for k in ('setup_ns','hold_ns','clock_gating_setup_ns','clock_gating_hold_ns')},
                physical_store=trials,input_path_cost=data_cost,extracted_slice_fF_per_bit=road['long']['data_wire_fF_per_bit'],
                wave3_saving_nJ={k:[r['aligned_saving_nJ'],r['separate_saving_nJ']] for k,r in masks.items()},
                full_read_threshold_pJ=[masks['ff'][k+'_threshold_pJ'] for k in ('aligned','separate')],
                modeled_decode_ms=sched['decode_ms'],prefill_activation_B=[sched['baseline_activation_B'],
                sched['prefill'][2]['activation_source_B']],whole_chip_routed=False,measured_on_silicon=False,
                production_qualified=False)


if __name__=='__main__':
    r=validate()
    write(OUT/'edge_summary.json',r)
    print('v0.7',r['fp32_main'],'values,',r['mask_pairs'],'mask pairs, detailed store screens',
          {k:v['positive_nominal_screen'] for k,v in r['physical_store'].items() if k!='store'})
