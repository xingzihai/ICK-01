"""Map registered partitions separately with identical libraries and ABC parameters."""
from collections import Counter
import json, os, subprocess
from .shared_common import ROOT, OUT, digest, write
from .array_map import ABC
from .silicon_map import LIB, MACROS, VENDOR, PE, areas

BUILD=ROOT/'build/pipe'
TOP={'pe': PE, 'lane':'ick_pipe_lane', 'fabric':'ick_pipe_array'}
RTL=ROOT/'rtl'
GATE=RTL/'ick_edge_gate.sv'
PROJ=RTL/'ick_pipe_projection.sv'
LANE=RTL/'ick_pipe_lane.sv'
FILES={'pe':[RTL/'pe04.sv',RTL/'ick_pipe_reduce.sv',PROJ],
       'lane':[RTL/'ick_pipe_weight_store.sv',LANE],
       'fabric':[RTL/'ick_silicon_selective_store.sv',RTL/'ick_pipe_array.sv']}
STUB={'lane':PROJ,'fabric':LANE}


def synthesis(part,run=True):
    d=BUILD/part
    d.mkdir(exist_ok=True,parents=True)
    def path(p):
        return '"'+os.path.relpath(p,d)+'"'
    top=TOP[part]
    src=FILES[part].copy()
    ys=[]
    command='read_verilog -sv '
    if part in STUB:
        stubs=[*VENDOR,STUB[part]]
        src+=stubs
        ys.append('read_verilog -sv -lib -DSYNTHESIS -DFUNCTIONAL '+' '.join(map(path,stubs)))
    if part=='lane':
        src.append(GATE)
        view=GATE.read_text().split('endmodule')[0].replace(
            'CLKGATETST_X4 icg(.CK(clk),.E(enable),.SE(scan_enable),.GCK(gated));',
            'sg13g2_slgcp_1 icg(.CLK(clk),.GATE(enable),.SCE(scan_enable),.GCLK(gated));')
        (d/'io.sv').write_text(view+'endmodule\n')
        (d/'cells.v').write_text('(* blackbox *) module sg13g2_slgcp_1(input CLK,GATE,SCE,output GCLK); endmodule\n')
        command+='-DICK_EDGE_CELLS cells.v io.sv '
    ys.append(command+' '.join(map(path,FILES[part])))
    inputs={str(p.relative_to(ROOT)):digest(p) for p in [*src,LIB]}
    (d/'map.abc').write_text(ABC+'\n')
    (d/'abc.constr').write_text('set_driving_cell sg13g2_buf_2\nset_load 6.0\n')
    lib=path(LIB)
    ys.extend([f'synth -top {top} -flatten -run :fine','opt -fast -full','memory_map','opt -full',
               'techmap','opt -fast','check -assert','select -assert-none t:$mem_v2',
               f'dfflibmap -liberty {lib}',f'abc -script map.abc -liberty {lib} -constr abc.constr',
               'clean','hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO',
               f'stat -liberty {lib}','write_json mapped.json',
               'write_verilog -noattr -nohex -nodec -noexpr netlist.v'])
    (d/'map.ys').write_text('\n'.join(ys)+'\n')
    if run:
        subprocess.run(['yosys','-ql','map.log','map.ys'],cwd=d,check=True,timeout=480)
    mod=json.loads((d/'mapped.json').read_text())['modules'][top]
    counts=Counter(x['type'] for x in mod['cells'].values())
    expected={'pe':{},'lane':{**{k:v//8 for k,v in MACROS.items() if '256x64' not in k},
              PE:2,'sg13g2_slgcp_1':3}, 'fabric':{str(VENDOR[0].stem):20,TOP['lane']:8}}[part]
    if {k:v for k,v in counts.items() if k in MACROS or k in TOP.values() or k=='sg13g2_slgcp_1'}!=expected:
        raise ValueError(counts)
    a=areas()
    return dict(source_sha256=inputs,top=top,cells=dict(sorted(counts.items())),pins=sum(len(p['bits']) for p in mod['ports'].values()),
                logic_um2=round(sum(n*a[k] for k,n in counts.items() if k not in MACROS and k not in TOP.values()),4),
                macro_um2=round(sum(n*a[k] for k,n in counts.items() if k in MACROS),4),
                outputs={s:digest(d/s) for s in ('netlist.v','mapped.json','map.ys')})


def generate():
    parts={part:synthesis(part) for part in TOP}
    return summarize(parts)


def summarize(parts):
    w={'pe':16,'lane':8,'fabric':1}
    total=sum(w[k]*(p['logic_um2']+p['macro_um2']) for k,p in parts.items())
    return dict(**parts,total_um2=round(total,4),sram_KiB=840,
                explicit_dont_use=['sg13g2_slgcp_1'],signoff=False)


if __name__=='__main__':
    r=generate()
    write(OUT/'pipe_map.json',r)
    print(r['total_um2'])
