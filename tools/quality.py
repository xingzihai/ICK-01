"""Offline Qwen3 layer streaming. Fake quantization only, not a hardware speed test."""
import argparse
import hashlib
import json
from pathlib import Path
import math
import sys

import torch
from torch.nn import functional as F
from safetensors import safe_open
from tokenizers import Tokenizer

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = ('reference', 'w4', 'w4a8kv8', 'w4a8kv8_vocab8', 'w8a8kv8',
            'w4a8g128kv8', 'w6', 'w6kv8', 'w6a8g128kv8', 'w6a8g32kv8', 'w8', 'w8a8g128kv8')


def digest(file):
    h = hashlib.sha256()
    with file.open('rb') as stream:
        for block in iter(lambda: stream.read(4<<20), b''):
            h.update(block)
    return h.hexdigest()


def verify(path, model):
    manifest = json.loads((ROOT/'configs'/(model+'.json')).read_text())
    for name, (length, checksum) in manifest.items():
        f = path/name
        if f.stat().st_size != length or digest(f) != checksum:
            raise ValueError(f'{name}: incorrect size or digest')


class Source:
    def __init__(self, path, model):
        verify(path,model)
        self.config = json.loads((path/'config.json').read_text())
        self.path = path
        index = path/'model.safetensors.index.json'
        self.files = json.loads(index.read_text())['weight_map'] if index.exists() else {}

    def get(self, name, rows=None):
        file = self.path / self.files.get(name,'model.safetensors')
        with safe_open(file,framework="pt",device="cpu") as f:
            if rows is not None:
                return f.get_slice(name)[rows].float()
            return f.get_tensor(name).float()


def fake(x, limit, half_scale):
    peak = x.abs().amax(-1, keepdim=True)
    scale = torch.where(peak==0, 1., (peak/limit).clamp_min(2.**-24 if half_scale else 1.e-38))
    if half_scale:
        scale = scale.half().float()
    return (x/scale).round_().clamp_(-limit,limit).mul_(scale)


def weight(w, bits):
    if not bits:
        return w
    y = torch.empty_like(w)
    for start in range(0,len(w),1024):
        block = w[start:start+1024]
        y[start:start+1024] = fake(block.reshape(-1,128), (1 << (bits-1))-1, True).reshape_as(block)
    return y


def precision(mode, vocab=False):
    if mode=='reference' or mode.startswith('archive'):
        return 0
    if mode.startswith('w8') or (vocab and mode == 'w4a8kv8_vocab8'):
        return 8
    if mode.startswith('w6'):
        return 6
    return 4


def active(x, mode):
    if 'a8' not in mode:
        return x
    group = 128 if 'g128' in mode else 32 if 'g32' in mode else x.shape[-1]
    return fake(x.reshape(-1,group),127,False).reshape_as(x)


def linear(x, w, vocab=False):
    result = {}
    for bits in (0,4,6,8):
        targets = [m for m in x if precision(m,vocab)==bits]
        if targets:
            quant = weight(w,bits)
            for m in targets:
                result[m] = F.linear(active(x[m],m), quant)
            del quant
    return result


def rms(x, gamma, eps):
    return (x * torch.rsqrt(x.square().mean(-1,keepdim=True)+eps))*gamma


def rope(x, cos, sin):
    a,b = x.chunk(2,dim=-1)
    return x*cos+torch.cat((-b,a),dim=-1)*sin


def attention(q,k,v,cos,sin,c,qnorm,knorm,mode):
    head = c['head_dim']
    def heads(x):
        return x.view(*x.shape[:2],-1,head).transpose(1,2)
    q = rope(rms(heads(q),qnorm,c['rms_norm_eps']),cos,sin)
    k = rope(rms(heads(k),knorm,c['rms_norm_eps']),cos,sin)
    v = heads(v)
    if 'kv8' in mode:
        k,v = fake(k,127,True),fake(v,127,True)
    rep = c['num_attention_heads']//c['num_key_value_heads']
    y = F.scaled_dot_product_attention(q,k.repeat_interleave(rep,1),v.repeat_interleave(rep,1),
                                       is_causal=True)
    return y.transpose(1,2).flatten(2)


def block(src,x,cos,sin,index):
    c = src.config
    prefix = f'model.layers.{index}.'
    def get(part):
        return src.get(prefix+part+'.weight')
    def lin(inputs,part):
        return linear(inputs,get(part))
    def norm(part,inputs):
        gamma = get(part)
        return {m:rms(h,gamma,c['rms_norm_eps']) for m,h in inputs.items()}
    h = norm('input_layernorm',x)
    q,k,v = [lin(h,'self_attn.'+p+'_proj') for p in 'qkv']
    qn,kn = get('self_attn.q_norm'),get('self_attn.k_norm')
    att = {m:attention(q[m],k[m],v[m],cos,sin,c,qn,kn,m) for m in x}
    residual = lin(att,'self_attn.o_proj')
    x = {m:x[m]+residual[m] for m in x}
    h = norm('post_attention_layernorm',x)
    gate,up = lin(h,'mlp.gate_proj'),lin(h,'mlp.up_proj')
    out = lin({m:F.silu(gate[m])*up[m] for m in x},'mlp.down_proj')
    return {m:x[m]+out[m] for m in x}


