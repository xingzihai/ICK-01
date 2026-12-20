"""Offline 16-row W6 reordering for the activation replay experiments."""
from argparse import ArgumentParser
from pathlib import Path
import hashlib
import json
import numpy as np
from ick.image import load_image
from ick.w6 import unpack6
from .pe_bench import ROOT

SAMPLES = ((0, 'q_proj', 0), (17, 'k_proj', 720))


def group_major(records):
    """Permute 98-byte ICK6 records without requantization or padding."""
    if records.shape!=(16,32,98) or records.dtype!=np.uint8:
        raise ValueError('expected 16 x 32 records of 98 bytes')
    return records.transpose(1,0,2).copy(order='C')


def export(pack,real,out):
    out.mkdir(parents=True,exist_ok=True)
    with np.load(real,allow_pickle=False) as fixture:
        weights,scales=fixture['q'],fixture['s']
    manifest=[]
    for idx,(layer,proj,start) in enumerate(SAMPLES):
        key=f'model.layers.{layer}.self_attn.{proj}.weight'
        image=load_image((pack/f'model.layers.{layer}.ick').read_bytes())
        if image.bits!=6:
            raise ValueError('expected W6 package')
        records=group_major(image.matrices[key][start:start+16])
        # Read back in stream order and compare to the original BF16-derived fixture.
        q,s=unpack6(records)
        np.testing.assert_array_equal(q,weights[idx].transpose(1,0,2))
        np.testing.assert_array_equal(s,scales[idx].T)
        blob=records.tobytes()
        name=f'layer{layer}_{proj}_row{start}.bin'
        (out/name).write_bytes(blob)
        manifest.append(dict(key=key,first_row=start,group_major=name,
                             bytes=len(blob),sha256=hashlib.sha256(blob).hexdigest()))
    return manifest


if __name__=='__main__':
    ap=ArgumentParser(description=__doc__)
    ap.add_argument('--pack',type=Path,default=ROOT/'build/qwen3-8b-w6')
    ap.add_argument('--real',type=Path,default=ROOT/'build/pe/real.npz')
    ap.add_argument('--out',type=Path,default=ROOT/'build/pe/group_major')
    args=ap.parse_args()
    print(json.dumps(export(args.pack,args.real,args.out),indent=2))
