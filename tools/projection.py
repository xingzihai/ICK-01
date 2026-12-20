"""Exercise the full W6*A8->FP32 RTL, including sequential group accumulation."""
import argparse
from hashlib import sha256
import json
import tempfile
from pathlib import Path
import numpy as np
from .pe_bench import synthetic
from .projection_rtl import ROOT,BUILD,simulate,sources_digest

SHAPES={'q':(16,32,128),'s':(16,32),'a':(4,32,128),'t':(4,32)}
DTYPES={'q':'i1','s':'<f2','a':'i1','t':'<f4'}


def stress_data():
    base=synthetic()
    q=np.zeros((8,*SHAPES['q']),dtype='i1')
    a=np.ones((8,*SHAPES['a']),dtype='i1')
    s=np.ones((8,*SHAPES['s']),dtype='<f2')
    t=np.ones((8,*SHAPES['t']),dtype='<f4')
    q[:4]=base['q'].repeat(2,axis=0)
    s[:4]=base['s'].repeat(2,axis=0)
    a[:4]=base['a']
    t[:4]=base['t']
    # Full-scale positive, negative, alternating cancellation, and all-zero rows.
    q[4,:4]=-32
    q[4,4:8]=31
    q[4,8:12,::2]=-31
    q[4,8:12,1::2]=31
    a[4]=np.array([-128,127,0,-1],dtype='i1')[:,None,None]
    # Exact subnormal results, cancellation, and both signed zeros.
    q[5,:8,:,0]=1
    q[5,8:,:,0]=-1
    a[5]=np.array([1,-1,127,-128],dtype='i1')[:,None,None]
    t[5].view('<u4')[:]=np.array([1,2,0x007fffff,0x00800000],dtype='<u4')[:,None]
    s[5,4:8].view('<u2')[:]=1
    s[5,12:].view('<u2')[:]=1
    # Midpoints at the adder, and a case where reordering changes the answer.
    q[6,:,0,0]=1
    q[6,:,1,0]=1
    q[6,:,2,0]=-1
    q[6,8:,3,0]=1
    t[6,:,1]=np.array([2.**-24,3.*2.**-24,2.**-25,2.**-23])
    t[6,:,3]=t[6,:,1]
    # Wide exponent range, including the smallest and largest legal W scales.
    q[7]=base['q'][1]
    a[7]=base['a'][3]
    s[7].view('<u2')[:]=np.resize(np.array([1,1023,1024,0x7bff],dtype='<u2'),(16,32))
    t[7]=np.exp2(np.linspace(-135,82,128)).reshape(4,32)
    return dict(q=q,s=s,a=a,t=t)


def validate(data):
    n=len(data['q'])
    if not n:
        raise ValueError('empty dataset')
    for k,tail in SHAPES.items():
        x=data[k]
        if x.shape!=(n,*tail) or x.dtype!=DTYPES[k]:
            raise ValueError('wrong shape/type for '+k)
        if k in ('s','t') and (not np.all(np.isfinite(x)) or np.any(x<=0)):
            raise ValueError('invalid scale')
    if data['q'].min() < -32 or data['q'].max()>31:
        raise ValueError('invalid W6 code')


def reference(data):
    # INT64 reference and two independently rounded products, no FMA.
    validate(data)
    dots=np.einsum('pbgk,prgk->pbrg',data['a'],data['q'],dtype=np.int64)
    with np.errstate(under='ignore',over='raise',invalid='raise'):
        w=np.multiply(dots.astype('<f4'),data['s'][:,None,:,:].astype('<f4'),dtype='<f4')
        products=np.multiply(w,data['t'][:,:,None,:],dtype='<f4')
        total=products[...,0].copy()
        for g in range(1,32):
            np.add(total,products[...,g],out=total)
    return np.ascontiguousarray(total)


def read_real(path):
    manifest=json.loads((ROOT/'results/projection_fixtures.json').read_text())
    if sha256(path.read_bytes()).hexdigest()!=manifest['npz_sha256']:
        raise ValueError('real fixture fingerprint differs from manifest')
    with np.load(path,allow_pickle=False) as z:
        data={k:z[k] for k in SHAPES}
    y=reference(data)
    if len(y)!=manifest['count'] or sha256(y.tobytes()).hexdigest()!=manifest['output_fp32_sha256']:
        raise ValueError('real outputs do not match the ICK6 package reference')
    return data


