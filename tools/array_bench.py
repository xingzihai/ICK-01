"""Drive the resident cluster from real or deterministic synthetic W6A8 blocks."""
import argparse
import json
import tempfile
from hashlib import sha256
from pathlib import Path
import numpy as np
from .array_rtl import BUILD, ROOT, TB, rtl_digest, simulate

RESULTS = ROOT/'results'
SHAPES = dict(q=((4,16,32,128),'i1'), s=((4,16,32),'<f2'),
              a=((4,32,32,128),'i1'), t=((4,32,32),'<f4'))


def digest(data):
    return sha256(data).hexdigest()


def reference(q,s,a,t):
    """Exact integer dot, two separate FP32 products, ordered FP32 addition."""
    for name,x in dict(q=q,s=s,a=a,t=t).items():
        shape,dtype=SHAPES[name]
        if x.shape!=shape or x.dtype!=dtype:
            raise ValueError('bad layout for '+name)
    if q.min() < -32 or q.max()>31:
        raise ValueError('bad signed W6 code')
    for x in (a,t):
        if x[::2].tobytes()!=x[1::2].tobytes():
            raise ValueError('incompatible activation reuse')
    if any(not np.all(np.isfinite(x) & (x>0)) for x in (s,t)):
        raise ValueError('non-positive or nonfinite scale')
    dots=np.einsum('pbgk,prgk->pbrg',a,q,dtype=np.int64)
    with np.errstate(over='raise',invalid='raise',under='ignore'):
        products=dots.astype('<f4')*s[:,None,:,:].astype('<f4')*t[:,:,None,:]
        y=products[...,0].copy()
        for j in range(1,32):
            y+=products[...,j]
    return y


def dataset(path):
    if path:
        manifest=json.loads((RESULTS/'array_fixtures.json').read_text())
        if digest(path.read_bytes())!=manifest['npz_sha256']:
            raise ValueError('real fixture hash mismatch')
        with np.load(path,allow_pickle=False) as archive:
            args=[archive[name] for name in SHAPES]
            y=reference(*args)
            if (digest(y.tobytes())!=manifest['output_fp32_sha256'] or
                    y.tobytes()!=archive['y'].tobytes()):
                raise ValueError('fixture does not match FP32 reference')
    else:
        rng=np.random.default_rng(0x1C05)
        q=rng.integers(-32,32,SHAPES['q'][0],dtype='i1')
        a=rng.integers(-128,128,SHAPES['a'][0],dtype='i1')
        s=rng.uniform(1e-5,.2,SHAPES['s'][0]).astype('<f2')
        t=rng.uniform(1e-5,.2,SHAPES['t'][0]).astype('<f4')
        q[0,0]=-32
        q[1,1]=31
        q[2,2]=0
        a[0,0]=-128
        a[0,1]=127
        a[2,2]=0
        a[1::2]=a[::2]
        t[1::2]=t[::2]
        args=[q,s,a,t]
        y=reference(*args)
    return (*args,y)


def packets(folder,q,s,a,t,y):
    """LSB-first lanes. Scale fields are sampled only at group heads."""
    with (folder/'weights.hex').open('w') as wf, (folder/'activations.hex').open('w') as af, \
            (folder/'expected.hex').open('w') as yf:
        for b in range(4):
            sw=s[b].reshape(-1).view('<u2')
            for j,w in enumerate(q[b].reshape(-1,16)):
                codes=sum((int(v)&63)<<(6*i) for i,v in enumerate(w))
                wf.write(f'{sw[j//8] if j%8==0 else 0:04x}{codes:024x}\n')
            for wave in range(4):
                batch=slice(wave*8,wave*8+8)
                for g in range(32):
                    for beat in range(8):
                        sa=t[b,batch,g].tobytes() if beat==0 else bytes(32)
                        codes=a[b,batch,g,16*beat:16*beat+16].tobytes()
                        af.write((codes+sa)[::-1].hex()+'\n')
                for row in range(16):
                    yf.write(y[b,batch,row].tobytes()[::-1].hex()+'\n')


