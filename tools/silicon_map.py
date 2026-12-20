"""IHP physical partitions: one reusable PE, and the full eight-cluster interconnect."""
from pathlib import Path
from collections import Counter
import re,os,subprocess,json
from .shared_common import ROOT,OUT,digest,write
from .silicon_rtl_source import FILES,verify
from .array_map import ABC

BUILD=ROOT/'build/silicon'
PDK=BUILD/'pdk/catalog/ihp-sg13g2'
SC=PDK/'libs.ref/sg13g2_stdcell'
SR=PDK/'libs.ref/sg13g2_sram'
LIB=SC/'lib/sg13g2_stdcell_typ_1p20V_25C.lib'
SHAPES={'256x64':20,'2048x64':32,'2048x32':32,'1024x16':16}
MACROS={'RM_IHPSG13_1P_'+s+'_c2_bm_bist':n for s,n in SHAPES.items()}
PE='ick_projection'
TOP='ick_silicon_array'
VENDOR=[SR/'verilog'/(n+'.v') for n in MACROS]


def inputs():
    return {str(p.relative_to(ROOT)):digest(p) for p in [*FILES,*VENDOR,LIB,
        *[SR/'lef'/(n+'.lef') for n in MACROS],Path(__file__).resolve(),ROOT/'tools/silicon_rtl_source.py']}


def areas():
    a={}
    for x in re.split(r'(?m)^\s*cell\s*\(',LIB.read_text())[1:]:
        m=re.search(r'\barea\s*:\s*([0-9.]+)',x)
        if m: a[x.split(')')[0].strip()]=float(m[1])
    for name in MACROS:
        x,y=re.search(r'SIZE ([\d.]+) BY ([\d.]+)',(SR/'lef'/(name+'.lef')).read_text()).groups()
        a[name]=float(x)*float(y)
    return a


def synthesis(part):
    d=BUILD/part
    d.mkdir(exist_ok=True,parents=True)
    def path(p):
        return '"'+os.path.relpath(p,d)+'"'
    top=PE if part=='pe' else TOP
    ys=[]
    if part=='fabric':
        view=FILES[-2].read_text().replace('CLKGATETST_X4 icg(.CK(clk),.E(enable),.SE(scan_enable),.GCK(gated));',
                'sg13g2_slgcp_1 icg(.CLK(clk),.GATE(enable),.SCE(scan_enable),.GCLK(gated));')
        view=view.replace('AND2_X4','sg13g2_and2_2').replace('.A1(source','.A(source').replace('.A2(pass','.B(pass').replace('.ZN(','.X(')
        (d/'io.sv').write_text(view)
        (d/'cells.v').write_text('(* blackbox *) module sg13g2_slgcp_1(input CLK,GATE,SCE,output GCLK); endmodule\n'
            '(* blackbox *) module sg13g2_and2_2(input A,B,output X); endmodule\n')
        ys.append('read_verilog -sv -lib -DSYNTHESIS -DFUNCTIONAL '+' '.join(map(path,[*VENDOR,FILES[6]])))
        ys.append('read_verilog -sv -DICK_EDGE_CELLS -DICK_ARRAY_MACROS cells.v io.sv '+
                  ' '.join(map(path,[*FILES[7:-2],FILES[-1]])))
    else:
        ys.append('read_verilog -sv '+' '.join(map(path,FILES[:7])))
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
    subprocess.run(['yosys','-ql','map.log','map.ys'],cwd=d,check=True,timeout=480)
    mod=json.loads((d/'mapped.json').read_text())['modules'][top]
    counts=Counter(x['type'] for x in mod['cells'].values())
    if part=='fabric':
        if any(counts[k]!=v for k,v in {**MACROS,PE:16,'sg13g2_slgcp_1':16}.items()):
            raise ValueError(counts)
        if counts['sg13g2_and2_2']<2560: raise ValueError('split gates')
    a=areas()
    return dict(top=top,cells=dict(sorted(counts.items())),pins=sum(len(p['bits']) for p in mod['ports'].values()),
                logic_um2=round(sum(n*a[k] for k,n in counts.items() if k not in MACROS and k!=PE),4),
                macro_um2=round(sum(n*a[k] for k,n in counts.items() if k in MACROS),4),
                outputs={s:digest(d/s) for s in ('netlist.v','mapped.json','map.ys')})


def generate():
    verify()
    before=inputs()
    pe=synthesis('pe')
    print('PE',pe['logic_um2'],flush=True)
    net=synthesis('fabric')
    if inputs()!=before: raise ValueError('input changed')
    total=16*pe['logic_um2']+net['logic_um2']+net['macro_um2']
    return dict(source_sha256=before,pe=pe,fabric=net,total_um2=round(total,4),
                cells=sum(pe['cells'].values())*16+sum(net['cells'].values())-16,
                sram_KiB=840,explicit_dont_use=['sg13g2_slgcp_1'],signoff=False)


if __name__=='__main__':
    r=generate()
    write(OUT/'silicon_map.json',r)
    print(r['cells'],r['total_um2'])
