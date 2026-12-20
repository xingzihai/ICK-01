"""Export two genuine Qwen3-8B W6 tiles and four A8 batches for RTL replay."""
import argparse
import json
from pathlib import Path
import numpy as np

from tools.pe_precision import B, K, N, ROOT, activation_codes, matmul, weight_codes


def export(folder, out):
    import torch
    from safetensors import safe_open
    from tools.quality import Source, block, corpus, digest, rms

    torch.set_num_threads(4)
    src = Source(folder, "qwen3-8b")
    c = src.config
    report = json.loads((ROOT/'results/pe_precision.json').read_text())
    probe = ROOT/'examples/probe.txt'
    if digest(probe)!=report['probe_sha256'] or digest(ROOT/'configs/qwen3-8b.json')!=report['lock_sha256']:
        raise ValueError("fixture must match the numerical study")
    ids, labels = corpus(folder, probe)
    if c['hidden_size']!=K or torch.any(labels[:8,15]==-100):
        raise ValueError("expected Qwen3-8B and the original contextual inputs")
    emb = 'model.embed_tokens.weight'
    with safe_open(folder/src.files[emb],framework='pt') as handle:
        table = handle.get_tensor(emb)
        x, anchor = table[ids].float(), table[:B].float()
        del table
    g0 = src.get('model.layers.0.input_layernorm.weight')
    eps = c['rms_norm_eps']
    inputs = [rms(anchor,g0,eps).numpy(), rms(x,g0,eps)[:B,15].numpy()]
    # Keep the exact same padded reference batch as tools.pe_precision.
    d = c['head_dim']
    pos = torch.arange(ids.shape[1],dtype=torch.float32)
    inv = 1. / c['rope_theta']**(torch.arange(0,d,2).float()/d)
    phase = torch.outer(pos,inv).repeat(1,2)
    cos,sin = phase.cos(),phase.sin()
    hidden = {'reference':x}
    for i in range(17):
        hidden = block(src,hidden,cos,sin,i)
    h = rms(hidden['reference'],src.get('model.layers.17.input_layernorm.weight'),eps)
    inputs.extend(h[B:2*B,p].numpy() for p in (0,15))
    tensors = [src.get('model.layers.0.self_attn.q_proj.weight',slice(0,N)).numpy(),
               src.get('model.layers.17.self_attn.k_proj.weight',slice(720,720+N)).numpy()]
    q,s = [np.stack(items) for items in zip(*(weight_codes(w,6) for w in tensors))]
    a,t = [np.stack(items) for items in zip(*(activation_codes(v,'g128') for v in inputs))]
    ref = np.stack([matmul(v,tensors[i//2]) for i,v in enumerate(inputs)])
    errors = []
    for p in range(4):
        y = matmul((a[p],t[p]),(q[p//2],s[p//2]))
        errors.append(float(np.linalg.norm(y-ref[p])/np.linalg.norm(ref[p])))
    np.testing.assert_allclose(errors[0],report['anchor_first_q_rows_token_ids_0_to_3']['w6_g128'],rtol=1.e-5)
    np.testing.assert_allclose(errors[2],report['overall']['errors']['w6_g128']['worst'],rtol=1.e-4)
    out.parent.mkdir(parents=True,exist_ok=True)
    np.savez(out, q=q, s=s.astype('<f2'), a=a, t=t, ref=ref)
    return errors


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--out',type=Path,default=ROOT/'build/pe/real.npz')
    args = parser.parse_args()
    errors = export(args.folder,args.out)
    print(json.dumps(dict(output=str(args.out), relative_errors=errors),indent=2))
