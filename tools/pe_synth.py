"""Common Yosys and optional ABC flow. Keep large synchronous RAMs abstract."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess
from .pe_bench import ROOT, NAMES, INTERVAL, RAM_BITS, ACT_REPLAY, sources_for

BASE = ROOT/'build/pe'
ABC = 'strash; dc2; strash; &get -n; &nf; &put; buffer; upsize; dnsize; stime -p'
CONSTR = 'set_driving_cell BUF_X1\nset_load 3.898\n'


def generic_metrics(cells):
    primitives = Counter(c['type'] for c in cells.values())
    memory = []
    for c in cells.values():
        if c['type']=='$mem_v2':
            p = c['parameters']
            memory.append({k.lower():int(p[k],2) for k in ('WIDTH','SIZE','RD_PORTS','WR_PORTS')})
        elif not c['type'].startswith('$_'):
            raise ValueError('unmapped primitive '+c['type'])
    gates = len(cells)-len(memory)
    ff = sum(n for kind,n in primitives.items() if 'DFF' in kind)
    return dict(generic_logic_cells=gates, generic_ff=ff, ram=memory,
                ram_bits=sum(m['width']*m['size'] for m in memory))


def abc_metrics(log):
    match = re.findall(r'ABC: .*?Delay\s*=\s*([0-9.]+)\s*ps',log)
    area = re.findall(r'Chip area for module .*?:\s*([0-9.]+)',log)
    unknown = [line for line in log.splitlines() if 'unknown' in line.lower()
               and 'area for cell' in line.lower() and '$mem_v2' not in line]
    if not match or not area or unknown:
        raise ValueError(f'check ABC statistics: delays={match}, area={area}, unknown={unknown}')
    return dict(logic_area_um2=float(area[-1]),abc_delay_ps=float(match[-1]))


def synth(name,lib,register_cache=False):
    if register_cache and name not in ACT_REPLAY:
        raise ValueError('only expand the 512 B activation buffer')
    run = BASE/('registered' if register_cache else 'mapped' if lib else 'generic')/name
    run.mkdir(parents=True,exist_ok=True)
    # Stop before Yosys' generic memory_map. SRAM cost is reported in bits.
    flow = ['read_verilog -sv '+' '.join(f'"{f}"' for f in sources_for(name)),
            f'synth -flatten -top {name} -run :fine',
            'opt -fast -full', *(['memory_map'] if register_cache else []),
            'opt -full', 'techmap', 'opt -fast',
            'check -assert','stat','write_json generic.json']
    if lib:
        (run/'abc.constr').write_text(CONSTR)
        (run/'map.abc').write_text(ABC+'\n')
        flow += [f'dfflibmap -liberty "{lib}"',
                 f'abc -script map.abc -liberty "{lib}" -constr abc.constr',
                 'clean', f'stat -liberty "{lib}"']
    (run/'run.ys').write_text('\n'.join(flow)+'\n')
    subprocess.run(['yosys','-ql','run.log','run.ys'],cwd=run,check=True,timeout=300)
    cells = json.loads((run/'generic.json').read_text())['modules'][name]['cells']
    result = generic_metrics(cells)
    expected = 0 if register_cache else RAM_BITS.get(name,0)
    if result['ram_bits']!=expected:
        raise ValueError(f'{name} memory changed: {result["ram"]}')
    result['replicas_at_equal_clock'] = INTERVAL[name]
    if lib:
        result.update(abc_metrics((run/'run.log').read_text()))
    print(name,result,flush=True)
    return result


def compare(lib,jobs):
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        designs = dict(zip(NAMES,pool.map(lambda n:synth(n,lib),NAMES)))
    field = 'logic_area_um2' if lib else 'generic_logic_cells'
    for name,row in designs.items():
        row['equal_clock_normalized_logic'] = row[field]*INTERVAL[name]/designs['pe01'][field]
    report = dict(yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
                  excludes=['RAM macros','interconnect','clock tree','FP rescale and accumulation'],
                  ratio_basis=field,designs=designs)
    if lib:
        report.update(liberty_sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),
                      abc_script=ABC,abc_constraints=CONSTR,abc_delay_scope='combinational estimate only')
        report['register_cache_sensitivity'] = register_cache(lib,jobs)
    return report


def register_cache(lib,jobs):
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return dict(zip(ACT_REPLAY,pool.map(lambda n:synth(n,lib,True),ACT_REPLAY)))


if __name__=='__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,help='NangateOpenCellLibrary_typical.lib')
    ap.add_argument('--jobs',type=int,default=3)
    opt = ap.parse_args()
    path = opt.lib.resolve(strict=True) if opt.lib else None
    if path and hashlib.sha256(path.read_bytes()).hexdigest()!='8d540a4d4cf6d09d27c87ad067857a9c0c2eeb023ab7a56e058cd3113db4e9b1':
        raise ValueError('unexpected Nangate45 library, check the revision')
    report = compare(path,opt.jobs)
    dest = ROOT/'results'/('pe_nangate45.json' if path else 'pe_generic.json')
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(json.dumps(report,indent=2)+'\n')
    print(dest)