def corpus(folder,probe):
    tokenizer = Tokenizer.from_file(str(folder/'tokenizer.json'))
    ids = [tokenizer.encode(s,add_special_tokens=False).ids for s in probe.read_text().splitlines() if s.strip()]
    if not ids or min(map(len,ids))<2:
        raise ValueError("each line requires at least two tokens")
    t = max(map(len,ids))-1
    inputs = torch.zeros((len(ids),t),dtype=torch.long)
    labels = torch.full_like(inputs,-100)
    for i,row in enumerate(ids):
        inputs[i,:len(row)-1] = torch.tensor(row[:-1])
        labels[i,:len(row)-1] = torch.tensor(row[1:])
    return inputs,labels


@torch.inference_mode()
def forward(src,tokens,valid,modes):
    c = src.config
    positions = torch.arange(tokens.shape[1])
    d = c['head_dim']
    phase = torch.outer(positions.float(),1./(c['rope_theta']**(torch.arange(0,d,2).float()/d)))
    cos,sin = phase.repeat(1,2).cos(),phase.repeat(1,2).sin()
    name = 'model.embed_tokens.weight'
    emb = src.embedding(tokens) if hasattr(src,'embedding') else src.get(name)[tokens]
    x = {m:weight(emb.flatten(0,1),precision(m,True)).view_as(emb) for m in modes}
    for i in range(c['num_hidden_layers']):
        x = block(src,x,cos,sin,i)
        if i%4==3:
            print(f"completed layer {i+1}/{c['num_hidden_layers']}",file=sys.stderr,flush=True)
    norm = src.get('model.norm.weight')
    final = {m:rms(x[m][valid],norm,c['rms_norm_eps']) for m in modes}
    # Chunk vocabulary so that even the 8B output projection is never expanded at once.
    head = name if c['tie_word_embeddings'] else 'lm_head.weight'
    logits = {m:torch.empty((int(valid.sum()),c['vocab_size'])) for m in modes}
    for offset in range(0,c['vocab_size'],4096):
        rows = slice(offset,offset+4096)
        pred = linear(final,src.get(head,rows),vocab=True)
        for m in modes:
            logits[m][:,rows] = pred[m]
    return logits


@torch.inference_mode()
def run(src,probe,modes,validate=False):
    c = src.config
    tokens,labels = corpus(src.path,probe)
    valid = labels!=-100
    y = labels[valid]
    logits = forward(src,tokens,valid,modes)
    report = {'probe_sha256':digest(probe), 'lines':len(tokens), 'predictions':len(y),
              'reference':'BF16 checkpoint expanded to FP32', 'variants':{}}
    if validate:
        if c['hidden_size'] != 1024:
            raise ValueError("stock comparison reserved for 0.6B")
        from transformers import Qwen3ForCausalLM
        model = Qwen3ForCausalLM.from_pretrained(str(src.path), local_files_only=True,
                    dtype=torch.float32, attn_implementation='sdpa').eval()
        stock = model(tokens,use_cache=False).logits[valid]
        diff = (stock-logits['reference']).abs()
        report['reference_check'] = {'max_abs_logit':diff.max().item(),
                                     'mean_abs_logit':diff.mean().item(),
                                     'top1_match':(stock.argmax(1)==logits['reference'].argmax(1)).float().mean().item()}
        if diff.max()>.01:
            raise RuntimeError(f"stock model mismatch {report['reference_check']}")
    base = logits['reference'].argmax(1)
    baseline = F.cross_entropy(logits['reference'],y).item()
    for m,logit in logits.items():
        loss = F.cross_entropy(logit,y).item()
        report['variants'][m] = {'ppl':math.exp(loss), 'ppl_change':math.expm1(loss-baseline),
                     'top1_match': (logit.argmax(1)==base).float().mean().item(),
                     'top1_accuracy': (logit.argmax(1)==y).float().mean().item()}
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--model',choices=('qwen3-06','qwen3-8b'),default='qwen3-06')
    parser.add_argument('--probe',type=Path,default=ROOT/'examples/probe.txt')
    parser.add_argument('--modes',nargs='+',choices=VARIANTS,default=VARIANTS)
    parser.add_argument('--threads',type=int,default=6)
    parser.add_argument('--validate',action='store_true')
    args=parser.parse_args()
    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    result=run(Source(args.folder,args.model),args.probe,
               list(dict.fromkeys(['reference',*args.modes])),args.validate)
    print(json.dumps({'model':args.model,**result},indent=2,allow_nan=False))
