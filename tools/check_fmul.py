"""Bit-for-bit binary32 multiplier regression and combinational synthesis check."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
RTL = ROOT / 'rtl/ick_fmul.sv'
TB = ROOT / 'tests/fmul_tb.sv'
U32 = np.uint32
SIGN, MAG, INF, NAN = 0x80000000, 0x7fffffff, 0x7f800000, 0x7fc00000


def vectors(seed, random_count):
    rng = np.random.default_rng(seed)
    groups = {}

    def put(name, a, b):
        x, y = np.broadcast_arrays(np.asarray(a, U32), np.asarray(b, U32))
        groups[name] = np.column_stack((x.ravel(), y.ravel()))

    def bits(n):
        return rng.integers(0, 1 << 32, size=n, dtype=U32)

    # Independent hand-checked anchors catch a host with denormals disabled
    # or the wrong rounding mode. Include a tie just at the overflow edge.
    anchors = np.array([
        (0x00000001, 0x3f000000, 0x00000000),
        (0x80000001, 0x3f000000, 0x80000000),
        (0x00000001, 0x3f000001, 0x00000001),
        (0x00000003, 0x3f000000, 0x00000002),
        (0x00ffffff, 0x3f000000, 0x00800000),
        (0x3f800001, 0x3fc00000, 0x3fc00002),
        (0x3f800003, 0x3fc00000, 0x3fc00004),
        (0x3ff80000, 0x3f842108, 0x40000000),
        (0x7f780000, 0x3f842108, INF),
        (INF, SIGN, NAN),
        (INF | SIGN, 0x3f800000, INF | SIGN),
        (0x7f800001, 0x3f800000, NAN),
    ], U32)
    put('anchors', anchors[:, 0], anchors[:, 1])
    edge = np.array([
        0, 1, 2, 3, 0x003fffff, 0x00400000, 0x007ffffe, 0x007fffff,
        0x00800000, 0x00800001, 0x00ffffff, 0x33800000, 0x3effffff,
        0x3f000000, 0x3f000001, 0x3f7fffff, 0x3f800000, 0x3f800001,
        0x3fc00000, 0x3fffffff, 0x40000000, 0x7f7ffffe, 0x7f7fffff,
        INF, INF+1, 0x7fbfffff, NAN, NAN+1, MAG,
    ], U32)
    edge = np.concatenate((edge, edge | SIGN))
    put('signed_edge_cross', edge[:, None], edge)
    e = np.arange(256, dtype=U32) << 23
    put('all_exponent_pairs', e[:, None] | (bits((256, 256)) & 0x807fffff),
        e | (bits((256, 256)) & 0x807fffff))

    # Force each possible leading bit of a subnormal, on both ports.
    lead = U32(1) << np.arange(23, dtype=U32)[:, None]
    sub = lead | (bits((23, 256)) & ((lead-1) | SIGN))
    other = e | (bits(sub.shape) & 0x807fffff)
    put('subnormal_a', sub, other)
    put('subnormal_b', other, sub)

    # Exact halfway products below and above 2.0, and under gradual underflow.
    k = np.arange(8192, dtype=U32)
    put('ties_low', 0x3fc00000, 0x3f800001 + 2*k)
    put('ties_high', 0x3fc00000, 0x3fc00002 + 4*k)
    put('ties_subnormal', 0x3f000000, 2*k+1)
    # Product residue is one bit below, at, or just above a halfway case.
    put('sticky_neighbors', (e[1:-1, None] | 1),
        [0x3fbfffff, 0x3fc00000, 0x3fc00001])
    put('exponent_carry', (e[1:-1, None] | 0x780000),
        [0x3f842107, 0x3f842108, 0x3f842109])
    put('uniform_bits', bits(random_count), bits(random_count))

    a, b = np.concatenate(list(groups.values())).T
    with np.errstate(all='ignore'):
        out = np.multiply(a.view(np.float32), b.view(np.float32), dtype=np.float32)
    expected = out.view(U32)
    expected[(expected & MAG) > INF] = NAN
    np.testing.assert_array_equal(expected[:len(anchors)], anchors[:, 2])
    return a, b, expected, {name: len(rows) for name, rows in groups.items()}


def simulate(work, payload, n):
    (work / 'fmul.hex').write_bytes(payload)
    ivl = os.environ.get('IVL_DIR')
    compiler = ['iverilog'] + (['-B', ivl] if ivl else [])
    runtime = ['vvp'] + (['-M', ivl] if ivl else [])
    subprocess.run(compiler + ['-g2012', '-Wall', '-s', 'fmul_tb', f'-Pfmul_tb.COUNT={n}',
                               '-o', 'sim', RTL, TB], cwd=work, check=True, timeout=60)
    run = subprocess.run(runtime + ['sim'], cwd=work, text=True, stdout=subprocess.PIPE, timeout=300)
    if run.returncode or f'PASS fmul {n}' not in run.stdout.splitlines():
        raise RuntimeError(run.stdout)


def synth(work):
    flow = [f'read_verilog -sv "{RTL}"', 'hierarchy -check -top ick_fmul',
            'proc', 'opt', 'check -assert', 'select -assert-count 1 t:$mul', 'write_json raw.json',
            'techmap', 'opt -fast', 'check -assert', 'ltp -noff', 'write_json gates.json']
    subprocess.run(['yosys', '-ql', 'run.log', '-p', '; '.join(flow)], cwd=work, check=True, timeout=60)

    def cells(filename):
        return json.loads((work / filename).read_text())['modules']['ick_fmul']['cells'].values()

    mul, = [c for c in cells('raw.json') if c['type'] == '$mul']
    widths = [int(mul['parameters'][p + '_WIDTH'], 2) for p in ('A', 'B', 'Y')]
    gates = cells('gates.json')
    if widths != [24, 24, 48] or any('FF' in c['type'] or 'LATCH' in c['type'] for c in gates):
        raise ValueError('expected a single combinational 24x24 multiplier')
    depth = re.search(r'Longest topological path in ick_fmul \(length=(\d+)\)',
                      (work / 'run.log').read_text())
    return dict(yosys=subprocess.check_output(['yosys', '-V'], text=True).strip(),
                multiplier_widths=widths, generic_logic_cells=len(gates),
                longest_topological_path_cells=int(depth[1]), check='passed')


def check(seed, random_count):
    a, b, expected, groups = vectors(seed, random_count)
    payload = ''.join('%08x%08x%08x\n' % row for row in zip(a, b, expected)).encode('ascii')
    with tempfile.TemporaryDirectory(prefix='ick-fmul-') as scratch:
        simulate(Path(scratch), payload, len(a))
        metrics = synth(Path(scratch))
    magnitude = expected & MAG
    return dict(reference='numpy.float32 multiply, RNE, canonical NaN 0x7fc00000',
                seed=seed, cases=len(a), mismatches=0, groups=groups,
                subnormal_results=int(((magnitude > 0) & (magnitude < 0x00800000)).sum()),
                negative_zero_results=int((expected == SIGN).sum()),
                infinity_results=int((magnitude == INF).sum()), nan_results=int((expected == NAN).sum()),
                vectors_sha256=hashlib.sha256(payload).hexdigest(),
                rtl_sha256=hashlib.sha256(RTL.read_bytes()).hexdigest(), synthesis=metrics)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=20261220)
    parser.add_argument('--random-count', type=int, default=262144)
    parser.add_argument('--output', type=Path)
    opt = parser.parse_args()
    # Also support direct invocation outside the Makefile.
    eda = Path(os.environ.get('EDA_ROOT', ROOT / 'build/eda/usr')).resolve()
    if not shutil.which('iverilog') and (eda / 'bin/iverilog').exists():
        os.environ['PATH'] = str(eda / 'bin') + os.pathsep + os.environ['PATH']
        os.environ.setdefault('IVL_DIR', str(eda / 'lib/x86_64-linux-gnu/ivl'))
    report = json.dumps(check(opt.seed, opt.random_count), indent=2) + '\n'
    if opt.output:
        opt.output.parent.mkdir(parents=True, exist_ok=True)
        opt.output.write_text(report)
    print(report, end='')
