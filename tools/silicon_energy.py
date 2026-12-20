"""SG13G2 conditional clock energy. Count accesses, not instantiated SRAMs."""
import json
import re
from pathlib import Path

from .shared_common import ROOT, OUT, digest, write
from .silicon_capacity import SHAPES, require
from .silicon_map import SR
from .silicon_pdk import LOCK

SUFFIX={'typ':'typ_1p20V_25C','slow':'slow_1p08V_125C','fast':'fast_1p32V_m55C'}
POWER={'read':'A_MEN&!A_WEN&A_REN','write':'A_MEN&A_WEN&!A_REN','off':'!A_MEN&!A_WEN&!A_REN'}
CAP=OUT/'silicon_capacity.json'


def library(name,corner):
    return SR/'lib'/f'RM_IHPSG13_1P_{name}_c2_bm_bist_{SUFFIX[corner]}.lib'


def extract(f):
    text=f.read_text()
    require(re.search(r'internal_power\s+unit\s*:\s*"1e-12 \* J/toggle',text),'wrong internal energy unit')
    clk=text.split('pin(A_CLK)',1)[1].split('bus(A_DIN)',1)[0]
    table={}
    for block in clk.split('internal_power()')[1:]:
        key=''.join(re.search(r'when\s*:\s*"([^"]+)"',block)[1].split())
        v=re.findall(r'(?:rise|fall)_power\("scalar"\)\s*\{\s*values\s*\(([-\d.eE+]+)\)',block)
        require(len(v)==2 and key not in table,'unknown power arc')
        table[key]=sum(map(float,v))
    require(len(table)==8,'missing conditions')
    return dict(sha256=digest(f),**{op:table[key] for op,key in POWER.items()})


def estimate(data):
    locked=json.loads(LOCK.read_text())['files']
    cases=json.loads(CAP.read_text())['cases']
    corners={}
    require(set(data)==set(SUFFIX),'corners')
    for corner,tables in data.items():
        require(set(tables)==set(SHAPES),'SRAM shapes')
        for shape,t in tables.items():
            f=library(shape,corner)
            require(t['sha256']==locked[str(f.relative_to(ROOT/'build/silicon/pdk/catalog'))]
                    and t['off']==0 and min(t['read'],t['write'])>0,'unknown SRAM')
        energies={}
        for name,c in cases.items():
            def sum_pj(port,op):
                return sum(tables[k][op]*n for k,n in c[port+'_columns'].items())
            def subtotal(prefix,n,op):
                return round(n*(sum_pj(prefix,op)+sum_pj('scale' if prefix=='w' else 'a_scale',op)/8)/1000,6)
            # One command: 4096 reads, 512 scale reads. Input fills need
            # 256 activation writes and 4096 writes per enabled W slot.
            wr=subtotal('w',4096,'read')
            ar=subtotal('a',4096,'read')
            energies[name]=dict(W_read_one_cluster=wr,W_fill_one_slot=subtotal('w',4096,'write'),
                                A_read_shared=ar,A_fill_shared=subtotal('a',256,'write'),
                                group_8_read=round(ar+8*wr,6))
        a=tables['256x64']['read']
        base=energies['current']
        savings=[]
        for n in range(1,9):
            reads=2*n*4096+((n+1)//2)*512
            saved=round(base['A_read_shared']-reads*a/1000,6)
            savings.append(dict(tokens=n,reads=reads,saved_nJ=saved,
                 percent_of_group_reads=round(100*saved/base['group_8_read'],4),
                 break_even_added_pJ_per_read_beat=round(saved*1000/4096,6)))
        corners[corner]=dict(command_nJ=energies,selective=savings)
    return dict(source_sha256={str(p.relative_to(ROOT)):digest(p) for p in (Path(__file__),CAP,LOCK)},
                clock_pJ=data,corners=corners,includes_clock_tree=False,includes_IO=False,
                includes_leakage=False,includes_compute=False,signoff=False)


def verify_energy(r):
    require(r==estimate(r['clock_pJ']),'SRAM energy')
    require(r['clock_pJ']['typ']['256x64']['read']==49.634,'TT calibration')
    return True


if __name__=='__main__':
    result=estimate({c:{s:extract(library(s,c)) for s in SHAPES} for c in SUFFIX})
    verify_energy(result)
    write(OUT/'silicon_energy.json',result)
    print(result['corners']['typ'])
