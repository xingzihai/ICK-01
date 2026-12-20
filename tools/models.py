"""Explicit ModelScope download, local slice extraction and offline ICK compilation."""
import argparse
import json
import subprocess
import shutil
from pathlib import Path
import numpy as np
import torch
from safetensors import safe_open
from ick.image import compile_image, load_image
from .quality import ROOT, Source, digest

REPOS = {'qwen3-06':'Qwen3-0.6B','qwen3-8b':'Qwen3-8B'}


def fetch(folder, model):
    lock = json.loads((ROOT/'configs'/(model+'.json')).read_text())
    folder.mkdir(parents=True,exist_ok=True)
    for name,(size,checksum) in lock.items():
        dest = folder/name
        def valid(p):
            return p.stat().st_size==size and digest(p)==checksum
        if dest.exists():
            if not valid(dest):
                raise ValueError(f"{dest}: existing file differs from lock, refusing overwrite")
            continue
        temp=dest.with_suffix(dest.suffix+'.part')
        url=f'https://modelscope.cn/models/Qwen/{REPOS[model]}/resolve/master/{name}'
        print('Downloading',name,flush=True)
        subprocess.run(['curl','-fsSL','--proto','=https','--connect-timeout','20','--retry','2',
                        '--max-filesize',str(size),'-o',temp,url],check=True)
        if not valid(temp):
            raise ValueError(f'{name}: digest mismatch, see configs/{model}.json')
        temp.replace(dest)


def samples(src, suffix, out):
    out.mkdir(parents=True,exist_ok=True)
    for key,name,n in [('embed','model.embed_tokens.weight',4),('norm','model.layers.0.input_layernorm.weight',None),
                       ('q','model.layers.0.self_attn.q_proj.weight',2 if suffix else 8)]:
        w = src.get(name, slice(0,n) if n else None).to(torch.bfloat16)
        w.view(torch.int16).numpy().astype('<i2').tofile(out/(key+suffix+'.bin'))


def compile_blocks(src,model,bits,out):
    """One package per decoder block, separate embeddings/head. Norms in FP16."""
    out.mkdir(parents=True, exist_ok=False)
    for name in ('config.json','tokenizer.json'):
        shutil.copyfile(src.path/name,out/name)
    c = src.config
    matrices = {}
    vectors = {}
    # Read one projection per iteration. Skip the duplicate tied LM head.
    for file in sorted(set(src.files.values()) or ['model.safetensors']):
        with safe_open(src.path/file, framework='pt') as f:
            for key in f.keys():
                if key=='lm_head.weight' and c['tie_word_embeddings']:
                    continue
                shape = f.get_slice(key).get_shape()
                if len(shape)==1:
                    vectors[key] = f.get_tensor(key).half().numpy()
                elif len(shape)==2:
                    block = '.'.join(key.split('.')[:3]) if key.startswith('model.layers.') else key.split('.weight')[0]
                    matrices.setdefault(block,[]).append(key)
                else:
                    raise ValueError(key)
    manifest = dict(model=model,bits=bits,tied=c['tie_word_embeddings'],blocks=[],
                    norm_count=len(vectors),norm_bytes=sum(v.nbytes for v in vectors.values()))
    np.savez(out/'norms.npz',**vectors)
    manifest['norms_sha256'] = digest(out/'norms.npz')
    total = 0
    for i,(block,keys) in enumerate(sorted(matrices.items())):
        # Read-only BF16 memory map. Conversion to float32 occurs only in 256-row slices.
        def iterator():
            for key in sorted(keys):
                file = src.files.get(key,'model.safetensors')
                with safe_open(src.path/file,framework="pt") as f:
                    yield key, FloatRows(f.get_tensor(key))
        blob = compile_image(i+1,iterator(),bits=bits)
        image = load_image(blob)
        payload = sum(w.nbytes for w in image.matrices.values())
        total += payload
        dest = out/(block+'.ick')
        dest.write_bytes(blob)
        manifest['blocks'].append(dict(package=dest.name,id=i+1,bytes=len(blob),payload=payload,
                                       matrices=sorted(keys),sha256=digest(dest)))
        del image,blob
    manifest['payload_bytes'] = total+manifest['norm_bytes']
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(dict(model=model,bits=bits,packages=len(matrices),
                 matrix_count=sum(map(len,matrices.values())),norm_count=len(vectors),
                 payload_bytes=manifest['payload_bytes']),indent=2))


class FloatRows:
    def __init__(self, tensor):
        self.t = tensor
        self.shape = tensor.shape
        self.ndim = tensor.ndim

    def __getitem__(self,index):
        return self.t[index].float().numpy()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('fetch','samples','pack'))
    parser.add_argument('model',choices=REPOS)
    parser.add_argument('--folder',type=Path)
    parser.add_argument('--bits',type=int,choices=[4,6],default=6)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    folder=args.folder or ROOT/'build/models'/args.model
    torch.set_num_threads(2)
    if args.action=='fetch':
        fetch(folder,args.model)
    else:
        src=Source(folder,args.model)
        if args.action=='samples':
            samples(src,'8' if args.model=='qwen3-8b' else '',args.out or ROOT/'build/samples')
        else:
            compile_blocks(src,args.model,args.bits,args.out or ROOT/'build'/f'{args.model}-w{args.bits}')
