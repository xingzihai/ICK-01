"""Map both compute lanes plus the control logic, accounting for all SRAM tiles."""
import json
import argparse
from collections import Counter
from pathlib import Path
import os
import re
import subprocess
from .array_rtl import FILES, BUILD, ROOT, rtl_digest
from .pe_synth import ABC,CONSTR
from .projection_synth import LIB_SHA
from .projection_sta import digest

MACROS={'fakeram45_1024x32':(56,'713385b60a8e3b0268525b6f5b8ebfcf546f7ff4da2270c13c8b26feb9eb3418'),
        'fakeram45_256x16':(4,'1226b624618d90376b0af26ed788adcfe8e8a57e78e2c10b3583f656f7a039e0'),
        'fakeram45_128x256':(1,'768fff11c01f97f6385b5512cd48bf6891765caa73f1c6bada12f3044b8284a0')}


def map_design(lib,memdir):
    if digest(lib)!=LIB_SHA:
        raise ValueError('wrong cell library')
    instances={}
    for name,(count,expected) in MACROS.items():
        f=memdir/(name+'.lib')
        if digest(f)!=expected:
            raise ValueError('unexpected SRAM model '+name)
        area=float(re.search(r'\barea\s*:\s*([0-9.]+)',f.read_text())[1])
        instances[name]=dict(count=count,area_um2=area,sha256=expected)
    d=BUILD/'mapped'
    d.mkdir(parents=True,exist_ok=True)
    (d/'abc.constr').write_text(CONSTR)
    (d/'map.abc').write_text(ABC+'\n')
    src=rtl_digest()
    flow=['read_verilog -sv -DICK_ARRAY_MACROS '+' '.join(f'"{os.path.relpath(f,d)}"' for f in FILES),
          'synth -top ick_array -flatten -run :fine', 'opt -fast -full',
          'select -assert-count 56 t:fakeram45_1024x32',
          'select -assert-count 4 t:fakeram45_256x16',
          'select -assert-count 1 t:fakeram45_128x256',
          'memory_map','opt -full','techmap','opt -fast','check -assert',
          'select -assert-none t:$mem_v2',f'dfflibmap -liberty "{lib}"',
          f'abc -script map.abc -liberty "{lib}" -constr abc.constr',
          'clean',f'stat -liberty "{lib}"','write_json mapped.json',
          'write_verilog -noattr -noexpr -nohex -nodec netlist.v']
    (d/'run.ys').write_text('\n'.join(flow)+'\n')
    subprocess.run(['yosys','-ql','run.log','run.ys'],cwd=d,timeout=600,check=True)
    top=json.loads((d/'mapped.json').read_text())['modules']['ick_array']
    counts=Counter(c['type'] for c in top['cells'].values())
    log=(d/'run.log').read_text()
    # Sum only the used cell types and check against Yosys; blackbox areas
    # are taken from the separate SRAM timing models.
    areas={}
    for block in re.split(r'(?m)^\s*cell\s*\(',lib.read_text())[1:]:
        area=re.search(r'\barea\s*:\s*([0-9.]+)',block)
        if area: areas[block.split(')')[0].strip()]=float(area[1])
    logic=sum(count*areas[k] for k,count in counts.items() if k not in MACROS)
    checked=float(re.findall(r'Chip area for module .*?:\s*([0-9.]+)',log)[-1])
    if abs(logic-checked)>0.01 or any(counts[k]!=v[0] for k,v in MACROS.items()):
        raise ValueError('unaccounted cell or SRAM area')
    memory=sum(instances[k]['area_um2']*counts[k] for k in MACROS)
    ports={direction:sum(len(v['bits']) for v in top['ports'].values() if v['direction']==direction)
           for direction in ('input','output')}
    if src!=rtl_digest():
        raise RuntimeError('RTL changed during synthesis')
    return dict(yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
                rtl_sha256=src,netlist_sha256=digest(d/'netlist.v'),liberty_sha256=LIB_SHA,
                ports=ports,models=instances,logic_area_um2=round(logic,3),macro_area_um2=round(memory,3),
                cell_plus_macro_um2=round(logic+memory,3),macro_fraction=memory/(logic+memory),
                cell_counts=dict(sorted(counts.items())),logical_sram_B=235520,
                placement_included=False,production_memory_qualified=False)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--lib',type=Path,default=ROOT/'build/pe/deps/verified.lib')
    ap.add_argument('--memdir',type=Path,default=BUILD/'lib')
    args=ap.parse_args()
    r=map_design(args.lib.resolve(),args.memdir)
    (ROOT/'results/array_mapped.json').write_text(json.dumps(r,indent=2)+'\n')
    print({k:v for k,v in r.items() if k not in ('models','cell_counts')})
