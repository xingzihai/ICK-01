"""Map the entire projection, including the frame buffer, to the locked library."""
import argparse
import json
import os
import subprocess
from hashlib import sha256
from pathlib import Path
from .pe_synth import ABC,CONSTR,generic_metrics,abc_metrics
from .projection_rtl import ROOT,BUILD,FILES,sources_digest

LIB_SHA='8d540a4d4cf6d09d27c87ad067857a9c0c2eeb023ab7a56e058cd3113db4e9b1'


def synth(lib):
    d=BUILD/('mapped' if lib else 'generic')
    d.mkdir(parents=True,exist_ok=True)
    # Function-generated wire names embed the source path. Keep these names
    # stable when exactly the same checkout is unpacked in another directory.
    script=['read_verilog -sv '+' '.join(f'"{os.path.relpath(f,d)}"' for f in FILES),
            'synth -flatten -top ick_projection -run :fine',
            'opt -fast -full','memory_map','opt -full','techmap','opt -fast',
            'check -assert','stat','write_json generic.json']
    digest=sources_digest()
    if lib:
        lib=lib.resolve(strict=True)
        if sha256(lib.read_bytes()).hexdigest()!=LIB_SHA:
            raise ValueError('wrong Nangate library')
        (d/'map.abc').write_text(ABC+'\n')
        (d/'abc.constr').write_text(CONSTR)
        script.extend([f'dfflibmap -liberty "{lib}"',
                       f'abc -script map.abc -liberty "{lib}" -constr abc.constr',
                       'clean', f'stat -liberty "{lib}"',
                       'write_verilog -noattr -noexpr -nohex -nodec netlist.v',
                       'design -reset',
                       f'read_liberty -ignore_miss_func -ignore_miss_dir "{lib}"',
                       'write_verilog -noattr cells.v'])
    (d/'run.ys').write_text('\n'.join(script)+'\n')
    subprocess.run(['yosys','-ql','run.log','run.ys'],cwd=d,check=True,timeout=360)
    cells=json.loads((d/'generic.json').read_text())['modules']['ick_projection']['cells']
    out=generic_metrics(cells)
    if out['ram_bits']!=0:
        raise ValueError('all memories must be included')
    out.update(yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),rtl_sha256=digest,
               buffer_implementation='registers',top='ick_projection')
    if lib:
        out.update(abc_metrics((d/'run.log').read_text()))
        out.update(liberty_sha256=LIB_SHA,abc_script=ABC,abc_constraints=CONSTR,
                   netlist_sha256=sha256((d/'netlist.v').read_bytes()).hexdigest())
    if digest!=sources_digest():
        raise RuntimeError('RTL changed during synthesis')
    (d/'sources.sha256').write_text(digest+'\n')
    return out


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--lib',type=Path)
    lib=p.parse_args().lib
    result=synth(lib)
    f=ROOT/'results'/('projection_mapped.json' if lib else 'projection_generic.json')
    f.write_text(json.dumps(result,indent=2)+'\n')
    print(result)
