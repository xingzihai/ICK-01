"""Four-state pulse and command-mask transitions for the RTL gating view."""
import os
from pathlib import Path
import re
from .edge_common import BUILD,OUT,ROOT,digest
from .shared_common import run,write

TB=ROOT/'tests/edge_gate_tb.sv'
SRC=ROOT/'rtl/ick_edge_gate.sv'


def report():
    d=BUILD/'gate'
    d.mkdir(parents=True,exist_ok=True)
    ivl=os.environ.get('IVL_DIR')
    run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012','-s','edge_gate_tb',
         '-o','sim',SRC,TB],d)
    log=run(['vvp',*(['-M',ivl] if ivl else []),'sim'],d)
    count,=re.findall(r'^PASS 65025 (\d+)$',log,re.M)
    # Every nonempty value serves as a requested mask 3 * 255 times.
    expected=2+3*255*sum(bool((v&1) or (v&128 and not v&32)) for v in range(1,256))
    if int(count)!=expected:
        raise ValueError('wrong number of pulses')
    return dict(source_sha256={str(p.relative_to(ROOT)):digest(p)
                for p in (SRC,TB,Path(__file__).resolve())},pairs=255**2,passed_pulses=int(count),
                delayed_cells=False)


if __name__=='__main__':
    result=report()
    write(OUT/'edge_gate.json',result)
    print(result)
