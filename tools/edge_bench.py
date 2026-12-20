"""Check the compact gated cluster against the prior full-window packet set."""
import argparse
from hashlib import sha256
from pathlib import Path
import os
import numpy as np
from .edge_common import ROOT,OUT,BUILD,FILES,edge_id,digest
from .shared_common import run,write,verilator
from .shared_fixtures import load
from .shared_bench import packets

TB=ROOT/'tests/edge_tb.sv'
# wave, count, mask, spare bank
JOBS=[(w,8,255,False) for w in range(4)]+[(3,8,m,False) for m in (15,240,1)]+[
    (3,8,3,True),(3,8,17,True),(3,8,17,True),(1,5,128,True),(0,1,255,False),
    (0,1,1,False),(2,4,255,False)]
CROSS=[(0,8,15,False),(0,8,128,False)]


def simulate(d,mode):
    if mode=='cross':
        ivl=os.environ.get('IVL_DIR')
        run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012','-s','edge_tb','-DSHORT','-DICK_ARRAY_MACROS','-o','sim',*FILES,TB],d)
        return run(['vvp',*(['-M',ivl] if ivl else []),'sim'],d,timeout=660)
    exe,env=verilator()
    params=[f"-GNARROW=1'b{int(mode=='narrow')}",f"-GGATING=1'b{int(mode!='bypass')}",
            f"-GISOLATE=1'b{int(mode!='bypass')}"]
    run([exe,'--lint-only','-Wall','-Wno-DECLFILENAME','-DICK_ARRAY_MACROS',*params,
         '--top-module','ick_edge_array',*FILES],d,env)
    run([exe,'--binary','--timing','-j','4','-DICK_ARRAY_MACROS',*params,
         '--top-module','edge_tb',*FILES,TB],d,env,timeout=640)
    return run([d/'obj_dir/Vedge_tb'],d,env,timeout=540)


def validate(mode,log,text,y):
    fields='job wave tokens mask cycles compute_edges weight_edges input_stalls blocked0 source_toggles low_toggles high_toggles'.split()
    rows=[dict(zip(fields,map(int,s.split()[1:]),strict=True)) for s in log.splitlines() if s.startswith('WAVE ')]
    short=mode=='cross'
    if not short and 'RECOVERED' not in log.splitlines():
        raise ValueError('missing fault recovery')
    expected={}
    actual=np.zeros_like(y)
    for j,(r,(w,n,m,swap)) in enumerate(zip(rows,CROSS if short else JOBS,strict=True)):
        if (r['job'],r['wave'],r['tokens'],r['mask'])!=(j,w,n,m):
            raise ValueError('missing job')
        random=(j==1 if short else j in (9,10))
        hold=(j==0 if short else j==6)
        if random:
            if r['cycles']<=4123 or not r['input_stalls']:
                raise ValueError('no input hold')
        elif r['cycles']!=4123+1024*hold or r['blocked0']!=1024*hold:
            raise ValueError('latency or backpressure')
        if mode=='bypass' or j==12:
            if r['compute_edges']!=8*r['cycles'] or r['weight_edges']!=8*r['cycles']:
                raise ValueError('clock bypass')
        elif not random and (r['compute_edges']!=4121*m.bit_count() or r['weight_edges']!=4098*m.bit_count()):
            raise ValueError(('unexpected active clock count',r))
        for k,mask in [('low_toggles',15),('high_toggles',240)]:
            if r[k]!=(r['source_toggles'] if (mode=='bypass' or mask&m) else 0):
                raise ValueError('inactive branch switched')
        if r['source_toggles']<=0:
            raise ValueError('missing activity')
        for c in range(8):
            if (m>>c)&1:
                b=7-c if swap else c
                for t in range(16):
                    expected[j,b,t]=((1<<n)-1,y[b,w*8:w*8+n,t].tobytes()+bytes(4*(8-n)))
    total=sum(mask.bit_count() for mask,_ in expected.values())
    for line in text.splitlines():
        j,b,t,mask,data=line.split()
        j,b,t=map(int,(j,b,t))
        raw=bytes.fromhex(data)[::-1]
        if expected.pop((j,b,t),None)!=(int(mask,16),raw):
            raise ValueError('output mismatch, duplicate or bad tail')
        if not short and j<4:
            actual[b,j*8:j*8+8,t]=np.frombuffer(raw,'<f4')
    if expected or (not short and actual.tobytes()!=y.tobytes()):
        raise ValueError('missing outputs')
    return dict(matched=total,main_sha256=None if short else sha256(actual.tobytes()).hexdigest(),
                trace_sha256=sha256(text.encode()).hexdigest(),jobs=rows,recovered=not short)


def report(real,mode):
    data=load(real)
    d=BUILD/'sim'/mode
    d.mkdir(exist_ok=True,parents=True)
    src=edge_id()
    packets(d,data)
    log=simulate(d,mode)
    (d/'run.log').write_text(log)
    print(log,flush=True)
    if edge_id()!=src:
        raise ValueError('RTL changed during simulation')
    return dict(mode=mode,script_sha256=digest(Path(__file__)),tb_sha256=digest(TB),rtl_sha256=src,
                fixture_sha256=digest(real),**validate(mode,log,(d/'observed.txt').read_text(),data[-1]))


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--mode',choices=('wide','bypass','narrow','cross'),default='wide')
    ap.add_argument('--real',type=Path,default=ROOT/'build/shared/real.npz')
    args=ap.parse_args()
    write(OUT/('edge_'+args.mode+'.json'),report(args.real,args.mode))
