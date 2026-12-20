"""Replay activity on distinct top-level A distribution nets after the last logic cell."""
import argparse, json, os, subprocess
from pathlib import Path
import numpy as np
from .pipe_flow import BUILD, ROOT, OUT, CON, SC, SR, LOCAL, digest, write, require
from .silicon_links import read
from .shared_fixtures import load

DIR=BUILD/'bus'
SIL=ROOT/'build/silicon'
NAMES={'refined': SIL/'refined','fabric': BUILD/'fabric'}


def extract(road):
    DIR.mkdir(parents=True,exist_ok=True)
    road=road.resolve()
    for part,folder in NAMES.items():
        env=dict(os.environ,PART=part,SC=str(SC),SR=str(SR),CON8=str(CON),PDK8=str(SIL/'pdk'),
                 T8=str(BUILD),SILICON=str(SIL),CAPS=str(DIR/(part+'.tsv')))
        if road.is_relative_to(LOCAL):
            env['LD_LIBRARY_PATH']=str(LOCAL/'opt/or-tools/lib')+':'+str(LOCAL/'usr/lib/x86_64-linux-gnu')
        with (DIR/(part+'.log')).open('w') as f:
            subprocess.run([road,'-threads','2','-no_init','-no_splash','-exit',CON/'pipe_bus.tcl'],
                           cwd=folder,env=env,stdout=f,stderr=subprocess.STDOUT,check=True)


def trees(part):
    # Trace backwards from the 10,240 sinks to a mask gate or the local
    # SRAM output, including every buffer branch just once per bit.
    new=part=='fabric'
    defs=NAMES[part]/'global.def'
    table=DIR/(part+'.tsv')
    cells,pins=read(defs)
    cap={}
    for line in table.read_text().splitlines():
        name,p,w=line.split()
        cap[name]=(float(p),float(w))
    prev={pins[k+'/X']:pins[k+'/A'] for k,v in cells.items()
          if v.startswith('sg13g2_buf_') and k+'/X' in pins}
    groups={}
    owners=set()
    for group,start in ([('shared',0)] if new else [('low',0),('high',4)]):
        per=[]
        for bit in range(1280):
            nets=set()
            roots=set()
            for i in range(start,start+(8 if new else 4)):
                name=f'cluster[{i}].lane'
                if new:
                    name+=f'/source[{bit}]'
                else:
                    port,idx,width=('acts',bit,512) if bit<1024 else ('act_scales',bit-1024,128)
                    name+=('.lo' if idx<width else '.hi')+f'/{port}[{idx%width}]'
                net=pins[name]
                while net in prev:
                    nets.add(net)
                    net=prev[net]
                roots.add(net)
                nets.add(net)
            require(len(roots)==1 and owners.isdisjoint(nets),'overlapping or split bit')
            owners.update(nets)
            if not new:
                suffix='left' if start==0 else 'right'
                require(pins[f'isolate.branches.gate[{bit}].{suffix}/X'] in roots,'wrong split')
            else:
                require(net==f'bus[{bit}]' or net==f'activations.raw_data[{bit}]' or
                        net==f'activations.raw_scale[{bit-1024}]','unexpected root '+net)
            per.append([round(sum(cap[w.replace(chr(92),'')][k]*1e15 for w in sorted(nets)),6) for k in (0,1)])
        groups[group]=per
    return dict(caps_fF=groups,segments=len(owners),def_sha256=digest(defs),table_sha256=digest(table))


def activity(a,t,w,n):
    tok=slice(8*w,8*w+n)
    words=[]
    for g in range(32):
        for i in range(0,128,16):
            codes=a[tok,g,i:i+16].tobytes().ljust(128,b'\0')
            scales=t[tok,g].tobytes()+b'\x00\x00\x80\x3f'*(8-n)
            words.append(codes+scales)
    raw=np.frombuffer(b''.join(words),dtype=np.uint8).reshape(256,160)
    edge=np.unpackbits(raw^np.roll(raw,1,axis=0),axis=1,bitorder='little')
    return (16*edge.sum(axis=0)-edge[0]).tolist()


def cost(rec,bench):
    caps={k:np.array(x) for part in NAMES for k,x in rec[part]['caps_fF'].items()}
    require(set(caps)=={'shared','low','high'} and all(a.shape==(1280,2) and np.all(a>=0)
             and np.all(a.sum(axis=1)>0) for a in caps.values()),'capacitance coverage')
    rows=[]
    for j in bench['array']['jobs']:
        w,n,m=j['wave'],j['tokens'],j['mask']
        flips=np.array(rec['flips'][f'{w}.{n}'])
        require(flips.shape==(1280,) and int(flips.sum())==j['source_toggles'] and
                np.all((flips>=0)&(flips<=4095)),'bit transitions')
        def energy(a):
            return round(float(flips@a.sum(axis=1))*.5*1.2**2*1e-6,6)
        old=caps['low']*bool(m&15)+caps['high']*bool(m&240)
        rows.append(dict(job=j['job'],mask=m,tokens=n,old_nJ=energy(old),new_nJ=energy(caps['shared'])))
    return rows


def sources():
    return {str(p.relative_to(ROOT)):digest(p) for p in (Path(__file__).resolve(),CON/'pipe_bus.tcl',
            OUT/'pipe_bench.json',OUT/'silicon_flow.json',OUT/'pipe_flow.json',ROOT/'tools/silicon_links.py')}


def verify_bus(rec):
    require(rec['sources']==sources() and not rec['signoff'] and rec['boundary_sinks']==10240,'bus sources')
    for part in NAMES:
        report='pipe_flow' if part=='fabric' else 'silicon_flow'
        h=json.loads((OUT/(report+'.json')).read_text())['outputs'][part+'/global.def']
        require(rec[part]['def_sha256']==h and rec[part]['segments']>=1280,'routing provenance')
    require(cost(rec,json.loads((OUT/'pipe_bench.json').read_text()))==rec['jobs'],'energy')
    return True


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--openroad',type=Path,default=LOCAL/'usr/bin/openroad')
    p.add_argument('--reuse',action='store_true')
    args=p.parse_args()
    if not args.reuse: extract(args.openroad)
    bench=json.loads((OUT/'pipe_bench.json').read_text())
    _,_,a,t,_=load()
    flips={f'{w}.{n}':activity(a,t,w,n) for w,n in {(j['wave'],j['tokens']) for j in bench['array']['jobs']}}
    rec=dict(sources=sources(),signoff=False,boundary_sinks=10240,flips=dict(sorted(flips.items())),
             **{k:trees(k) for k in NAMES})
    rec['jobs']=cost(rec,bench)
    verify_bus(rec)
    write(OUT/'pipe_bus.json',rec)
    print(rec['jobs'][0])
