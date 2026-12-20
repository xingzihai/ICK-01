"""Validate the separate experiments before joining the measured columns."""
import csv
import json
from .pe_bench import NAMES, ROOT, INTERVAL, RAM_BITS

RESULTS = ROOT/'results'


def load(key):
    return json.loads((RESULTS/f'pe_{key}.json').read_text())


def table():
    synthetic=load('synthetic')
    real=load('real')
    generic=load('generic')['designs']
    mapping=load('nangate45')
    mapped=mapping['designs']
    for fixture in (synthetic,real):
        if tuple(fixture['designs'])!=NAMES or fixture['integer_comparisons']!=8192*len(NAMES):
            raise ValueError('incomplete benchmark')
        for p in range(4):
            if len({v['passes'][p]['output_fp32_sha256'] for v in fixture['designs'].values()})!=1:
                raise ValueError('outputs differ')
    for name in NAMES:
        m=mapped[name]
        runs=real['designs'][name]
        base=runs['passes'][0]
        hot=runs['passes'][1]
        register=mapping['register_cache_sensitivity'].get(name)
        if (m['ram_bits']!=RAM_BITS.get(name,0) or runs['ram_bits']!=m['ram_bits']
                or any(generic[name][key]!=m[key] for key in ('generic_logic_cells','generic_ff','ram'))
                or runs['interval']!=INTERVAL[name] or base['cycles']!=hot['cycles']
                or base['cycles']!=synthetic['designs'][name]['passes'][0]['cycles']):
            raise ValueError('inconsistent reports for '+name)
        yield dict(design=name,cycles_no_stalls=base['cycles'],mac_per_cycle=round(runs['mac_per_cycle_steady'],4),
                   A8_source_B=base['source_activation_payload_B'],cold_W6_B=base['external_weight_payload_B'],
                   warm_W6_B=hot['external_weight_payload_B'],abstract_RAM_B=m['ram_bits']//8,
                   generic_logic_cells=m['generic_logic_cells'],logic_area_um2=m['logic_area_um2'],
                   normalized_logic_same_rate=round(m['equal_clock_normalized_logic'],4),
                   ABC_comb_ps=m['abc_delay_ps'],
                   area_if_register_buffer_um2=register['logic_area_um2'] if register else '',
                   ABC_comb_if_register_buffer_ps=register['abc_delay_ps'] if register else '')


if __name__=='__main__':
    rows=list(table())
    with (RESULTS/'pe_comparison.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    print('RTL, generic and mapped designs agree. Wrote results/pe_comparison.csv')
