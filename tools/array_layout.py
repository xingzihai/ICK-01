"""Compile verified ICK6 packages into 64-cluster W DMA stripes, without requantization."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import numpy as np
from ick.image import load_image
from .array_schedule import W_BYTES, MODEL, phases, divup
from .array_rtl import ROOT, BUILD
from .decode_schedule import rounds


def stripe(tiles):
    """Convert planar W6 into sixteen little-endian 6-bit codes per 96-bit beat."""
    n=len(tiles)
    if not 1<=n<=64 or tiles.dtype!=np.uint8 or tiles.shape!=(n,16,32,98):
        raise ValueError('bad W tiles')
    src=tiles.reshape(n,512,98)
    wire=np.zeros((512,divup(n*98,64)*64),dtype='u1')
    dst=wire[:,:n*98].reshape(512,n,98).transpose(1,0,2)
    lo,hi,h=src[...,:64:2],src[...,1:64:2],src[...,64:96]
    dst[...,0:96:3]=(lo&15)|((h&3)<<4)|((lo&48)<<2)
    dst[...,1:96:3]=(lo>>6)|(h&12)|(hi<<4)
    dst[...,2:96:3]=((h>>4)&3)|((hi>>4)<<2)|(h&192)
    dst[...,96:]=src[...,96:]
    return wire


def unstripe(wire,n):
    if (not 1<=n<=64 or wire.dtype!=np.uint8 or
            wire.shape!=(512,divup(n*98,64)*64) or wire[:,n*98:].any()):
        raise ValueError('malformed stripe or nonzero padding')
    parts=wire[:,:n*98].reshape(512,n,98).transpose(1,0,2)
    out=np.empty((n,512,98),dtype='u1')
    x,y,z=parts[...,0:96:3],parts[...,1:96:3],parts[...,2:96:3]
    out[...,:64:2]=(x&15)|((x>>6)<<4)|(y<<6)
    out[...,1:64:2]=(y>>4)|((z&60)<<2)
    out[...,64:96]=((x>>4)&3)|(y&12)|((z&3)<<4)|(z&192)
    out[...,96:]=parts[...,96:]
    return out.reshape(n,16,32,98)


def package(folder,meta,layer):
    name=f'model.layers.{layer}.ick' if layer<MODEL.layers else 'lm_head.ick'
    item,=[e for e in meta['blocks'] if e['package']==name]
    raw=(folder/name).read_bytes()
    if len(raw)!=item['bytes'] or sha256(raw).hexdigest()!=item['sha256']:
        raise ValueError('wrong file '+name)
    image=load_image(raw)
    if image.bits!=6 or image.image_id!=item['id'] or sorted(image.matrices)!=item['matrices']:
        raise ValueError('wrong directory '+name)
    return image


def tile_view(image,layer,phase,start,n):
    name,row,valid=phase.output(start)
    if valid!=16 or (name,row+16*(n-1),16)!=phase.output(start+n-1):
        raise ValueError('unexpected matrix boundary')
    if name=='lm_head':
        tensor='lm_head.weight'
    else:
        section='self_attn' if name in ('q','k','v','o') else 'mlp'
        tensor=f'model.layers.{layer}.{section}.{name}_proj.weight'
    matrix=image.matrices[tensor]
    if matrix.shape!=(dict(phase.tensors)[name],phase.k//128,98):
        raise ValueError('matrix shape mismatch')
    g=phase.part*32
    return tensor,row,matrix[row:row+16*n,g:g+32].reshape(n,16,32,98)


def compile_stream(folder,out):
    fixtures=json.loads((ROOT/'results/array_fixtures.json').read_text())
    raw=(folder/'manifest.json').read_bytes()
    if sha256(raw).hexdigest()!=fixtures['manifest_sha256']:
        raise ValueError('manifest differs from verified Qwen3-8B fixture source')
    meta=json.loads(raw)
    if meta['model']!='qwen3-8b' or meta['bits']!=6:
        raise ValueError('unexpected image format')
    out.mkdir(parents=True,exist_ok=True)
    body,head=phases(4,True)
    last=-1
    payload=0
    stream_hash=sha256()
    index=[]
    anchors={}
    image=None
    # Private staging until all frames, readbacks and full stream digest agree.
    with tempfile.TemporaryDirectory(dir=out) as temp:
        tmp=Path(temp)/'weights.bin'
        with tmp.open('w+b') as f:
            for ordinal,(layer,i,start,n) in enumerate(rounds()):
                if layer!=last:
                    image=package(folder,meta,layer)
                    last=layer
                phase=body[i] if layer<MODEL.layers else head
                tensor,row,tiles=tile_view(image,layer,phase,start,n)
                wire=stripe(tiles)
                offset=f.tell()
                f.write(wire)
                stream_hash.update(wire)
                f.seek(offset)
                check=np.fromfile(f,dtype='u1',count=wire.size).reshape(wire.shape)
                if not np.array_equal(unstripe(check,n),tiles):
                    raise ValueError(f'bad 64-port readback in round {ordinal}')
                for c in fixtures['cases']:
                    if c['tensor']==tensor and row<=c['row']<row+n*16:
                        lane=(c['row']-row)//16
                        record=check[:,98*lane:98*(lane+1)]
                        if sha256(tiles[lane].tobytes()).hexdigest()!=c['weight_record_sha256']:
                            raise ValueError('fixture package digest mismatch')
                        anchors[str(c['id'])]=sha256(record.tobytes()).hexdigest()
                index.append(dict(offset=offset,stride=wire.shape[1],clusters=n,
                                  layer=layer,phase=i,first_tile=start,slot=ordinal%2,
                                  tensor=tensor,row=row,k=phase.part*4096,
                                  sha256=sha256(wire).hexdigest()))
                payload+=n*W_BYTES
                del tiles
            size=f.tell()
            f.seek(0)
            verify=sha256()
            while buf:=f.read(1<<23):
                verify.update(buf)
            if verify.digest()!=stream_hash.digest() or len(anchors)!=4:
                raise ValueError('stream verification failed')
        summary=dict(model=meta['model'],manifest_sha256=fixtures['manifest_sha256'],
                     stream_sha256=stream_hash.hexdigest(),bytes=size,payload_B=payload,
                     line_padding_B=size-payload,rounds=len(index),tiles=payload//W_BYTES,
                     readback_checked_B=payload,fixture_dense_sha256=anchors,
                     compiler_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
        manifest=Path(temp)/'index.json'
        manifest.write_text(json.dumps(dict(**summary,commands=index),indent=2)+'\n')
        summary['index_sha256']=sha256(manifest.read_bytes()).hexdigest()
        # The index is the publication point. Older content-addressed streams
        # remain valid if another process still holds their index.
        tmp.replace(out/(stream_hash.hexdigest()+'.bin'))
        manifest.replace(out/'index.json')
    return summary


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--packed',type=Path,default=ROOT/'build/qwen3-8b-w6')
    ap.add_argument('--out',type=Path,default=BUILD/'decode')
    args=ap.parse_args()
    summary=compile_stream(args.packed,args.out)
    (ROOT/'results/array_layout.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(summary)
