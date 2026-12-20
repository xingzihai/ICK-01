"""Hierarchy-preserving Nangate45 comparisons at fixed eight-cluster capacity."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
from .shared_common import ROOT, OUT, BUILD, SOURCES, digest, rtl_id, write
from .array_map import MACROS,LIB_SHA,ABC,CONSTR


def cell_areas(lib):
    if digest(lib)!=LIB_SHA:
        raise ValueError('unexpected logic library')
    areas={}
    for block in re.split(r'(?m)^\s*cell\s*\(',lib.read_text())[1:]:
        match=re.search(r'\barea\s*:\s*([0-9.]+)',block)
        if match:
            areas[block.split(')')[0].strip()]=float(match[1])
    return areas


def expand(mods,top):
    cache={}
    def recurse(mod):
        if mod not in cache:
            counts=Counter()
            for cell in mods[mod]['cells'].values():
                k=cell['type']
                if k in mods and k not in MACROS:
                    counts.update(recurse(k))
                else:
                    counts[k]+=1
            cache[mod]=counts
        return cache[mod]
    return recurse(top)


def mapped(n,relay,lib,areas):
    old=n==0
    d=BUILD/('baseline' if old else f'group{n}_r{relay}')
    top='ick_array' if old else 'ick_shared_array'
    d.mkdir(parents=True,exist_ok=True)
    (d/'abc.constr').write_text(CONSTR)
    (d/'map.abc').write_text(ABC+'\n')
    files=SOURCES[:-3]+[ROOT/'rtl/ick_array.sv'] if old else SOURCES
    flow=['read_verilog -sv -DICK_ARRAY_MACROS '+' '.join(f'"{os.path.relpath(f,d)}"' for f in files)]
    if not old:
        flow.append(f'chparam -set N {n} -set RELAY {relay} {top}')
    flow.extend([f'synth -top {top} -run :fine','opt -fast -full','memory_map','opt -full',
                 'techmap','opt -fast','check -assert','select -assert-none t:$mem_v2',
                 f'dfflibmap -liberty "{lib}"',f'abc -script map.abc -liberty "{lib}" -constr abc.constr',
                 'clean',f'stat -liberty "{lib}"','write_json mapped.json',
                 'write_verilog -noattr -noexpr -nohex -nodec netlist.v'])
    (d/'map.ys').write_text('\n'.join(flow)+'\n')
    subprocess.run(['yosys','-ql','map.log','map.ys'],cwd=d,timeout=480,check=True)
    mods=json.loads((d/'mapped.json').read_text())['modules']
    actual,=[k for k,v in mods.items() if 'top' in v['attributes']]
    if not actual.endswith(top):
        raise ValueError('unexpected top')
    counts=expand(mods,actual)
    n=max(n,1)
    expected={'fakeram45_1024x32':32+24*n,'fakeram45_256x16':4*n,'fakeram45_128x256':1}
    if any(counts[k]!=v for k,v in expected.items()):
        raise ValueError('missing active memory')
    logic=sum(areas[k]*v for k,v in counts.items() if k not in MACROS)
    macro=sum(areas[k]*v for k,v in expected.items())
    check=float(re.findall(r'Chip area for top module .*?:\s*([0-9.]+)',(d/'map.log').read_text())[-1])
    if abs(check-logic)>.01:
        raise ValueError((check,logic))
    per_group_B=1024*(98*n+132)
    return dict(n=n,relay=bool(relay),baseline=old,groups=8//n,netlist_sha256=digest(d/'netlist.v'),
                mapped_sha256=digest(d/'mapped.json'),per_group_cells=dict(sorted(counts.items())),
                group_macro_count=sum(expected.values()),group_logic_um2=round(logic,3),
                group_macro_um2=round(macro,3),group_B=per_group_B,
                eight_cluster_sram_B=(8//n)*per_group_B,eight_cluster_um2=round((8//n)*(macro+logic),3))


def compare(lib,memdir):
    areas=cell_areas(lib)
    for name,(_,sha) in MACROS.items():
        f=memdir/(name+'.lib')
        if digest(f)!=sha:
            raise ValueError('unexpected SRAM model')
        areas[name]=float(re.search(r'\barea\s*:\s*([0-9.]+)',f.read_text())[1])
    start=rtl_id()
    cases=[]
    for n,r in [(8,1),(0,0),(4,1),(2,1),(8,0),(1,1)]:
        case=mapped(n,r,lib,areas)
        print('group',n,'relay',r,case['eight_cluster_um2'],flush=True)
        cases.append(case)
    if rtl_id()!=start:
        raise ValueError('changed RTL during mapping')
    return dict(rtl_sha256=start,original_top_sha256=digest(ROOT/'rtl/ick_array.sv'),
                script_sha256=digest(Path(__file__)),yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
                lib_sha256=LIB_SHA,macro_sha256={k:v[1] for k,v in MACROS.items()},
                cases=cases,placement=False,includes_trunk_buffers=False)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,default=ROOT/'build/pe/deps/verified.lib')
    ap.add_argument('--memdir',type=Path,default=ROOT/'build/array/lib')
    args=ap.parse_args()
    write(OUT/'shared_map.json',compare(args.lib.resolve(),args.memdir.resolve()))
