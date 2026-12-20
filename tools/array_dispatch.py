"""Bind a timed 64-cluster decode trace to the validated DMA image and physical W slots."""
from pathlib import Path
import argparse
import json
import tempfile
import numpy as np
from .array_bench import dataset,digest,RESULTS
from .array_rtl import BUILD
from .array_schedule import divup
from .decode_schedule import simulate


def encode_reference(q,s):
    # Independent of the ICK6 plane permutation. Use the same lane order as RTL.
    stream=bytearray()
    for codes,scale in zip(q.reshape(-1,128),s.reshape(-1),strict=True):
        for beat in codes.reshape(-1,16):
            word=sum((int(v)&63)<<(6*i) for i,v in enumerate(beat))
            stream.extend(word.to_bytes(12,'little'))
        stream.extend(scale.tobytes())
    return bytes(stream)


def bind(index,trace):
    """Layer epochs are valid for one replay only. The host owns epoch allocation."""
    offset=0
    release=[[0,0] for _ in range(64)]
    activation=[None]*64
    ext_end=0
    end=0
    for i,(w,t) in enumerate(zip(index,trace,strict=True)):
        n=w['clusters']
        first=w['first_tile']
        phase=w['phase']
        epoch=w['layer']
        if (not 1<=n<=64 or first<0 or first+n>65536 or not 0<=phase<65535 or
                w['offset']!=offset or w['stride']!=divup(n*98,64)*64 or w['slot']!=i%2 or
                any(w[k]!=t[k] for k in ('layer','phase','first_tile','slot','clusters'))):
            raise ValueError(f'descriptor mismatch at round {i}')
        base=(phase+1)<<16
        key=(epoch,base)
        start,ready=t['weight']
        issue=t['issue']
        if (start<ext_end or not start<ready<=issue or not end<=issue<t['retire']<=t['end']):
            raise ValueError('resource collision')
        ext_end=ready
        if t['kv']:
            if not max(end,ext_end)<=t['kv'][0]<t['kv'][1]<=issue:
                raise ValueError('KV collision')
            ext_end=t['kv'][1]
        if t['activation']:
            if not end<=t['activation'][0]<t['activation'][1]<=issue:
                raise ValueError('activation overlap')
            activation=[key]*64
        for c in range(n):
            if activation[c]!=key or release[c][w['slot']]>start:
                raise ValueError('stale activation or overwrite of locked slot')
            release[c][w['slot']]=t['retire']
        end=t['end']
        offset+=512*w['stride']
        yield dict(**t,epoch=epoch,window=base,first_w_tag=base+first,tokens=4,
                   offset=w['offset'],stride=w['stride'],groups=512,sha256=w['sha256'],
                   tensor=w['tensor'],row=w['row'],k=w['k'])


def dispatch(directory,fixture):
    layout=json.loads((RESULTS/'array_layout.json').read_text())
    raw=(directory/'index.json').read_bytes()
    if digest(raw)!=layout['index_sha256']:
        raise ValueError('stale image directory')
    index=json.loads(raw)
    if any(index[k]!=v for k,v in layout.items() if k!='index_sha256'):
        raise ValueError('mismatched manifest')
    events=[]
    stats=simulate(trace=events.append)
    plan=list(bind(index['commands'],events))
    if len(plan)!=index['rounds'] or plan[-1]['end']!=stats['cycles']:
        raise ValueError('partial schedule')
    fixtures=json.loads((RESULTS/'array_fixtures.json').read_text())
    q,s,*_=dataset(fixture)
    anchors={c['id']:encode_reference(q[c['id']],s[c['id']]) for c in fixtures['cases']}
    data=directory/(index['stream_sha256']+'.bin')
    matched=[]
    with data.open('rb') as f:
        for t in plan:
            if t['offset']!=f.tell():
                raise ValueError('noncontiguous W range')
            content=f.read(512*t['stride'])
            if digest(content)!=t['sha256']:
                raise ValueError('corrupt W packet')
            for c in fixtures['cases']:
                if (t['tensor']==c['tensor'] and t['row']<=c['row']<t['row']+16*t['clusters']
                        and t['k']==c['k_offset']):
                    lane=(c['row']-t['row'])//16
                    wire=np.frombuffer(content,'u1').reshape(512,-1)
                    record=wire[:,98*lane:98*(lane+1)].tobytes()
                    if record!=anchors[c['id']] or digest(record)!=layout['fixture_dense_sha256'][str(c['id'])]:
                        raise ValueError('RTL fixture does not match emitted bytes')
                    matched.append(c['id'])
        if f.tell()!=layout['bytes'] or f.read(1) or sorted(matched)!=[0,1,2,3]:
            raise ValueError('incomplete DMA replay')
    trace=b''.join((json.dumps(t,separators=(',',':'))+'\n').encode() for t in plan)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        p=Path(tmp)/'decode.jsonl'
        p.write_bytes(trace)
        p.replace(directory/p.name)
    return dict(dispatch_sha256=digest(trace),index_sha256=layout['index_sha256'],
                fixture_sha256=digest(fixture.read_bytes()),matched_fixture_ids=sorted(matched),
                checked_rounds=len(plan),checked_commands=sum(t['clusters'] for t in plan),
                cycles=stats['cycles'],source_sha256=digest(Path(__file__).read_bytes()))


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--directory',type=Path,default=BUILD/'decode')
    ap.add_argument('--real',type=Path,default=BUILD/'real.npz')
    args=ap.parse_args()
    report=dispatch(args.directory,args.real)
    (RESULTS/'array_dispatch.json').write_text(json.dumps(report,indent=2)+'\n')
    print(report)
