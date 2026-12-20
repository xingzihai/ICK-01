"""Matched, pre-layout A-store mapping and per-transition energy headroom."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import subprocess

from .shared_common import OUT, ROOT, digest, write
from .silicon_map import ABC, BUILD, LIB, SR, areas
from .silicon_capacity import require
from .silicon_energy import verify_energy
from .silicon_selective import STORE, verify_selective
from .silicon_rtl import ACTIVATIONS, FIXTURE

MACRO='RM_IHPSG13_1P_256x64_c2_bm_bist'
VENDOR=SR/'verilog'/(MACRO+'.v')
LEF=SR/'lef'/(MACRO+'.lef')
PARTS={'baseline':ACTIVATIONS, 'selective':STORE}
ENERGY=OUT/'silicon_energy.json'
MAP=OUT/'silicon_map.json'
SIM=OUT/'silicon_selective.json'


def source():
    return {str(p.relative_to(ROOT)):digest(p) for p in [
        *PARTS.values(), ENERGY, MAP, SIM, Path(__file__).resolve(), ROOT/'tools/silicon_map.py',
        ROOT/'tools/pe_synth.py', ROOT/'tools/compact_store.py']}


def synth(key, rtl):
    d=BUILD/'delta'/key
    d.mkdir(exist_ok=True,parents=True)
    def path(p):
        return '"'+os.path.relpath(p,d)+'"'
    top=rtl.stem
    lib=path(LIB)
    ys=[f'read_verilog -sv -lib -DSYNTHESIS -DFUNCTIONAL {path(VENDOR)}',
        f'read_verilog -sv -DICK_ARRAY_MACROS {path(rtl)}',
        f'synth -top {top} -flatten -run :fine','opt -fast -full','memory_map','opt -full',
        'techmap','opt -fast','check -assert','select -assert-none t:$mem_v2',
        'select -assert-count 20 t:'+MACRO,
        f'dfflibmap -liberty {lib}',f'abc -script map.abc -liberty {lib} -constr abc.constr',
        'clean','hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO',
        f'stat -liberty {lib}','write_json mapped.json',
        'write_verilog -noattr -nohex -nodec -noexpr netlist.v']
    (d/'map.abc').write_text(ABC+'\n')
    (d/'abc.constr').write_text('set_driving_cell sg13g2_buf_2\nset_load 6.0\n')
    (d/'map.ys').write_text('\n'.join(ys)+'\n')
    subprocess.run(['yosys','-ql','map.log','map.ys'],cwd=d,timeout=75,check=True)
    mod=json.loads((d/'mapped.json').read_text())['modules'][top]
    cells=mod['cells'].values()
    cnt=Counter(c['type'] for c in cells)
    raw={bit for c in cells if c['type']==MACRO for bit in c['connections']['A_DOUT']}
    require(len(raw)==1280,'memory data signals')
    bits=mod['ports']['rd_data']['bits']+mod['ports']['rd_scale']['bits']
    require(len(set(bits))==1280,'read output signatures')
    outputs={bit:c['type'] for c in cells for pin in c['connections']
             if pin in ('A_DOUT','X','Y','Q') for bit in c['connections'][pin]}
    driven=Counter(outputs[b] for b in bits)
    guarded=[int(b not in raw) for b in bits]
    mask=[sum(guarded[128*i:128*i+128]+guarded[1024+32*i:1056+32*i]) for i in range(8)]
    stat=float(re.findall(r'Chip area for module .*?:\s*([0-9.]+)',(d/'map.log').read_text())[-1])
    return dict(top=top,cells=dict(sorted(cnt.items())),yosys_logic_um2=stat,
                output_drivers=dict(sorted(driven.items())),masked_bits_per_lane=mask,
                outputs={s:digest(d/s) for s in ('netlist.v','mapped.json','map.ys','map.abc','abc.constr')})


def toggles():
    """Count adjacent response transitions in the 4096-read sweep; exclude first."""
    from .compact_store import lines
    from .shared_fixtures import load
    _,_,a,t,_=load(FIXTURE)
    words=[bytes.fromhex(s)[::-1] for s in lines(a,t)]
    counts=[]
    for n in range(1,9):
        start=256*(n%4)
        stream=words[start:start+256]
        def changes(x,y):
            # First token bypasses the additional clamping logic in both netlists.
            return (int.from_bytes(x,'little') ^ int.from_bytes(y,'little')).bit_count()
        code=scale=0
        for i in range(1,4096):
            prev,cur=stream[(i-1)%256],stream[i%256]
            code+=changes(prev[16:16*n],cur[16:16*n])
            scale+=changes(prev[132:128+4*n],cur[132:128+4*n])
        counts.append(dict(tokens=n,wave=n%4,code=code,scale=scale))
    return counts


def models():
    prev=json.loads(MAP.read_text())['source_sha256']
    return {str(p.relative_to(ROOT)):prev[str(p.relative_to(ROOT))] for p in (LIB,VENDOR,LEF)}


def summarize(raw):
    sim=json.loads(SIM.read_text())
    energy=json.loads(ENERGY.read_text())
    verify_selective(sim)
    verify_energy(energy)
    require(raw['fixture_sha256']==sim['fixture_sha256'] and raw['libraries']==models(),'source data')
    unit=raw['unit_um2']
    runs=raw['runs']
    require(set(unit)==set().union(*(m['cells'] for m in runs.values())) and
            all(u>0 for u in unit.values()),'unit cell areas')
    totals={}
    for k,rtl in PARTS.items():
        r=runs[k]
        c=r['cells']
        require(r['top']==rtl.stem and c[MACRO]==20 and all(type(n)==int and n>0 for n in c.values()),
                'invalid mapped cell counts')
        require(all(re.fullmatch('[a-f0-9]{64}',v) for v in r['outputs'].values()),'netlist hashes')
        expected=([0]*8 if k=='baseline' else [0]+[160]*7)
        require(r['masked_bits_per_lane']==expected and sum(r['output_drivers'].values())==1280 and
                r['output_drivers'][MACRO]==1280-sum(expected),'unexpected output gating')
        area=round(sum(n*unit[t] for t,n in c.items() if t!=MACRO),4)
        require(abs(area-r['yosys_logic_um2'])<.001,'Yosys stat')
        memory=round(c[MACRO]*unit[MACRO],4)
        totals[k]=dict(standard_cells=sum(c.values())-20,dffs=sum(v for t,v in c.items() if t.startswith('sg13g2_df')),
                       logic_um2=area,sram_um2=memory,combined_um2=round(area+memory,4))
    delta={k:round(totals['selective'][k]-v,4) for k,v in totals['baseline'].items()}
    delta['store_area_increase_pct']=round(100*delta['logic_um2']/totals['baseline']['combined_um2'],6)
    budgets={}
    for corner,table in energy['corners'].items():
        budget=[]
        for c,s,t in zip(sim['cases'],table['selective'],raw['transitions'],strict=True):
            n=c['tokens']
            require(t['tokens']==n==s['tokens'] and t['wave']==n%4 and
                    c['code_macro_reads']+c['scale_macro_reads']==s['reads'] and
                    0<=t['code']<=4095*128*(n-1) and 0<=t['scale']<=511*32*(n-1),'wave mismatch')
            count=t['code']+t['scale']
            fj=s['saved_nJ']*1e6
            budget.append(dict(tokens=n,saved_sram_clock_nJ=s['saved_nJ'],
                          extra_pJ_per_read_beat=s['break_even_added_pJ_per_read_beat'],
                          fJ_per_added_cell_per_beat=round(fj/(4096*delta['standard_cells']),6),
                          gated_output_transitions=count,
                          fJ_per_gated_output_transition=round(fj/count,6) if count else None))
        budgets[corner]=budget
    return dict(source_sha256=source(),raw=raw,totals=totals,delta=delta,budgets=budgets,
                includes_placement=False,includes_wires=False,measured_power=False,signoff=False)


def verify_delta(r):
    # Pin the matched Yosys 0.33 evidence, including both netlists and the
    # transition traces. The offline audit does not require the PDK or fixture.
    fingerprint=sha256(json.dumps(r['raw'],sort_keys=True).encode()).hexdigest()
    require(fingerprint=='142d731841d16aa8529fcf2924d45c2e1f334bd887bb38267bc17f3f8e613c39',
            'unexpected paired mapping evidence')
    require(r==summarize(r['raw']),'selective cost summary')
    require(r['delta']['standard_cells']==1326 and r['delta']['dffs']==14 and
            r['delta']['logic_um2']==12310.704 and r['delta']['sram_um2']==0,'mapped reference')
    return True


def generate():
    before=source()
    libs={str(p.relative_to(ROOT)):digest(p) for p in (LIB,VENDOR,LEF)}
    require(libs==models(),'baseline PDK mismatch')
    runs={k:synth(k,path) for k,path in PARTS.items()}
    a=areas()
    raw=dict(yosys=subprocess.check_output(['yosys','-V'],text=True).strip(),
             libraries=libs,runs=runs,fixture_sha256=digest(FIXTURE),transitions=toggles(),
             unit_um2={name:a[name] for name in sorted(set().union(*(m['cells'] for m in runs.values())))})
    result=summarize(raw)
    require(before==source(),'sources changed')
    verify_delta(result)
    return result


if __name__=='__main__':
    r=generate()
    write(OUT/'silicon_delta.json',r)
    print(r['totals'],r['delta'])
