"""Export 24 fixed Qwen3-8B W6/A8 projection windows, offline."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from typing import NamedTuple, Optional

import numpy as np

from ick.image import load_image
from ick.w6 import project6, unpack6
from tools.pe_precision import B, G, K, N, ROOT, activation_codes, matmul, weight_codes


class Case(NamedTuple):
    layer: int
    projection: str
    row: int
    line: Optional[int]
    position: Optional[int]
    k_offset: int = 0

    @property
    def tensor(self):
        module = 'self_attn' if self.projection in ATTENTION else 'mlp'
        return f'model.layers.{self.layer}.{module}.{self.projection}.weight'

    @property
    def rows(self):
        return slice(self.row, self.row + N)

    @property
    def columns(self):
        return slice(self.k_offset, self.k_offset + K)


ATTENTION = ('q_proj', 'k_proj', 'v_proj', 'o_proj')
CASES = (
    # The first four reproduce pe_fixtures. None selects vocabulary IDs 0..3.
    Case(0, 'q_proj', 0, None, None), Case(0, 'q_proj', 0, 0, 15),
    Case(17, 'k_proj', 720, 4, 0), Case(17, 'k_proj', 720, 4, 15),
    # Six complete K dimensions at each of three depths.
    Case(0, 'q_proj', 576, 4, 4), Case(0, 'k_proj', 0, 0, 8),
    Case(0, 'v_proj', 1008, 8, 15), Case(0, 'o_proj', 1744, 4, 0),
    Case(0, 'gate_proj', 1744, 0, 15), Case(0, 'up_proj', 10512, 8, 4),
    Case(17, 'q_proj', 2320, 8, 8), Case(17, 'k_proj', 432, 0, 4),
    Case(17, 'v_proj', 288, 4, 0), Case(17, 'o_proj', 4080, 0, 15),
    Case(17, 'gate_proj', 7008, 8, 8), Case(17, 'up_proj', 5248, 4, 15),
    Case(35, 'q_proj', 4080, 0, 15), Case(35, 'k_proj', 1008, 8, 8),
    Case(35, 'v_proj', 0, 4, 4), Case(35, 'o_proj', 0, 8, 0),
    Case(35, 'gate_proj', 12272, 4, 4), Case(35, 'up_proj', 0, 0, 8),
    # Same down projection, rows and input tokens, disjoint first/last thirds.
    Case(17, 'down_proj', 4080, 8, 8, 0), Case(17, 'down_proj', 4080, 8, 8, 8192),
)


def records_for_case(matrix, case):
    if case.row < 0 or case.row % N or case.k_offset < 0 or case.k_offset % G:
        raise ValueError('unaligned projection window')
    g = case.k_offset // G
    tile = matrix[case.rows, g:g + K//G]
    if tile.shape != (N, K//G, 98) or tile.dtype != np.uint8:
        raise ValueError(f'invalid W6 window for {case}')
    return tile.copy()


def read_packages(packed):
    manifest = (packed/'manifest.json').read_bytes()
    meta = json.loads(manifest)
    if meta['model'] != 'qwen3-8b' or meta['bits'] != 6:
        raise ValueError('expected Qwen3-8B W6 archive')
    records, digests = {}, {}
    for layer in sorted({c.layer for c in CASES}):
        name = f'model.layers.{layer}.ick'
        entry, = [b for b in meta['blocks'] if b['package'] == name]
        data = (packed/name).read_bytes()
        digests[name] = sha256(data).hexdigest()
        if digests[name] != entry['sha256'] or len(data) != entry['bytes']:
            raise ValueError(f'package digest/size mismatch for {name}')
        img = load_image(data)
        if img.bits != 6 or img.image_id != entry['id'] or sorted(img.matrices) != entry['matrices']:
            raise ValueError(f'manifest mismatch for {name}')
        for case in CASES:
            if case.layer == layer:
                records[case] = records_for_case(img.matrices[case.tensor], case)
        del img, data
    return records, dict(manifest_sha256=sha256(manifest).hexdigest(), packages_sha256=digests)


def evaluate(w, x, records):
    """Check every packed bit against independent quantization of the raw BF16 slice."""
    if w.shape != (N, K) or x.shape != (B, K):
        raise ValueError('wrong projection shape')
    q, s = unpack6(records)
    expected_q, expected_s = weight_codes(w, 6)
    if not np.array_equal(q, expected_q):
        raise ValueError('packed W6 codes disagree with checkpoint')
    if not np.array_equal(s.view('<u2'), expected_s.astype('<f2').view('<u2')):
        raise ValueError('packed FP16 scales disagree with checkpoint')
    a, t = activation_codes(x, 'g128')
    ref = matmul(x, w)
    y = matmul((a, t), (q, s.astype('<f4')))
    if y.tobytes() != project6(records, x).tobytes():
        raise ValueError('FP32 output disagrees with packed W6 projection')
    return dict(q=q, s=s.copy(), a=a, t=t, ref=ref), y


def sample(src, probe, records):
    import torch
    from torch.nn import functional as F
    from safetensors import safe_open
    from tools.quality import attention, block, corpus, rms

    ids, labels = corpus(src.path, probe)
    for c in CASES:
        if c.line is not None:
            valid = labels[c.line:c.line+B, c.position]
            if len(valid) != B or torch.any(valid == -100):
                raise ValueError(f'missing probe tokens for {c}')
    cfg = src.config
    eps, d = cfg['rms_norm_eps'], cfg['head_dim']
    pos = torch.arange(ids.shape[1], dtype=torch.float32)
    inv = 1. / cfg['rope_theta']**(torch.arange(0, d, 2).float()/d)
    phase = torch.outer(pos, inv).repeat(1, 2)
    cos, sin = phase.cos(), phase.sin()
    emb = 'model.embed_tokens.weight'
    with safe_open(src.path/src.files[emb], framework='pt') as f:
        table = f.get_tensor(emb)
        x, initial = table[ids].float(), table[:B].float()
        del table
    anchor = rms(initial, src.get('model.layers.0.input_layernorm.weight'), eps)
    results = {}
    for layer in range(cfg['num_hidden_layers']):
        selected = [c for c in CASES if c.layer == layer]
        if not selected:
            x = block(src, {'reference': x}, cos, sin, layer)['reference']
            continue
        prefix = f'model.layers.{layer}.'

        def get(name):
            return src.get(prefix + name + '.weight')

        def linear(act, name):
            weight = get(name)
            for c in selected:
                if c.tensor == prefix + name + '.weight':
                    inputs = anchor if c.line is None else act[c.line:c.line+B, c.position]
                    values = inputs[:, c.columns].numpy()
                    w = weight[c.rows, c.columns].numpy()
                    results[c] = evaluate(w, values, records[c])
            return F.linear(act, weight)

        h = rms(x, get('input_layernorm'), eps)
        q, k, v = [linear(h, 'self_attn.' + p) for p in ATTENTION[:3]]
        y = attention(q, k, v, cos, sin, cfg, get('self_attn.q_norm'),
                      get('self_attn.k_norm'), 'reference')
        x = x + linear(y, 'self_attn.o_proj')
        h = rms(x, get('post_attention_layernorm'), eps)
        gate, up = linear(h, 'mlp.gate_proj'), linear(h, 'mlp.up_proj')
        x = x + linear(F.silu(gate) * up, 'mlp.down_proj')
    return [results[c] for c in CASES]


def summarize(results):
    data = {k: np.ascontiguousarray(np.stack([row[k] for row, _ in results]))
            for k in ('q', 's', 'a', 't', 'ref')}
    outputs = np.ascontiguousarray(np.stack([y for _, y in results]), dtype='<f4')
    ref = data['ref']
    if len(outputs) != len(CASES) or not np.isfinite(outputs).all():
        raise ValueError('invalid projection outputs')
    norm = np.linalg.norm(ref, axis=(1, 2))
    if not np.isfinite(norm).all() or (norm == 0).any():
        raise ValueError('invalid reference norm')
    diff = np.linalg.norm(outputs - ref, axis=(1, 2))
    error = diff / norm
    cases = [dict(id=i, **c._asdict(), tensor=c.tensor,
                  output_fp32_sha256=sha256(outputs[i].tobytes()).hexdigest(),
                  quantization_relative_error=float(error[i]),
                  ref_norm=float(norm[i]), abs_error_norm=float(diff[i]))
             for i, c in enumerate(CASES)]

    def stats(sl):
        e = error[sl]
        return dict(count=len(e), mean=float(e.mean()), median=float(np.median(e)),
                    p95=float(np.quantile(e, .95)), worst=float(e.max()),
                    pooled=float(np.linalg.norm(diff[sl])/np.linalg.norm(norm[sl])))

    report = dict(model='Qwen3-8B', format='W6A8g128', count=len(cases),
                  matrix=dict(batch=B, outputs=N, inputs=K, group=G),
                  output_fp32_sha256=sha256(outputs.tobytes()).hexdigest(),
                  stats=dict(all=stats(slice(None)), added_full_k=stats(slice(4,22)),
                             down_slices=stats(slice(22,None))), cases=cases)
    return data, report


def check_anchors(report, precision, previous):
    cases = report['cases']
    np.testing.assert_allclose(cases[0]['quantization_relative_error'],
                               precision['anchor_first_q_rows_token_ids_0_to_3']['w6_g128'], rtol=1e-5)
    np.testing.assert_allclose(cases[2]['quantization_relative_error'],
                               precision['overall']['errors']['w6_g128']['worst'], rtol=1e-4)
    passes = previous['designs']['pe01']['passes']
    for i in range(4):
        np.testing.assert_allclose(cases[i]['quantization_relative_error'],
                                   passes[i]['quantization_relative_error'], rtol=1e-4)
        if cases[i]['output_fp32_sha256'] != passes[i]['output_fp32_sha256']:
            raise ValueError(f'FP32 digest differs from pe_real for case {i}')


def export(folder, packed, out, report_path):
    import torch
    from tools.quality import Source, digest

    torch.set_num_threads(4)
    precision = json.loads((ROOT/'results/pe_precision.json').read_text())
    previous = json.loads((ROOT/'results/pe_real.json').read_text())
    probe = ROOT/'examples/probe.txt'
    lock = ROOT/'configs/qwen3-8b.json'
    if digest(probe) != precision['probe_sha256'] or digest(lock) != precision['lock_sha256']:
        raise ValueError('model lock or text differs from the PE study')
    src = Source(folder, 'qwen3-8b')
    records, archive = read_packages(packed)
    data, report = summarize(sample(src, probe, records))
    check_anchors(report, precision, previous)
    out.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with out.open('wb') as stream:
        np.savez(stream, **data)
    report.update(lock_sha256=digest(lock), probe_sha256=digest(probe), **archive,
                  npz_sha256=digest(out), numpy_version=np.__version__, torch_version=torch.__version__)
    report_path.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    return report['stats']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', nargs='?', type=Path, default=ROOT/'build/models/qwen3-8b')
    parser.add_argument('--packed', type=Path, default=ROOT/'build/qwen3-8b-w6')
    parser.add_argument('--out', type=Path, default=ROOT/'build/projection/real.npz')
    parser.add_argument('--report', type=Path, default=ROOT/'results/projection_fixtures.json')
    args = parser.parse_args()
    print(json.dumps(export(args.folder, args.packed, args.out, args.report), indent=2))
