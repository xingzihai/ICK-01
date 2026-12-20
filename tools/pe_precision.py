"""Fixed-shape Qwen3-8B microbenchmark. Use python -m tools.pe_precision PATH.

The default experiment uses real FP32 inputs from the unmodified BF16 checkpoint.
The quantizer and the fixed-point reduction are evaluated independently of RTL.
Only this experiment's main entry point requires the optional model libraries.
"""
import argparse
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
K, B, N, G = 4096, 4, 16, 128
LAYERS = (0, 17, 35)
POSITIONS = (0, 4, 8, 15)
STRATA = 8
BITS = (4, 5, 6, 8)
FACTORS = (1., .99, .98, .96, .94, .92, .90, .85, .80, 1.01)
W_FORMATS = ('fp', 'w4', 'w5', 'w6', 'w8', 'w4fit', 'w6fit')
A_FORMATS = ('fp', 'row', 'g128', 'g128half')


def weight_codes(w, bits, fitted=False):
    """Symmetric baseline, or offline scale search with signed extra negative code."""
    x = np.asarray(w, dtype=np.float32)
    if bits not in BITS or x.ndim != 2 or x.shape[1] != K or not np.isfinite(x).all():
        raise ValueError("unsupported weights")
    x = x.reshape(len(x), -1, G)
    limit = (1 << (bits-1)) - 1
    peak = np.abs(x).max(axis=-1)
    raw = np.where(peak == 0, 1., peak / limit)

    def quant(sc, lowest):
        if sc.max() > 65504:
            raise ValueError("FP16 weight scale overflow")
        s = np.maximum(sc, 2.**-24).astype('f2').astype('f4')
        q = np.clip(np.rint(x / s[..., None]), lowest, limit).astype('i1')
        return q, s

    q, s = quant(raw, -limit)
    if fitted:
        # Retain the original codes unless a candidate reduces squared weight error.
        err = np.square(x - q*s[..., None]).sum(-1, dtype='f8')
        asym = np.maximum(x.max(-1)/limit, -x.min(-1)/(limit+1))
        for factor in FACTORS:
            q2, s2 = quant(asym * factor, -limit-1)
            e2 = np.square(x - q2*s2[..., None]).sum(-1, dtype='f8')
            improve = e2 < err
            q[improve], s[improve], err[improve] = q2[improve], s2[improve], e2[improve]
    return q, s


def activation_codes(x, mode):
    a = np.asarray(x, dtype='f4')
    if mode not in ('row', 'g128', 'g128half') or a.ndim!=2 or a.shape[1]!=K or not np.isfinite(a).all():
        raise ValueError("unsupported activations")
    a = a.reshape(len(a), -1, K if mode=='row' else G)
    peak = np.abs(a).max(-1)
    scale = np.where(peak==0, 1., np.maximum(peak/127, np.finfo('f4').tiny))
    if mode=='g128half':
        if scale.max() > 65504:
            raise ValueError("FP16 activation scale overflow")
        scale = np.maximum(scale, 2.**-24).astype('f2').astype('f4')
    q = np.clip(np.rint(a/scale[...,None]), -127, 127).astype('i1')
    return q.reshape(len(a), -1, G), scale


def matmul(a, w):
    """Ordered FP32 group reduction for A8 × quantized W. Float64 for controls."""
    if isinstance(a, tuple) and isinstance(w, tuple):
        aq, sa = a
        wq, sw = w
        sums = np.einsum('bgk,ngk->bng', aq,wq,dtype='i4')
        values = (sums.astype('f4') * sw[None,:,:]) * sa[:,None,:]
        return np.cumsum(values, axis=-1, dtype='f4')[:,:,-1]
    def floats(t):
        if isinstance(t,tuple):
            q,s = t
            return (q.astype('f8') * s[...,None]).reshape(len(q),K)
        return t.astype('f8')
    return floats(a) @ floats(w).T