def packets(data):
    # Each pair of W6 lanes is packed in 12 bits. Packet bit 0 is W[0]. 
    for q,a,s,t in zip(data['q'],data['a'],data['s'],data['t']):
        codes=(q.astype('u1')&63).reshape(-1,4,4)
        packed=np.empty((4096,4,3),dtype='u1')
        packed[:,:,0]=codes[:,:,0]|(codes[:,:,1]<<6)
        packed[:,:,1]=(codes[:,:,1]>>2)|(codes[:,:,2]<<4)
        packed[:,:,2]=(codes[:,:,2]>>4)|(codes[:,:,3]<<2)
        a_words=[v.tobytes()[::-1].hex() for v in a.reshape(4,256,16).transpose(1,0,2)]
        t_words=[v.tobytes()[::-1].hex() for v in t.T]
        for i,w in enumerate(packed):
            meta=t_words[(i//8)%32]+f'{s[i//256,(i//8)%32].view("<u2"):04x}' if i%8==0 else '0'*36
            yield meta+a_words[i%256]+w.tobytes()[::-1].hex()


def check_results(folder,log,expected):
    tiles=[]
    for line in log.splitlines():
        if line.startswith('TILE '):
            p,cycles,first,bubbles,stalls=map(int,line.split()[1:])
            if p!=len(tiles) or cycles!=4121+bubbles+stalls:
                raise ValueError(f'bad schedule {line}')
            if p%2==0 and (cycles,first,bubbles,stalls)!=(4121,4105,0,0):
                raise ValueError('unexpected unstalled latency')
            tiles.append(dict(tile=p,cycles=cycles,first_transfer_edge=first,
                              input_bubbles=bubbles,output_stalls=stalls))
    rows=(folder/'observed.txt').read_text().splitlines()
    if len(tiles)!=len(expected) or len(rows)!=16*len(expected):
        raise ValueError('missing output data')
    bits=np.zeros(expected.shape,dtype='<u4')
    for i,row in enumerate(rows):
        index,word=row.split()
        if int(index)!=i or len(word)!=32:
            raise ValueError('row order/width')
        bits[i//16,:,i%16]=np.frombuffer(bytes.fromhex(word)[::-1],'<u4')
    if not np.array_equal(bits,expected.view('<u4')):
        raise ValueError('binary32 bit mismatch')
    return tiles,sha256(bits.tobytes()).hexdigest()


def bench(data,sim,real):
    digest=sources_digest()
    expected=reference(data)
    with tempfile.TemporaryDirectory(prefix='ick-projection-') as tmp:
        folder=Path(tmp)
        with (folder/'packets.hex').open('w') as f:
            for packet in packets(data):
                f.write(packet+'\n')
        with (folder/'expected.hex').open('w') as f:
            for y in expected:
                for row in y.T:
                    f.write(row.tobytes()[::-1].hex()+'\n')
        log=simulate(folder,ROOT/'tests/projection_tb.sv',len(expected),sim)
        timing,out_hash=check_results(folder,log,expected)
    if digest!=sources_digest():
        raise RuntimeError('RTL changed during simulation')
    out=dict(sim=sim,dataset='Qwen3-8B' if real else 'synthetic',rtl_sha256=digest,
             matched_fp32=int(expected.size),output_fp32_sha256=out_hash,
             mac_per_tile=262144,cycles_no_stalls=4121,timing=timing)
    if sim=='gate':
        out['netlist_sha256']=sha256((BUILD/'mapped/netlist.v').read_bytes()).hexdigest()
    return out


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--real',type=Path)
    p.add_argument('--sim',choices=('iverilog','verilator','gate'),default='iverilog')
    args=p.parse_args()
    data=read_real(args.real) if args.real else stress_data()
    if args.sim=='gate':
        # Two tiles per set for zero-delay netlist checks, one with backpressure.
        indices=[0,2] if args.real else [4,5]
        data={k:x[indices] for k,x in data.items()}
    report=bench(data,args.sim,bool(args.real))
    key='real' if args.real else 'synthetic'
    target=ROOT/f'results/projection_{key}_{args.sim}.json'
    target.write_text(json.dumps(report,indent=2)+'\n')
    print(target,report['matched_fp32'],'matched FP32, SHA256',report['output_fp32_sha256'])
