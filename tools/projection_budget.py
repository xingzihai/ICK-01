"""Bounds for replicating this exact projection unit, not board forecasts."""
import json
from math import ceil
from .pe_traffic import model_layout
from .projection_rtl import ROOT


def read(name):
    return json.loads((ROOT/'results'/f'{name}.json').read_text())


def schedule(layout,engines,batches=1):
    if any(type(v) is not int or v<=0 for v in (engines,batches)):
        raise ValueError('positive engine and batch counts required')
    x=layout['tiles_by_projection_per_layer']
    phases=[x['q']+x['k']+x['v'],x['o'],x['gate']+x['up'],x['down']]
    # The three reduction slices of down_proj can run in parallel.
    # External cross-slice accumulation and all non-linear layers cost zero here.
    body=layout['decoder_layers']*sum(ceil(n*batches/engines) for n in phases)
    return body,ceil(layout['head_tiles']/engines)


def report():
    mapped=read('projection_mapped')
    timing=read('projection_timing')
    base=read('wide6')
    sim=read('projection_real_verilator')
    screen=timing['runs'][0]
    if (timing['netlist_sha256']!=mapped['netlist_sha256'] or
            sim['rtl_sha256']!=mapped['rtl_sha256'] or not screen['setup']['met'] or
            not screen['hold']['met'] or not screen['slew_report_empty']):
        raise ValueError('no common passing pre-layout screen')
    layout=model_layout()
    period=screen['period_ns']
    tile_ns=period*sim['cycles_no_stalls']
    cfg=base['case']
    old=base['estimate']
    linear_ms=old['matrix_and_lookup_bytes']/old['effective_gbs']/1e6
    kv_ms=old['kv_io_bytes']/old['effective_gbs']/1e6
    target_ms=1000/cfg['target']
    body_bytes=(layout['tiles_per_scan']-layout['head_tiles'])*50176
    head_bytes=layout['head_tiles']*50176

    def prompt_read_ms(reuse):
        return (ceil(256/reuse)*body_bytes+head_bytes)/old['effective_gbs']/1e6

    def scenario(n,util):
        body,head=schedule(layout,n)
        joint,_=schedule(layout,n,256)
        dot_ms=tile_ns*(body+head)/util/1e6
        return dict(engines=n,utilization=util,body_waves=body,head_waves=head,
                    replicated_logic_mm2=mapped['logic_area_um2']*n*1e-6,
                    projection_compute_ms=dot_ms,
                    optimistic_decode_ms=cfg['step_ms']+kv_ms+max(linear_ms,dot_ms),
                    prompt_serial_compute_ms=tile_ns*(body*256+head)/util/1e6,
                    prompt_joint_compute_ms=tile_ns*(joint+head)/util/1e6)

    floors=[]
    for util in (1.,0.6):
        for key,limit in [('optimistic_decode_ms',target_ms),('prompt_serial_compute_ms',1500),
                          ('prompt_joint_compute_ms',1500)]:
            # Count integer waves. A continuous throughput bound can hide idle
            # engines at layer boundaries, especially during small projections.
            n=next((i for i in range(1,layout['head_tiles']+1) if scenario(i,util)[key]<=limit),None)
            floors.append(dict(metric=key,limit_ms=limit,utilization=util,
                               first_passing=scenario(n,util) if n else None,
                               preceding=scenario(n-1,util) if n and n>1 else None))
    return dict(period_ns=period,tile_ns=tile_ns,tiles=layout['tiles_per_scan'],
                matrix_read_ms=linear_ms,kv_transfer_ms=kv_ms,other_assumption_ms=cfg['step_ms'],
                inherited_bandwidth_GBs=old['effective_gbs'],minimum_in_scenario=floors,
                prompt_1k_weight_transfer_ms={str(r):prompt_read_ms(r) for r in (1,2,4,5,8,16,256)},
                examples=[scenario(n,u) for n in (1,64,96,128,192,256) for u in (1.,0.6)],
                excludes=['routing and array interconnect','DMA and activation supply',
                          'attention compute','KV contention','down-projection cross-slice reduction',
                          'prompt memory and other operators','all board energy and prices'])


if __name__=='__main__':
    result=report()
    (ROOT/'results/projection_budget.json').write_text(json.dumps(result,indent=2)+'\n')
    for row in result['minimum_in_scenario']:
        print(row['metric'],row['utilization'],row['first_passing'])