def relative_errors(y, ref):
    """Return one relative Frobenius norm for each B×N output block."""
    if y.shape != ref.shape or y.shape[0]%B or y.shape[1]%N:
        raise ValueError("unaligned output")
    def norms(t):
        return np.sqrt(np.square(t.astype('f8')).reshape(len(t)//B,B,-1,N).sum((1,3)))
    denom = norms(ref)
    if np.any(denom == 0):
        raise ValueError("undefined relative error for zero output")
    return (norms(y-ref) / denom).ravel()


def experiment(x,w,with_norm=False):
    inputs = {a:activation_codes(x,a) if a!='fp' else x for a in A_FORMATS}
    ref = matmul(x,w)
    out = {}
    for tag in W_FORMATS:
        ww = w if tag=='fp' else weight_codes(w, int(tag[1]),tag.endswith('fit'))
        for a,aa in inputs.items():
            if tag=='fp' and a=='fp':
                continue
            out[f'{tag}_{a}'] = relative_errors(matmul(aa,ww),ref)
    if with_norm:
        norm = np.sqrt(np.square(ref).reshape(len(ref)//B,B,-1,N).sum((1,3))).ravel()
        return out,norm
    return out


def aggregate(errors,norm=None):
    medians = {}
    for key,values in errors.items():
        medians[key] = dict(mean=float(np.mean(values)), median=float(np.median(values)),
                            p95=float(np.quantile(values,.95)), worst=float(np.max(values)))
        if norm is not None:
            medians[key]['pooled'] = float(np.linalg.norm(values*norm)/np.linalg.norm(norm))
    contrasts = [(f'w{i}_row',f'w{i}_g128') for i in BITS]
    contrasts += [(f'w{i}_g128',f'w{i}fit_g128') for i in (4,6)]
    contrasts += [(f'w{i}_g128',f'w{j}_g128') for i,j in zip(BITS,BITS[1:])]
    contrasts += [('w6_g128','w6_g128half'), ('w8_row','w6_g128')]
    paired = {}
    for base,trial in contrasts:
        diff = errors[trial]-errors[base]
        paired[f'{base}_to_{trial}'] = dict(
            improved=int(np.sum(diff<0)), unchanged=int(np.sum(diff==0)),
            worsened=int(np.sum(diff>0)), mean_delta=float(np.mean(diff)),
            median_delta=float(np.median(diff)), p05_delta=float(np.quantile(diff,.05)),
            p95_delta=float(np.quantile(diff,.95)))
    return dict(tiles=len(next(iter(errors.values()))), errors=medians, paired=paired)


def samples(folder,probe):
    """Stream reference model activations. Each projection gets its actual input."""
    from tools.quality import Source, attention, corpus, digest, rms
    import torch
    from torch.nn import functional as F

    torch.set_num_threads(4)
    src = Source(folder,'qwen3-8b')  # verifies every file against the SHA-256 lock
    ids,labels = corpus(folder,probe)
    c = src.config
    if len(ids)%B or torch.any(labels[:,list(POSITIONS)]==-100) or c['hidden_size']!=K:
        raise ValueError("probe must provide full batches and all selected positions")
    eps, d = c['rms_norm_eps'], c['head_dim']
    t = torch.arange(ids.shape[1],dtype=torch.float32)
    inv = 1. / c['rope_theta']**(torch.arange(0,d,2).float()/d)
    phase = torch.outer(t,inv).repeat(1,2)
    cos, sin = phase.cos(), phase.sin()
    # Gather only required vocabulary rows before converting to FP32.
    from safetensors import safe_open
    emb_name = 'model.embed_tokens.weight'
    with safe_open(folder/src.files[emb_name],framework='pt') as f:
        table = f.get_tensor(emb_name)
        x = table[ids].float()
        initial = table[:B].float()
        del table
    tiles = {}
    norms = {}
    offsets = {}
    for layer in range(max(LAYERS)+1):
        prefix = f'model.layers.{layer}.'
        def get(name):
            return src.get(prefix+name+'.weight')

        def project(act,name):
            w = get(name)
            proj = name.split('.')[-1]
            if layer in LAYERS and w.shape[1]==K:
                # Joint vectorization changes batching only, not the reduction dimension.
                starts = np.linspace(0,len(w)//N-1,STRATA,dtype=int)*N
                offsets[proj] = starts.tolist()
                rows = torch.cat([w[i:i+N] for i in starts]).numpy()
                xs = torch.cat([act[:,pos] for pos in POSITIONS]).numpy()
                tag = f'{layer}.{proj}'
                tiles[tag],norms[tag] = experiment(xs,rows,with_norm=True)
            return F.linear(act,w)
        h = rms(x,get('input_layernorm'),eps)
        if layer==0:
            raw_a = rms(initial,get('input_layernorm'),eps).numpy()
            raw_w = src.get(prefix+'self_attn.q_proj.weight',slice(0,N)).numpy()
            anchor = {tag:float(vals[0]) for tag,vals in experiment(raw_a,raw_w).items()}
        q,k,v = [project(h,'self_attn.'+p+'_proj') for p in 'qkv']
        y = attention(q,k,v,cos,sin,c,get('self_attn.q_norm'),get('self_attn.k_norm'),'reference')
        x = x + project(y,'self_attn.o_proj')
        h = rms(x,get('post_attention_layernorm'),eps)
        gate = project(h,'mlp.gate_proj')
        up = project(h,'mlp.up_proj')
        if layer != max(LAYERS):
            x = x + project(F.silu(gate)*up,'mlp.down_proj')
    keys = list(next(iter(tiles.values())))

    def merged(include):
        labels = [label for label in tiles if include(label)]
        errors = {k:np.concatenate([tiles[label][k] for label in labels]) for k in keys}
        return aggregate(errors,np.concatenate([norms[label] for label in labels]))

    layers = {i:merged(lambda tag:tag.startswith(f'{i}.')) for i in LAYERS}
    projections = {p:merged(lambda tag:tag.endswith('.'+p)) for p in offsets}
    worst_tag = max(tiles,key=lambda t:tiles[t]['w6_g128'].max())
    j = int(tiles[worst_tag]['w6_g128'].argmax())
    batch,weight_block = divmod(j,STRATA)
    pos,quartet = divmod(batch,len(ids)//B)
    worst = dict(layer_projection=worst_tag, token_position=POSITIONS[pos],zero_based_line=quartet*B,
                 row=offsets[worst_tag.split('.')[1]][weight_block],ref_norm=float(norms[worst_tag][j]),
                 abs_error_norm=float(norms[worst_tag][j]*tiles[worst_tag]['w6_g128'][j]),
                 median_ref_norm=float(np.median(np.concatenate(list(norms.values())))))
    return dict(model='Qwen3-8B', lock_sha256=digest(ROOT/'configs/qwen3-8b.json'),
                probe_sha256=digest(probe), shape=[B,N,K], layers=LAYERS,
                positions=POSITIONS, line_count=len(ids), start_rows=offsets, fit_grid=FACTORS,
                metric='relative Frobenius error by 4x16 output tile',
                anchor_first_q_rows_token_ids_0_to_3=anchor,
                overall=merged(lambda _:True), worst_w6_g128=worst, by_layer=layers,
                by_projection=projections)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    args=parser.parse_args()
    print(json.dumps(samples(args.folder, ROOT/'examples/probe.txt'),indent=2,allow_nan=False))