def validate(log,observed,y,short,gate=False):
    jobs=[]
    fills=[]
    refused=[]
    afault=[]
    for line in log.splitlines():
        fields=line.split()
        if not fields:
            continue
        if fields[0]=='JOB':
            jid,b,n,offset,cycles,first,stalls,prefetch,reads=map(int,fields[1:])
            waves=(n+7)//8
            if (jid!=len(jobs) or b not in range(4) or not 1<=n<=32 or not 0<=offset<=4-waves
                    or cycles!=1+waves*4122+stalls or reads!=(-1 if gate else waves*4096) or
                    not 4107<=first<=4107+stalls or prefetch not in (0,4096)):
                raise ValueError('command accounting failed '+line)
            jobs.append(dict(block=b,tokens=n,wave_offset=offset,cycles=cycles,
                             first_output_offset=first,blocked_cycles=stalls,
                             prefetch_beats=prefetch,w_read_beats=None if gate else reads,
                             useful_macs=n*65536,active_lane_fraction=n/(waves*8)))
        elif fields[0]=='FILL':
            jid,cycles,w,a=map(int,fields[1:])
            if jid!=len(jobs) or cycles!=max(w,a):
                raise ValueError('bad fill interval')
            fills.append(dict(before=jid,cycles=cycles,w_beats=w,a_beats=a))
        elif fields[0]=='REJECT':
            refused.append(int(fields[1]))
        elif fields[0]=='AFAULT':
            afault.append(int(fields[1]))
    expect=[(0,9,0),(1,9,0)] if short else (
        [(b,32,0) for b in (0,1,2,3,3,2,0,1,2,3)]+[(3,8,k) for k in range(4)]
        +[(2,n,0) for n in (1,4,9,16,31,31)]+[(0,8,0)])
    if [(j['block'],j['tokens'],j['wave_offset']) for j in jobs]!=expect:
        raise ValueError('command sequence mismatch')
    stream=iter(observed.splitlines())
    main=np.zeros_like(y)
    for jid,(b,n,offset) in enumerate(expect):
        for i in range(((n+7)//8)*16):
            wave,row=divmod(i,16)
            base=(offset+wave)*8
            live=min(n-8*wave,8)
            target=y[b,base:base+live,row].tobytes()+bytes(4*(8-live))
            entry=next(stream,'').split()
            if len(entry)!=4 or entry[:2]!=[str(jid),str(i)] or int(entry[2],16)!=(1<<live)-1:
                raise ValueError(f'output order/mask error {jid} {i}')
            word=bytes.fromhex(entry[3])[::-1]
            if word!=target:
                raise ValueError(f'output data error {jid} {i}')
            if jid<4 and not short:
                main[b,base:base+8,row]=np.frombuffer(word,dtype='<f4')
    if next(stream,None) is not None:
        raise ValueError('extra output')
    info=dict(jobs=jobs,load_events=fills,activation_faults=afault,command_faults=refused,
              outputs_checked=sum(n*16 for _,n,_ in expect),output_mismatches=0,
              total_stall_cycles=sum(j['blocked_cycles'] for j in jobs))
    if short:
        return info
    if ('ABORT 26 16' not in log.splitlines() or afault!=list(range(1,7)) or refused!=[1,1,1,2,2,3,1] or
            [j['prefetch_beats'] for j in jobs[:6]]!=[4096]*3+[0]*3 or
            main.tobytes()!=y.tobytes()):
        raise ValueError('coverage mismatch')
    def count(start,end):
        f=[x for x in fills if start<=x['before']<end]
        js=jobs[start:end]
        return dict(cycles=sum(x['cycles'] for x in f+js),
                    w_beats=sum(x['w_beats'] for x in f)+sum(j['prefetch_beats'] for j in js),
                    a_beats=sum(x['a_beats'] for x in f))
    cold=count(0,4)
    serial=count(6,10)
    warm=count(4,6)
    if (cold!=dict(cycles=71076,w_beats=16384,a_beats=2048) or
            serial!=dict(cycles=82340,w_beats=16384,a_beats=2048) or
            warm['w_beats'] or warm['a_beats']):
        raise ValueError('overlap trace differs from cycle model')
    info.update(aborted_after_rows=16,late_engine_fault="0x26",main=dict(overlapped=cold,serialized=serial,warm_replay=warm,
                          weight_payload_B=cold['w_beats']//8*98,
                          activation_payload_B=cold['a_beats']//8*1056,
                          weight_local_read_B=sum(j['w_read_beats'] for j in jobs[:4])//8*98,
                          output_fp32_sha256=digest(main.tobytes()),outputs=main.size,
                          useful_macs=sum(j['useful_macs'] for j in jobs[:4]),
                          speedup=serial['cycles']/cold['cycles'],
                          saved_fraction=1-cold['cycles']/serial['cycles']))
    return info


def bench(path,sim,macro,short,lib=None):
    if sim=='gate' and not (macro and short and lib):
        raise ValueError('gate verification requires --macro --short and a cell library')
    BUILD.mkdir(parents=True,exist_ok=True)
    data=dataset(path)
    src=rtl_digest()
    tb=digest(TB.read_bytes())
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        folder=Path(tmp)
        packets(folder,*data)
        log=simulate(folder,sim,macro,short,lib)
        print(log,flush=True)
        observed=(folder/'observed.txt').read_text()
        report=validate(log,observed,data[-1],short,sim=="gate")
    if src!=rtl_digest() or tb!=digest(TB.read_bytes()):
        raise RuntimeError('RTL or bench changed during simulation')
    if sim=='gate':
        report['netlist_sha256']=digest((BUILD/'buffered/netlist.v').read_bytes())
    return dict(rtl_sha256=src,tb_sha256=tb,sim=sim,macro=macro,short=short,
                real_fixture_sha256=digest(path.read_bytes()) if path else None,
                expected_sha256=digest(data[-1].tobytes()),
                observed_sha256=digest(observed.encode()),**report)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--sim',choices=['verilator','iverilog','gate'],default='verilator')
    ap.add_argument('--real',type=Path)
    ap.add_argument('--lib',type=Path,default=ROOT/'build/pe/deps/verified.lib')
    ap.add_argument('--macro',action='store_true')
    ap.add_argument('--short',action='store_true')
    args=ap.parse_args()
    result=bench(args.real,args.sim,args.macro,args.short,args.lib)
    name='_'.join(['array','real' if args.real else 'synthetic',args.sim,
                   'macro' if args.macro else 'inferred','short' if args.short else 'full'])
    (RESULTS/(name+'.json')).write_text(json.dumps(result,indent=2)+'\n')
    print(name,result.get('main',result['outputs_checked']))
