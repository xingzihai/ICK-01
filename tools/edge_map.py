"""Hierarchy-preserving, counted technology maps for gated one-wave clusters."""
from pathlib import Path
import argparse
import json
import os
import re
import subprocess
from .edge_common import FILES,ROOT,BUILD,OUT,edge_id,digest
from .shared_common import write
from .shared_map import cell_areas,expand
from .array_map import MACROS,LIB_SHA,ABC,CONSTR

STUB=ROOT/'rtl/edge_cells.sv'


def mapped(lib,areas,narrow):
    d=BUILD/('narrow' if narrow else 'wide')
    d.mkdir(exist_ok=True,parents=True)
    (d/'abc.constr').write_text(CONSTR)
    (d/'map.abc').write_text(ABC+'\n')
    ys=['read_verilog -sv -DICK_ARRAY_MACROS -DICK_EDGE_CELLS '+
        ' '.join(f'"{os.path.relpath(f,d)}"' for f in [STUB,*FILES]),
        f'chparam -set NARROW {int(narrow)} ick_edge_array',
        'synth -top ick_edge_array -run :fine','opt -fast -full','memory_map','opt -full',
        'techmap','opt -fast','check -assert','select -assert-none t:$mem_v2',
        f'dfflibmap -liberty "{lib}"',f'abc -script map.abc -liberty "{lib}" -constr abc.constr',
        'clean',f'stat -liberty "{lib}"','write_json mapped.json',
        'write_verilog -noattr -noexpr -nohex -nodec netlist.v']
    (d/'map.ys').write_text('\n'.join(ys)+'\n')
    subprocess.run(['yosys','-ql','map.log','map.ys'],cwd=d,check=True,timeout=600)
    mods=json.loads((d/'mapped.json').read_text())['modules']
    # Count explicit black boxes as physical leaves, not empty implementations.
    for cell in ("CLKGATETST_X4","AND2_X4"):
        if "blackbox" not in mods.pop(cell)["attributes"]: raise ValueError(cell)
    counts=expand(mods,'ick_edge_array')
    ram={'fakeram45_1024x32':192,'fakeram45_256x16':96 if narrow else 32,
         'fakeram45_128x256':1 if narrow else 9}
    if any(counts[k]!=v for k,v in ram.items()) or counts['CLKGATETST_X4']!=16:
        raise ValueError('RAM or integrated clock gate count')
    split=mods['ick_edge_split']
    if sum(c['type']=='AND2_X4' for c in split['cells'].values())!=2560:
        raise ValueError('missing AND gates')
    for p,bank in [('low','left'),('high','right')]:
        for i in range(1280):
            c=split['cells'][f'gate[{i}].{bank}']['connections']
            if c['A1']!=[split['ports']['source']['bits'][i]] or c['ZN']!=[split['ports'][p]['bits'][i]]:
                raise ValueError('wrong isolation gate')
    logic=sum(v*areas[k] for k,v in counts.items() if k not in ram)
    mem=sum(v*areas[k] for k,v in ram.items())
    all_cells=dict(sorted(counts.items()))
    return dict(narrow=narrow,physical_sram_B=1024*(784+36),logical_sram_B=817*1024,
                memories=ram,macro_area_um2=round(mem,3),logic_area_um2=round(logic,3),
                mapped_area_um2=round(logic+mem,3),clock_gates=counts['CLKGATETST_X4'],
                split_and=2560,cells=all_cells,netlist_sha256=digest(d/'netlist.v'),
                mapped_sha256=digest(d/'mapped.json'))


def report(lib,memdir):
    areas=cell_areas(lib)
    for name,(_,h) in MACROS.items():
        f=memdir/(name+'.lib')
        if digest(f)!=h:
            raise ValueError('memory library changed')
        areas[name]=float(re.search(r'\barea\s*:\s*([0-9.]+)',f.read_text())[1])
    src=edge_id()
    cases=[]
    for narrow in (False,True):
        cases.append(mapped(lib,areas,narrow))
        print(narrow,cases[-1]['mapped_area_um2'],flush=True)
    if edge_id()!=src:
        raise ValueError('RTL changed')
    return dict(rtl_sha256=src,lib_sha256=LIB_SHA,macro_sha256={k:v[1] for k,v in MACROS.items()},
                stub_sha256=digest(STUB),script_sha256=digest(Path(__file__)),
                yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
                includes_cts=False,includes_trunk_repeaters=False,cases=cases)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--lib',type=Path,default=ROOT/'build/pe/deps/verified.lib')
    p.add_argument('--memdir',type=Path,default=ROOT/'build/array/lib')
    args=p.parse_args()
    write(OUT/'edge_map.json',report(args.lib.resolve(),args.memdir.resolve()))
