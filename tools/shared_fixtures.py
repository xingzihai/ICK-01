"""Export eight Qwen3-8B Q tiles and one shared activation window, offline."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ick.w6 import unpack6
from .array_bench import RESULTS, dataset, digest
from .array_layout import package
from .array_rtl import ROOT

TENSOR = 'model.layers.0.self_attn.q_proj.weight'
PACKAGE = 'model.layers.0.ick'
SHAPES = dict(q=((8, 16, 32, 128), 'i1'), s=((8, 16, 32), '<f2'),
              a=((32, 32, 128), 'i1'), t=((32, 32), '<f4'))
REPORT = RESULTS/'shared_fixtures.json'
OUT = ROOT/'build/shared/real.npz'


def reference(q, s, a, t):
    """32 signed integer group products, separate FP32 multiplies and adds."""
    for name, values in dict(q=q, s=s, a=a, t=t).items():
        shape, dtype = SHAPES[name]
        if values.shape != shape or values.dtype != dtype:
            raise ValueError('bad layout for '+name)
    if q.min() < -32 or q.max() > 31:
        raise ValueError('invalid signed W6')
    if any(not np.all(np.isfinite(x) & (x > 0)) for x in (s, t)):
        raise ValueError('bad scale')
    with np.errstate(over='raise', invalid='raise', under='ignore'):
        for group in range(32):
            dots = a[:, group].astype('i8') @ q[:, :, group].astype('i8').swapaxes(1, 2)
            product = dots.astype('<f4') * s[:, None, :, group].astype('<f4')
            product *= t[None, :, group, None]
            if group == 0:
                y = product
            else:
                y += product
    return y


def decode_tiles(wire, records):
    """Decode the little-endian 6-bit wire words independently of ICK6 bit planes."""
    if (wire.shape != (512, 64*98) or wire.dtype != 'u1' or
            records.shape != (128, 32, 98) or records.dtype != 'u1'):
        raise ValueError('wrong W6 frame or record shape')
    dense = wire[:, :8*98].reshape(512, 8, 98).transpose(1, 0, 2).copy()
    bits = np.unpackbits(dense[:, :, :96], axis=-1, bitorder='little')
    codes = np.packbits(bits.reshape(8, 16, 32, 128, 6), axis=-1, bitorder='little')
    q = ((codes[..., 0] << 2).view('i1') >> 2)
    s = dense[:, :, 96:].view('<f2').reshape(8, 16, 32).copy()
    if not np.all(np.isfinite(s) & (s > 0)):
        raise ValueError('invalid FP16 scale')
    archive_q, archive_s = unpack6(records)
    if q.tobytes() != archive_q.tobytes() or s.tobytes() != archive_s.tobytes():
        raise ValueError('W DMA frame disagrees with ICK6 records')
    if len({tile.tobytes() for tile in dense}) != 8:
        raise ValueError('expected eight distinct weight tiles')
    return q, s, dense


def first_frame(directory, layout):
    raw = (directory/'index.json').read_bytes()
    if digest(raw) != layout['index_sha256']:
        raise ValueError('wrong W index')
    index = json.loads(raw)
    if any(index[k] != layout[k] for k in ('stream_sha256', 'manifest_sha256', 'bytes')):
        raise ValueError('index and layout differ')
    frame = index['commands'][0]
    expected = dict(offset=0, stride=64*98, clusters=64, layer=0, phase=0,
                    first_tile=0, slot=0, tensor=TENSOR, row=0, k=0)
    if any(frame[k] != v for k, v in expected.items()):
        raise ValueError('unexpected first DMA descriptor')
    stream = directory/(index['stream_sha256']+'.bin')
    if stream.stat().st_size != layout['bytes']:
        raise ValueError('bad W stream length')
    with stream.open('rb') as source:
        data = source.read(512*frame['stride'])
    if digest(data) != frame['sha256']:
        raise ValueError('corrupt W frame')
    return np.frombuffer(data, dtype='u1').reshape(512, frame['stride']), frame


def build_fixture(q, s, base):
    """Cross-check against v0.5's first two independent Q projections."""
    old_q, old_s, old_a, old_t, old_y = base
    a, t = old_a[0].copy(), old_t[0].copy()
    y = reference(q, s, a, t)
    for name, current, prior in (('q', q[:2], old_q[:2]), ('s', s[:2], old_s[:2]),
                                  ('a', a, old_a[1]), ('t', t, old_t[1]),
                                  ('y', y[:2], old_y[:2])):
        if current.tobytes() != prior.tobytes():
            raise ValueError('v0.5 anchor mismatch for '+name)
    return dict(q=q, s=s, a=a, t=t, y=y)


