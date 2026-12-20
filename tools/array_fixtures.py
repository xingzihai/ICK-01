"""Four Qwen3-8B weight tiles with two shared, consecutive 32-token inputs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from ick.image import load_image
from ick.w6 import pack6, project6, unpack6
from tools.pe_precision import B, G, K, N, ROOT, activation_codes, matmul, weight_codes
from tools.projection_fixtures import Case, records_for_case

TOKENS = 32
LINES = (4, 5)
LAYERS = (0, 17)
CASES = (
    Case(0, 'q_proj', 0, LINES[0], 0),
    Case(0, 'q_proj', 16, LINES[0], 0),
    Case(17, 'k_proj', 720, LINES[0], 0),
    Case(17, 'v_proj', 288, LINES[0], 0),
)


def text_input(folder, probe):
    from tokenizers import Tokenizer

    lines = probe.read_text(encoding='utf-8').splitlines()
    text = '\n'.join(lines[i] for i in LINES)
    tokenizer = Tokenizer.from_file(str(folder/'tokenizer.json'))
    ids = tokenizer.encode(text, add_special_tokens=False).ids
    if len(ids) < TOKENS:
        raise ValueError('need 32 consecutive input tokens')
    return dict(lines=list(LINES), separator='\n', add_special_tokens=False,
                text_sha256=sha256(text.encode()).hexdigest(), total_tokens=len(ids),
                positions=list(range(TOKENS)), token_ids=ids[:TOKENS])


def layer_inputs(src, ids):
    import torch
    from safetensors import safe_open
    from tools.quality import block, rms

    cfg = src.config
    if cfg['hidden_size'] != K or len(ids) != TOKENS:
        raise ValueError('unexpected input dimensions')
    emb = 'model.embed_tokens.weight'
    with safe_open(src.path/src.files[emb], framework='pt') as f:
        table = f.get_tensor(emb)
        x = table[torch.tensor([ids])].float()
        del table
    d = cfg['head_dim']
    inv = 1. / cfg['rope_theta']**(torch.arange(0, d, 2).float()/d)
    phase = torch.outer(torch.arange(TOKENS, dtype=torch.float32), inv).repeat(1, 2)
    cos, sin = phase.cos(), phase.sin()
    inputs = {}
    for layer in range(max(LAYERS) + 1):
        if layer in LAYERS:
            gamma = src.get(f'model.layers.{layer}.input_layernorm.weight')
            inputs[layer] = rms(x, gamma, cfg['rms_norm_eps'])[0].numpy()
        if layer != max(LAYERS):
            x = block(src, {'reference': x}, cos, sin, layer)['reference']
    return inputs


def read_packages(packed):
    manifest = (packed/'manifest.json').read_bytes()
    meta = json.loads(manifest)
    if (meta['model'], meta['bits']) != ('qwen3-8b', 6):
        raise ValueError('expected a Qwen3-8B W6 archive')
    records, hashes = {}, {}
    for layer in LAYERS:
        name = f'model.layers.{layer}.ick'
        entry, = [b for b in meta['blocks'] if b['package'] == name]
        payload = (packed/name).read_bytes()
        hashes[name] = sha256(payload).hexdigest()
        if len(payload) != entry['bytes'] or hashes[name] != entry['sha256']:
            raise ValueError(f'invalid digest or length for {name}')
        image = load_image(payload)
        if (image.bits != 6 or image.image_id != entry['id'] or
                sorted(image.matrices) != entry['matrices']):
            raise ValueError(f'invalid W6 directory for {name}')
        for c in CASES:
            if c.layer == layer:
                records[c] = records_for_case(image.matrices[c.tensor], c)
        del image, payload
    return records, dict(manifest_sha256=sha256(manifest).hexdigest(), packages_sha256=hashes)


def evaluate(w, x, records):
    if w.shape != (N, K) or x.shape != (TOKENS, K):
        raise ValueError('expected 16 weight rows and 32 consecutive token positions')
    if not np.array_equal(records, pack6(w)[0]):
        raise ValueError('W6 archive bytes disagree with BF16 checkpoint')
    q, s = unpack6(records)
    expected_q, expected_s = weight_codes(w, 6)
    if not np.array_equal(q, expected_q) or s.tobytes() != expected_s.astype('<f2').tobytes():
        raise ValueError('independent W6 quantizer mismatch')
    a, t = activation_codes(x, 'g128')
    y = matmul((a, t), (q, s.astype('<f4')))
    # Check against eight calls through the four-request packed interface.
    separate = np.concatenate([project6(records, x[i:i+B]) for i in range(0, TOKENS, B)])
    if y.tobytes() != separate.tobytes():
        raise ValueError('joint and four-token projections disagree')
    return dict(q=q, s=s.copy(), a=a, t=t, y=y, ref=matmul(x, w))


def summarize(tiles):
    if len(tiles) != len(CASES):
        raise ValueError('expected four projection blocks')
    types = dict(q='i1', s='<f2', a='i1', t='<f4', y='<f4', ref='<f8')
    data = {k: np.ascontiguousarray(np.stack([tile[k] for tile in tiles]), dtype=dtype)
            for k, dtype in types.items()}
    groups = []
    for index, layer in enumerate(LAYERS):
        pair = [i for i, c in enumerate(CASES) if c.layer == layer]
        left, right = pair
        if any(data[k][left].tobytes() != data[k][right].tobytes() for k in ('a', 't')):
            raise ValueError('broadcast activations or scales differ within a pair')
        groups.append(dict(id=index, layer=layer, blocks=pair,
                           activation_sha256=sha256(data['a'][left].tobytes()).hexdigest(),
                           scale_fp32_sha256=sha256(data['t'][left].tobytes()).hexdigest()))
    ref, y = data['ref'], data['y']
    norms = np.linalg.norm(ref, axis=-1)
    if np.any(norms == 0) or not np.isfinite(norms).all() or not np.isfinite(y).all():
        raise ValueError('invalid outputs for quantization comparison')
    diff = np.linalg.norm(y - ref, axis=-1)
    cases = []
    for i, c in enumerate(CASES):
        pos_error = diff[i] / norms[i]
        cases.append(dict(id=i, tensor=c.tensor, layer=c.layer, projection=c.projection,
                          row=c.row, row_end_inclusive=c.row+N-1, k_offset=c.k_offset,
                          activation_group=LAYERS.index(c.layer),
                          output_fp32_sha256=sha256(y[i].tobytes()).hexdigest(),
                          quantization_relative_error=float(np.linalg.norm(diff[i])/np.linalg.norm(norms[i])),
                          worst_position=int(pos_error.argmax()),
                          worst_position_relative_error=float(pos_error.max())))
    report = dict(model='Qwen3-8B', format='W6A8g128', count=len(cases),
                  matrix=dict(tokens=TOKENS, outputs=N, inputs=K, group=G),
                  activation_groups=groups, cases=cases,
                  output_fp32_sha256=sha256(y.tobytes()).hexdigest(),
                  pooled_relative_error=float(np.linalg.norm(diff)/np.linalg.norm(norms)))
    return data, report


def export(folder, packed, out, report_path):
    import torch
    from tools.quality import Source, digest

    torch.set_num_threads(4)
    src = Source(folder, 'qwen3-8b')
    probe = ROOT/'examples/probe.txt'
    text = text_input(folder, probe)
    records, archive = read_packages(packed)
    inputs = layer_inputs(src, text['token_ids'])
    tiles = [evaluate(src.get(c.tensor, c.rows).numpy(), inputs[c.layer], records[c])
             for c in CASES]
    data, report = summarize(tiles)
    for case, c in zip(report['cases'], CASES):
        case['weight_record_sha256'] = sha256(records[c].tobytes()).hexdigest()
    out.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with out.open('wb') as stream:
        np.savez(stream, **data)
    report.update(text=text, lock_sha256=digest(ROOT/'configs/qwen3-8b.json'),
                  probe_sha256=digest(probe), **archive, npz_sha256=digest(out),
                  numpy_version=np.__version__, torch_version=torch.__version__)
    report_path.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', nargs='?', type=Path, default=ROOT/'build/models/qwen3-8b')
    parser.add_argument('--packed', type=Path, default=ROOT/'build/qwen3-8b-w6')
    parser.add_argument('--out', type=Path, default=ROOT/'build/array/real.npz')
    parser.add_argument('--report', type=Path, default=ROOT/'results/array_fixtures.json')
    args = parser.parse_args()
    result = export(args.folder, args.packed, args.out, args.report)
    print(json.dumps({k: result[k] for k in
                      ('npz_sha256', 'output_fp32_sha256', 'pooled_relative_error')}, indent=2))
