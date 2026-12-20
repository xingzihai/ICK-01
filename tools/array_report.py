"""Fail closed on stale v0.5 evidence; repeat the models but not EDA or model inference."""
import json
from hashlib import sha256
from .array_rtl import ROOT,TB,rtl_digest
from .array_schedule import report as schedule, HZ
from .decode_schedule import report as decode
from .array_multicast import prefill
from .projection_synth import LIB_SHA
from .array_map import MACROS

OUT=ROOT/'results'


def require(ok,label):
    if not ok:
        raise ValueError(label)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check_sources(sources):
    for name,expected in sources.items():
        require(digest(ROOT/name)==expected,'stale source '+name)


def validate():
    inputs={}
    def load(name):
        path=OUT/(name+'.json')
        inputs[path.name]=digest(path)
        return json.loads(path.read_text())
    src=rtl_digest()
    f=load('array_fixtures')
    check_sources({'examples/probe.txt':f['probe_sha256'],'configs/qwen3-8b.json':f['lock_sha256']})
    for name in ('weight_formal','multicast_formal'):
        report=load(name)
        check_sources(report['sha256'])
        proof=report['safety']
        require(proof['unbounded_safety'] and len(proof['invariants'])==7,name+' induction')
    require(report['sat_witness']['reachable'],'multicast witness')
    store=load('weight_store')
    check_sources(store['source_sha256'])
    monitor=store['simulation']['coverage']
    require(monitor['concurrent_read_write_cycles']>0 and monitor['fault_cases']>=16 and
            monitor['reads_after_fault']>=640,'slot overlap and fault coverage')
    orig=load('array_mapped')
    repair=load('array_buffered')
    raw=load('array_timing')
    sta=load('array_buffered_timing')
    for design,timing in ((orig,raw),(repair,sta)):
        require(src==design['rtl_sha256']==timing['rtl_sha256'] and
                design['netlist_sha256']==timing['netlist_sha256'] and
                LIB_SHA==timing['liberty_sha256']==design['liberty_sha256'],'mapping links')
        check_sources({'constraints/array.sdc':timing['sdc_sha256'],
                       'constraints/array.tcl':timing['tcl_sha256']})
        for name,(count,identity) in MACROS.items():
            require(design['models'][name]['count']==count and
                    timing['macro_sha256'][name]==identity==design['models'][name]['sha256'],
                    'bad memory model '+name)
        require(design['logical_sram_B']==230*1024 and timing['macros']==61,'macro budget')
    require(repair['source_netlist_sha256']==orig['netlist_sha256'] and
            repair['source_timing_sha256']==inputs['array_timing.json'] and
            repair['structural_check']['matched_after_verilog_reimport'],'structural equivalence')
    check_sources({'tools/array_buffer.py':repair['buffer_script_sha256']})
    typical,fast=sta['runs']
    require(typical['period_ns']==1e9/HZ and typical['passes_screen'] and
            typical['dynamic_unconstrained']==0 and fast['period_ns']==1.0,'timing screen')
    def bench(sim,macro,short=False,real=True):
        name='_'.join(['array','real' if real else 'synthetic',sim,
                       'macro' if macro else 'inferred','short' if short else 'full'])
        r=load(name)
        require((r['sim'],r['macro'],r['short'])==(sim,macro,short) and
                src==r['rtl_sha256'] and digest(TB)==r['tb_sha256'] and
                r['output_mismatches']==0 and r['outputs_checked']==(288 if short else 7232) and
                r['total_stall_cycles']>0,'stale or incomplete '+name)
        if real:
            require(r['real_fixture_sha256']==f['npz_sha256'] and
                    r['expected_sha256']==f['output_fp32_sha256'],'wrong fixture '+name)
        if not short:
            require(r['main']['output_fp32_sha256']==r['expected_sha256'] and
                    r['late_engine_fault']=='0x26' and r['aborted_after_rows']==16 and
                    r['activation_faults']==list(range(1,7)) and len(r['jobs'])==21,'coverage')
            for j in r['jobs']:
                waves=(j['tokens']+7)//8
                require(j['cycles']==1+4122*waves+j['blocked_cycles'] and
                        j['w_read_beats']==4096*waves,'command cost')
        return r
    real=bench('verilator',False)
    macro=bench('verilator',True)
    synthetic=bench('verilator',False,real=False)
    short=bench('iverilog',False,True)
    gate=bench('gate',True,True)
    require(real['observed_sha256']==macro['observed_sha256'] and
            real['jobs']==macro['jobs']==synthetic['jobs'] and
            short['observed_sha256']==gate['observed_sha256'] and
            gate['netlist_sha256']==repair['netlist_sha256'],'RTL / gate cross-check')
    main=real['main']
    require(main['overlapped']['cycles']==71076 and main['serialized']['cycles']==82340 and
            main['warm_replay']['w_beats']==main['warm_replay']['a_beats']==0 and
            main['weight_payload_B']*4==main['weight_local_read_B']==802816,'tile reuse')
    model=load('array_schedule')
    dec=load('decode_schedule')
    require(model==json.loads(json.dumps(schedule())) and dec==decode(),'stale cycle model')
    mc=load('array_multicast')
    check_sources(mc['rtl']['source_sha256'])
    first,stress,sparse=mc['rtl']['cases']
    require(first['cycles']==16385 and first['checked']==stress['checked']==32*4096
            and sparse['checked']==6*4096 and mc['default']==prefill()
            and mc['stressed_transfer']==prefill(w_cycles=stress['cycles'])
            and mc['smaller']==[prefill(i) for i in (2,4,6)]
            and mc['narrow_drain']==prefill(drain_B=16),'broadcast evidence')
    layout=load('array_layout')
    linked=load('array_dispatch')
    check_sources({'tools/array_layout.py':layout['compiler_sha256'],
                   'tools/array_dispatch.py':linked['source_sha256']})
    d=dec['cross_phase']
    count=d['counts']
    require(layout['manifest_sha256']==f['manifest_sha256'] and
            linked['fixture_sha256']==f['npz_sha256'] and linked['matched_fixture_ids']==[0,1,2,3] and
            linked['index_sha256']==layout['index_sha256'] and d['cycles']==linked['cycles'] and
            linked['checked_commands']==count['commands']==layout['tiles'] and
            linked['checked_rounds']==count['rounds']==layout['rounds'] and
            layout['bytes']==count['weight_link_B'] and
            layout['payload_B']==layout['readback_checked_B']==count['weight_payload_B']
            ==mc['default']['weight_source_B'],'DMA schedule and data disagree')
    return dict(version='0.5',rtl_sha256=src,evidence_sha256=inputs,
                verification=dict(real_main=main['outputs'],per_full_trace=real['outputs_checked'],
                                  masked_gate_crosscheck=gate['outputs_checked'],
                                  pooled_quantization_error=f['pooled_relative_error'],
                                  concurrent_slot_cycles=monitor['concurrent_read_write_cycles'],
                                  broadcast_copies_checked=first['checked'],mismatches=0),
                measured_rtl_cycles=dict(prefetch=main['overlapped']['cycles'],
                                         serialized=main['serialized']['cycles'],
                                         savings=main['saved_fraction'],multicast=first['cycles']),
                image=dict(bytes=layout['bytes'],sha256=layout['stream_sha256'],
                           commands=count['commands'],verified_readback_B=layout['readback_checked_B']),
                modeled_prefill_1024=dict(weight_payload_B=mc['default']['weight_source_B'],
                                        weight_link_B=mc['default']['weight_link_B'],
                                        local_weight_fill_B=mc['default']['weight_fill_B'],
                                        saved_payload_fraction=mc['ideal_source_comparison']['saved_W_fraction'],
                                        ms_including_serial_merge=mc['default']['modeled_with_serial_merge_ms']),
                modeled_decode_4x4096=dict(cold_ms=dec['cold']['modeled_ms'],cross_ms=d['modeled_ms'],
                                          margin_ms=d['margin_ms'],
                                          bandwidth_90pct_ms=dec['sensitivity']['external_90pct']['modeled_ms']),
                cluster_screen=dict(period_ns=typical['period_ns'],setup_ns=typical['setup']['slack_ns'],
                                    hold_ns=typical['hold']['slack_ns'],area_sum_um2=repair['cell_plus_macro_um2'],
                                    memory_fraction=repair['macro_fraction'],passes_1ns=fast['passes_screen']),
                signoff=False,end_to_end_measured=False,gpu_cost_and_energy_advantage_proven=False)


if __name__=='__main__':
    result=validate()
    (OUT/'array_summary.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print(result['verification'],result['modeled_decode_4x4096'])
