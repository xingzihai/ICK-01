"""Reconcile the v0.6 RTL, memory, routing and energy evidence without proprietary inputs."""
from math import isclose
import json
from .shared_common import ROOT, OUT, TB, rtl_id, write, digest
from .shared_route import report as geometry, assign
from .shared_corridor import report as guarded
from .shared_schedule import report as schedule
from .shared_power import verify_power
from .shared_relay import verify_relay
from .shared_energy import select
from .shared_budget import utilization
from .array_map import LIB_SHA,MACROS


def require(condition,context):
    if not condition:
        raise ValueError('inconsistent evidence: '+context)


def check_files(files):
    for k,v in files.items():
        require(digest(ROOT/k)==v,k)


def check_cones(data,case):
    require(data['source_sha256']==digest(ROOT/'tools/shared_direct_sta.py') and
            data['topology_sha256']==digest(ROOT/'tools/shared_route.py') and
            data['rtl_sha256']==rtl_id() and data['lib_sha256']==LIB_SHA and
            all(data[k]==case[k] for k in ('netlist_sha256','mapped_sha256')) and
            not data['signoff'] and not data['extracted'] and data['period_ns']==4 and
            (data['clusters'],data['code_inputs'],data['scale_inputs'])==(8,512,128),
            'direct cone provenance')
    rows=data['cases']
    key={(c['kind'],c['buffer'],c['spacing_um'],c['rc_scale'],c['repaired']):c for c in rows}
    variants=[('BUF_X2',320,1),('BUF_X2',320,2),('BUF_X4',528,1),('BUF_X4',528,2),('BUF_X8',528,2)]
    expected={(k,*t,False) for t in variants for k in ('code','scale')}
    expected.update(('code',*t,True) for t in variants[1:4])
    require(len(rows)==len(key) and set(key)==expected,'direct sweep coverage')
    for (kind,buf,s,rc,fixed),r in key.items():
        bits,ends,outputs=(512,2048,181808) if kind=='code' else (128,1536,5904)
        require(r['endpoints']==ends and r['annotated_nets']==bits*(14 if s==320 else 8) and
                min(r['setup_ns'],r['hold_ns'])>=0 and
                all(r[k+'_violations']==0 for k in ('setup','hold','broadcast_load','slew')),
                'direct SPEF slack and electrical checks')
        if fixed or (buf=='BUF_X4' and rc==1):
            faults={} if fixed or kind=='scale' else dict(NOR3_X1=512,NOR4_X1=8)
            require(r['local']['checked_outputs']==outputs and
                    r['local']['overloaded_by_cell']==faults,'direct internal loads')
    require(data['repair']['verified_matching_functions'] and
            data['repair']['changed_cells_one_half']==520,'local resize')
    return {kind:[key[kind,'BUF_X4',528,i,kind=='code']['setup_ns'] for i in (1,2)]
            for kind in ('code','scale')}


def check_control(data,maps,ref):
    require(data['rtl_sha256']==rtl_id() and data['lib_sha256']==LIB_SHA and
            data['macro_sha256']==maps['macro_sha256'] and not data['signoff'] and
            data['map_sha256']==ref and data['script_sha256']==digest(ROOT/'tools/shared_control.py')
            and data['tcl_sha256']==digest(ROOT/'constraints/shared_control.tcl'),'control sources')
    rows=data['cases']
    require([r['relay'] for r in rows]==[0,1],'control variants')
    out=[]
    for c in rows:
        m,=[r for r in maps['cases'] if r['n']==8 and r['relay']==c['relay']]
        t=c['timing']
        require(all(m[k]==c[k] for k in ('mapped_sha256','netlist_sha256')) and
                c['matched_after_contracting_new_buffers'] and c['before']['over_with_wire']>0 and
                c['after']['over_with_wire']==0 and c['repair']['cells']==sum(c['repair']['by_class'].values())
                and c['repair']['buffer']=='BUF_X2' and isclose(c['repair']['cells']*1.064,c['repair']['area_um2'])
                and c['before']['activation_trunk']==c['after']['activation_trunk'],'local buffer insertion')
        require(t['period_ns']==4 and t['passes_screen'] and t['ram_pins_checked']==18889 and
                all(t[k]==0 for k in ('native_slew_violating_pins','ram_over_slew','dynamic_unconstrained'))
                and min(t['setup_ns'],t['hold_ns'])>=0 and t['worst_ram_slew_ns']<=t['ram_slew_limit_ns'],
                'control timing')
        out.append(dict(relay=c['relay'],added_um2=c['repair']['area_um2'],setup_ns=t['setup_ns'],
                        hold_ns=t['hold_ns'],buffers=c['repair']['cells'],
                        step_setup_ns=t['paths']['step']['max']['slack_ns']))
    return out