def load(path=OUT, report_path=REPORT):
    """Check the serialized data before passing it to simulation."""
    report = json.loads(report_path.read_text())
    if digest(path.read_bytes()) != report['npz_sha256']:
        raise ValueError('shared fixture digest mismatch')
    with np.load(path, allow_pickle=False) as f:
        args = tuple(f[k] for k in SHAPES)
        y = f['y']
    if (y.shape != (8, 32, 16) or y.dtype != '<f4' or
            y.tobytes() != reference(*args).tobytes() or
            digest(y.tobytes()) != report['output_fp32_sha256']):
        raise ValueError('shared FP32 reference mismatch')
    return (*args, y)


def export(real, packed, directory, out, report_path):
    sources = [RESULTS/'array_fixtures.json', RESULTS/'array_layout.json',
               ROOT/'tools/shared_fixtures.py', ROOT/'tools/array_bench.py',
               ROOT/'tools/array_layout.py', ROOT/'ick/w6.py', ROOT/'ick/image.py']
    source_sha256 = {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in sources}
    fixtures = json.loads(sources[0].read_text())
    layout = json.loads(sources[1].read_text())
    base = dataset(real)
    raw = (packed/'manifest.json').read_bytes()
    if not digest(raw) == fixtures['manifest_sha256'] == layout['manifest_sha256']:
        raise ValueError('W package manifest mismatch')
    meta = json.loads(raw)
    entry, = [b for b in meta['blocks'] if b['package'] == PACKAGE]
    if (meta['model'] != 'qwen3-8b' or meta['bits'] != 6 or
            entry['sha256'] != fixtures['packages_sha256'][PACKAGE]):
        raise ValueError('wrong layer 0 W6 package')
    image = package(packed, meta, 0)
    if image.matrices[TENSOR].shape != (4096, 32, 98):
        raise ValueError('unexpected Q projection dimensions')
    records = image.matrices[TENSOR][:128].copy()
    del image
    wire, frame = first_frame(directory, layout)
    q, s, dense = decode_tiles(wire, records)
    data = build_fixture(q, s, base)
    cases = [dict(id=i, row=i*16, row_end_inclusive=i*16+15,
                  weight_record_sha256=digest(records[i*16:i*16+16].tobytes()),
                  weight_dense_sha256=digest(dense[i].tobytes()),
                  output_fp32_sha256=digest(data['y'][i].tobytes())) for i in range(8)]
    group = fixtures['activation_groups'][0]
    if (group['layer'] != 0 or group['blocks'] != [0, 1] or
            digest(data['a'].tobytes()) != group['activation_sha256'] or
            digest(data['t'].tobytes()) != group['scale_fp32_sha256']):
        raise ValueError('unexpected activation source')
    for i in range(2):
        old = fixtures['cases'][i]
        if (any(old[k] != cases[i][k] for k in ('row', 'weight_record_sha256', 'output_fp32_sha256'))
                or old['tensor'] != TENSOR or old['k_offset'] != 0 or
                cases[i]['weight_dense_sha256'] != layout['fixture_dense_sha256'][str(i)]):
            raise ValueError('inconsistent v0.5 record hashes')
    report = dict(model='Qwen3-8B', format='W6A8g128', tensor=TENSOR, count=8,
                  matrix=dict(tokens=32, outputs_per_cluster=16, inputs=4096, group=128),
                  cases=cases, output_fp32_sha256=digest(data['y'].tobytes()),
                  activation_sha256=group['activation_sha256'],
                  scale_fp32_sha256=group['scale_fp32_sha256'],
                  weight_payload_B=dense.nbytes, activation_payload_B=data['a'].nbytes+data['t'].nbytes,
                  outputs=data['y'].size, matched_v05_outputs=data['y'][:2].size,
                  source_sha256=source_sha256, array_npz_sha256=fixtures['npz_sha256'],
                  manifest_sha256=layout['manifest_sha256'], package_sha256=entry['sha256'],
                  index_sha256=layout['index_sha256'], expected_stream_sha256=layout['stream_sha256'],
                  checked_frame_sha256=frame['sha256'], checked_frame_B=wire.nbytes)
    out.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp, TemporaryDirectory(dir=report_path.parent) as meta_tmp:
        staged = Path(tmp)/'real.npz'
        np.savez(staged, **data)
        report['npz_sha256'] = digest(staged.read_bytes())
        metadata = Path(meta_tmp)/'summary.json'
        metadata.write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
        load(staged, metadata)
        staged.replace(out)
        metadata.replace(report_path)
    return report


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--real', type=Path, default=ROOT/'build/array/real.npz')
    p.add_argument('--packed', type=Path, default=ROOT/'build/qwen3-8b-w6')
    p.add_argument('--directory', type=Path, default=ROOT/'build/array/decode')
    p.add_argument('--out', type=Path, default=OUT)
    p.add_argument('--report', dest='report_path', type=Path, default=REPORT)
    args = p.parse_args()
    result = export(**vars(args))
    print({k: result[k] for k in ('npz_sha256', 'output_fp32_sha256', 'outputs', 'matched_v05_outputs')})
