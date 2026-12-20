"""Execute the packed Qwen weights on CPU, one package at a time."""
import argparse
from pathlib import Path
import json
import math
import numpy as np
import torch

from ick.image import load_image
from ick.quant import unpack_weights, scales
from ick.w6 import unpack6
from .quality import ROOT, corpus, forward, digest


class Archive:
    def __init__(self,folder):
        self.path = folder
        meta = json.loads((folder/'manifest.json').read_text())
        self.model = meta['model']
        self.bits = meta['bits']
        if self.model not in ('qwen3-06','qwen3-8b') or self.bits not in (4,6):
            raise ValueError("unsupported model or precision")
        lock = json.loads((ROOT/'configs'/(self.model+'.json')).read_text())
        for name in ['config.json','tokenizer.json']:
            if digest(folder/name)!=lock[name][1]:
                raise ValueError('incorrect model config or tokenizer')
        self.config = json.loads((folder/'config.json').read_text())
        if digest(folder/'norms.npz') != meta['norms_sha256']:
            raise ValueError("invalid norms")
        with np.load(folder/'norms.npz',allow_pickle=False) as f:
            self.norms = {key:torch.from_numpy(f[key]).float() for key in f.files}
        self.mapping = {}
        self.current = None
        self.seen = set()
        for b in meta['blocks']:
            if Path(b['package']).name != b['package']:
                raise ValueError('invalid package name')
            for key in b['matrices']:
                if key in self.mapping:
                    raise ValueError('duplicate matrix')
                self.mapping[key] = b

    def get(self,key,rows=None):
        if key in self.norms:
            return self.norms[key]
        item = self.mapping[key]
        if item['package']!=self.current:
            file = self.path/item['package']
            if digest(file)!=item['sha256']:
                raise ValueError('package digest mismatch')
            img = load_image(file.read_bytes())
            if img.bits!=self.bits or img.image_id!=item['id'] or sorted(img.matrices)!=item['matrices']:
                raise ValueError('package manifest mismatch')
            self.current = item['package']
            self.seen.add(self.current)
            self.image = img
        record = self.image.matrices[key]
        if rows is not None:
            record = record[rows]
        q,s = unpack6(record) if self.bits==6 else (unpack_weights(record),scales(record))
        return torch.from_numpy((q.astype('f4')*s[...,None]).reshape(len(q),-1))

    def embedding(self,tokens):
        key = 'model.embed_tokens.weight'
        return self.get(key,tokens.reshape(-1).numpy()).view(*tokens.shape,-1)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--probe',type=Path,default=ROOT/'examples/probe.txt')
    parser.add_argument('--compare',type=Path,help='JSON from tools.quality for the same corpus')
    args = parser.parse_args()
    torch.set_num_threads(6)
    torch.set_num_interop_threads(1)
    src = Archive(args.folder)
    tokens,labels = corpus(src.path,args.probe)
    valid = labels!=-100
    mode = 'a8g128kv8' if src.bits==6 else 'a8kv8'
    key = 'archive_'+mode
    logits = forward(src,tokens,valid,[key])[key]
    ppl = math.exp(torch.nn.functional.cross_entropy(logits,labels[valid]).item())
    report = {'model':src.model, 'format':f'w{src.bits}'+mode, 'packages_read':len(src.seen),
              'predictions':int(valid.sum()), 'probe_sha256':digest(args.probe), 'ppl':ppl}
    if args.compare:
        comp=json.loads(args.compare.read_text())
        if comp['model']!=src.model or comp['probe_sha256']!=report['probe_sha256']:
            raise ValueError('wrong model or probe')
        ref=comp['variants'][report['format']]['ppl']
        report['relative_difference_to_fake_quant']=ppl/ref-1
        if not math.isclose(ppl,ref,rel_tol=1.e-4):
            raise RuntimeError(report)
    print(json.dumps(report,indent=2,allow_nan=False))