def check_fabric(data,control):
    imp=data['implementation']
    require(data['lib_sha256']==LIB_SHA and data['rtl_sha256']==rtl_id() and
            data['script_sha256']==digest(ROOT/'tools/shared_fabric.py') and
            data['macro_sha256']==control['macro_sha256'] and not data['signoff'] and
            imp['control_fixed_sha256']==control['cases'][0]['fixed_json_sha256'] and
            (data['drive'],data['spacing_um'],data['period_ns'])==('BUF_X4',528,4) and
            imp['buffers']==8960 and isclose(imp['buffer_area_um2'],8960*1.862),'fabric source or tree')
    rows=data['screens']
    require([r['wire_cap_factor'] for r in rows]==[1,2],'fabric screening corners')
    for r in rows:
        require(r['passes_screen'] and r['verified_drivers']==10240 and r['max_cap_error_fF']<.001 and
                {k:v['count'] for k,v in r['loads'].items()}==
                {'BUF_X4':8960,'fakeram45_1024x32':1024,'fakeram45_128x256':256} and
                all(v['max_fF']<=v['limit_fF'] for v in r['loads'].values()) and
                all(r[k]==0 for k in ('unconstrained_dynamic','ram_slew_over_227ps',
                                     'transition_violations','trunk_cap_violations')) and
                r['ram_pins']==18889 and r['ram_slew_max_ns']<=.227 and
                min(r['paths'][mode]['slack_ns'] for mode in ('max','min'))>=0,'fabric load or timing')
    return dict(wire_C_only=True,drivers=10240,buffers=imp['buffers'],
                setup_ns=min(r['paths']['max']['slack_ns'] for r in rows),
                hold_ns=min(r['paths']['min']['slack_ns'] for r in rows))


def validate():
    inputs={}
    def load(key):
        path=OUT/('shared_'+key+'.json')
        data=json.loads(path.read_text())
        inputs[path.name]=digest(path)
        if isinstance(data.get('source_sha256'),dict):
            check_files(data['source_sha256'])
        return data
    src=rtl_id()
    f=load('fixtures')
    admit=load('admission')
    require(admit['tb_sha256']==digest(ROOT/'tests/shared_admission_tb.sv') and
            admit['script_sha256']==digest(ROOT/'tools/shared_admission.py') and
            admit['rtl_sha256']==src and [r['macro'] for r in admit['runs']]==[False,True] and
            all(r['held_cycles']==4096 and r['rejected_spare'] and r['reset_recovered'] and
                r['rejected_codes_and_masks']==[['1','2'],['2','3'],['3','2']] for r in admit['runs']),
            'admission and locking')
    formal=load('formal')
    check_files(formal['sha256'])
    for relay,run in enumerate(formal['runs']):
        require(run['relay']==relay and run['safety']['unbounded_safety'] and
                run['sat_witness']['reachable'] and
                run['simulation']['checked_steps_in_completed_waves']==12288,'flow proof')
    require(len(formal['runs'])==2 and formal['clusters']==8,'proof coverage')
    mem=load('power')
    verify_power(mem)
    rx=load('relay')
    verify_relay(rx,mem)
    act=mem['traces'][0]
    require(f['array_npz_sha256']==mem['fixture_sha256'] and
            f['activation_sha256']==act['activation_sha256'] and
            f['scale_fp32_sha256']==act['scale_fp32_sha256'],'activity stimulus')
    up,down=(sum(g[k] for g in act['read_edges'].values()) for k in ('rise','fall'))
    traces={}
    for n,relay,short in ((1,0,False),(2,1,False),(4,1,False),(8,0,False),(8,1,False),
                          (2,1,True),(8,1,True)):
        name='private' if n==1 else f'n{n}_r{relay}'+('_short_inferred' if short else '')
        r=traces[name]=load(name)
        require(src==r['rtl_sha256'] and r['npz_sha256']==f['npz_sha256'] and
                r['bench_sha256']==digest(TB) and
                r['original_top_sha256']==digest(ROOT/'rtl/ick_array.sv') and
                r['script_sha256']==digest(ROOT/'tools/shared_bench.py'),'source '+name)
        require((r['n'],r['relay'],r['short'],r['macro'],r['private'])==
                (n,relay,short,not short,n==1),'mode '+name)
        js=r['jobs']
        if short:
            require(r['matched_outputs']==n*144 and len(js)==1 and js[0]['input_hold']>0,'four-state')
            continue
        if n in (1,8):
            require(r['main_sha256']==f['output_fp32_sha256'],'4096 FP32 outputs')
        for job in js:
            waves=(job['tokens']+7)//8
            require(job['cycles']==1+waves*(4122+relay)+job['extra_cycles'] and
                    job['a_reads']==waves*4096,'cycle accounting')
        if n==1:
            require(len(js)==8 and r['matched_outputs']==4096,'private')
        else:
            require(len(js)==6 and r['matched_outputs']==1496*n and js[0]['preload']==4096 and
                    r['abort_after_provisional_rows']==n*16 and js[1]['extra_cycles']==1024 and
                    js[1]['barrier']-js[1]['first_lane_end']==1024,'stall and late abort')
        require(all((t['rise'],t['fall'])==(up,down) for t in (js if n==1 else js[:1])),'bus toggles')
    maps=load('map')
    require(maps['rtl_sha256']==src and maps['script_sha256']==digest(ROOT/'tools/shared_map.py')
            and maps['lib_sha256']==LIB_SHA and maps['macro_sha256']=={k:v[1] for k,v in MACROS.items()},
            'library or mapping')
    def case(n,relay):
        desc,=[t for t in maps['cases'] if t['n']==n and t['relay']==relay]
        require(desc['group_macro_count']==33+28*n and desc['group_B']==(132+98*n)*1024,
                'unexpected SRAM allocation')
        return desc
    private=case(1,False)
    direct=case(8,False)
    base=case(8,True)
    timing=check_cones(load('direct_timing'),direct)
    control=load('control')
    local=check_control(control,maps,inputs['shared_map.json'])
    fabric=load('fabric')
    screen=check_fabric(fabric,control)
    route=load('route')
    corridor=load('corridor')
    require(route==json.loads(json.dumps(geometry())) and corridor==guarded(),'route assignment')
    sta=load('route_timing')
    require(len(sta['cases'])==84 and sta['cell_sha256']==LIB_SHA and not sta['signoff'],'STA coverage')
    sched=load('schedule')
    require(sched==schedule() and sched['drain'][-1]['cycles']==traces['n8_r1']['jobs'][1]['cycles'] and
            sched['direct']['drain'][-1]['cycles']==traces['n8_r0']['jobs'][1]['cycles'] and
            sched['direct']['decode'][0]['cycles']==sched['baseline']['cycles'] and
            sched['direct']['decode'][0]['activation_fill_B']*8==sched['baseline']['activation_fill_B'],
            'schedule')
    energy=load('energy')
    require(energy['script_sha256']==digest(ROOT/'tools/shared_energy.py') and
            all(inputs[k]==v for k,v in energy['sources'].items()),'energy sources')
    for n in (2,4,8):
        selected=select([r for r in energy['candidates'] if r['n']==n])
        require(selected==energy['selected'][str(n)],'drive selection')
        b=selected['buffer']
        key=selected['spacing_um']
        samples=[c for c in sta['cases'] if (n,b,key)==(c['n'],c['buffer'],c['spacing_um'])]
        require(len(samples)==4 and all(c['passes'] for c in samples),'SPEF sensitivity')
        tree=assign(n,'shared',spacing_um=key,buffer=b)
        require(tree['assignment_sha256']==selected['layout_sha256'] and
                isclose(case(n,True)['eight_cluster_um2']+(8//n)*tree['buffer_area_um2'],
                        selected['area_sum_um2']),'area or route')
        for point in selected['nominal']+selected['double_rc']:
            added=sum(point[k] for k in ('wire_nJ','buf_input_nJ','buf_internal_nJ',
                                          'buf_leak_nJ','relay_nJ','mux_input_nJ'))-point['private_wire_nJ']
            require(isclose(added,point['extra_nJ']) and
                    isclose(added*1000/((8-8//n)*16384),point['break_even_pJ_per_avoided_read']),
                    'break-even energy')
    for alt in energy['direct']:
        shape=assign(8,'shared',spacing_um=alt['spacing_um'],buffer=alt['buffer'])
        require(isclose(direct['eight_cluster_um2']+shape['buffer_area_um2'],alt['area_sum_um2']),
                'direct area')
        for point in alt['nominal']+alt['double_rc']:
            require(isclose(point['extra_nJ'],sum(point[k] for k in
                    ('buf_internal_nJ','buf_leak_nJ','wire_delta_nJ','buf_input_nJ'))) and
                    isclose(point['extra_nJ']*1000/(7*16384),point['break_even_pJ_per_avoided_read']),
                    'direct accounting')
    def summary(c):
        return dict(buffer=c['buffer'],spacing_limit_um=c['spacing_um'],area_sum_um2=c['area_sum_um2'],
                    area_saved_fraction=c['area_saved_fraction'],extra_nJ=c['nominal'][0]['extra_nJ'],
                    read_threshold_pJ=c['nominal'][0]['break_even_pJ_per_avoided_read'],
                    double_rc_threshold_pJ=c['double_rc'][0]['break_even_pJ_per_avoided_read'])
    x4,=[c for c in energy['direct'] if (c['buffer'],c['spacing_um'])==('BUF_X4',528)]
    selected=summary(x4)
    corrected=x4['area_sum_um2']+local[0]['added_um2']
    require(isclose(direct['eight_cluster_um2']+fabric['implementation']['buffer_area_um2'],
                    x4['area_sum_um2']),'integrated area')
    sparse=utilization(energy)
    require(isclose(sparse[-1]['read_threshold_pJ'],selected['read_threshold_pJ']) and
            all(x['read_threshold_pJ']>y['read_threshold_pJ'] for x,y in zip(sparse[1:],sparse[2:])),
            'partial occupancy')
    selected.update(cycles=traces['n8_r0']['jobs'][0]['cycles'],blocked_cycles=traces['n8_r0']['jobs'][1]['cycles'],
                    local_repair_included_um2=corrected,area_saved_after_local_repair=1-corrected/private['eight_cluster_um2'],
                    cone_setup_ns_nominal_and_2x=timing,full_group_screen=screen,
                    modeled_decode_ms=sched['direct']['decode'][0]['modeled_ms'],
                    sparse=sparse,static_stall_1024_pJ=utilization(energy,held_cycles=1024)[-1]['read_threshold_pJ'])
    return dict(version='0.6',rtl_sha256=src,inputs=inputs,
                analysis_sha256={p:digest(ROOT/p) for p in ('tools/shared_budget.py','tools/shared_report.py')},
                preferred_direct=selected,local_wire_load_control=local,
                verified=dict(fp32_main=f['outputs'],full_registered=traces['n8_r1']['matched_outputs'],
                              aborted_rows=traces['n8_r1']['abort_after_provisional_rows'],
                              main_sha256=f['output_fp32_sha256'],toggles=up+down,
                              clean_cycles=traces['n8_r1']['jobs'][0]['cycles'],
                              blocked_cycles=traces['n8_r1']['jobs'][1]['cycles']),
                group=dict(private_B=private['eight_cluster_sram_B'],shared_B=base['eight_cluster_sram_B'],
                           private_area_um2=private['eight_cluster_um2'],private_macros=8*private['group_macro_count'],
                           shared_macros=base['group_macro_count']),
                guarded=dict(height_um=corridor['height_um'],available=corridor['available'],bits=corridor['bits'],
                             envelope_mm2=corridor['routes'][-1]['area_envelope_mm2']),
                registered=summary(energy['selected']['8']),direct_candidates=[summary(c) for c in energy['direct']],
                registered_modeled_decode_ms=sched['decode'][-1]['modeled_ms'],
                measured_on_silicon=False,whole_chip_routed=False,production_qualified=False)


if __name__=='__main__':
    report=validate()
    write(OUT/'shared_summary.json',report)
    d=report['preferred_direct']
    print(report['verified'])
    print('Direct X4',d['cycles'],'cycles',round(d['read_threshold_pJ'],3),'pJ/read threshold, pre-layout only')
