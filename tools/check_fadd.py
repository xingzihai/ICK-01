"""Bitwise binary32 adder regression and Yosys combinational synthesis check."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RTL = ROOT / 'rtl/ick_fadd.sv'
TB = ROOT / 'tests/fadd_tb.sv'
SIGN, MAG, INF, QNAN = 0x80000000, 0x7fffffff, 0x7f800000, 0x7fc00000


def directed():
    special = [0, 1, 2, 0x003fffff, 0x007ffffe, 0x007fffff, 0x00800000,
               0x00800001, 0x00ffffff, 0x01000000, 0x3f7fffff, 0x3f800000,
               0x3f800001, INF-1, INF, INF+1, QNAN, MAG]
    signed = special + [v | SIGN for v in special]
    yield 'edge_pairs', [(a,b) for a in signed for b in signed]

    # Straddle every binade boundary. The separation spans all possible
    # leading-zero counts in a nonzero close subtraction.
    close = []
    for e in range(1,255):
        a = e << 23
        for d in [0] + [1 << k for k in range(24)]:
            b = a-d
            close.extend([(a,b|SIGN), (a|SIGN,b), (b|SIGN,a), (b,a|SIGN)])
    yield 'cancellation', close

    # For e=2..24 the half-ULP itself is a subnormal. Test the exact
    # midpoint and its two binary32 neighbors, including the overflow tie.
    ties = []
    for e in range(2,255):
        half = (e-24) << 23 if e>=25 else 1 << (e-2)
        for frac in (0,1,2,0x3fffff,0x7ffffe,0x7fffff):
            a = (e << 23) | frac
            for b in (half-1,half,half+1):
                ties.extend([(a,b), (a,b|SIGN), (a|SIGN,b), (a|SIGN,b|SIGN)])
    yield 'half_ulp_neighborhood', ties


def vectors(seed, random_count):
    rng = np.random.default_rng(seed)
    cases = {k: np.array(v,dtype=np.uint32) for k,v in directed()}
    # Raw bits undersample close exponents. Bias this set toward cancellation
    # and alignment distances near the guard, round and sticky positions.
    gaps = np.array([0,1,2,3,7,8,15,16,22,23,24,25,26,27,31,32,33,63,127,253])
    gap = np.repeat(gaps,2048)
    ea = rng.integers(gap+1,255)
    signs_and_fracs = rng.integers(0,1<<32,(len(gap),2),dtype=np.uint32) & 0x807fffff
    exps = np.column_stack((ea,ea-gap)).astype(np.uint32)
    cases['targeted_exponent_gaps'] = signs_and_fracs | (exps << 23)
    cases['uniform_raw_bits'] = rng.integers(0,1<<32,(random_count,2),dtype=np.uint32)
    a,b = np.concatenate(list(cases.values())).T
    with np.errstate(all='ignore'):
        y = np.add(a.view(np.float32),b.view(np.float32),dtype=np.float32).view(np.uint32)
    # Specify NaN payloads locally. All other results, even zero signs, must
    # match the host's binary32 sum exactly.
    y[(y & MAG)>INF] = QNAN
    records = np.column_stack((a,b,y)).astype('>u4').tobytes().hex()
    payload = ''.join(records[i:i+24]+'\n' for i in range(0,len(records),24)).encode('ascii')
    mag = y & MAG
    stats = dict(vectors=len(y), cases={k:len(v) for k,v in cases.items()},
                 outputs=dict(positive_zero=int((y==0).sum()), negative_zero=int((y==SIGN).sum()),
                              subnormal=int(((mag>0) & (mag<0x00800000)).sum()),
                              normal=int(((mag>=0x00800000) & (mag<INF)).sum()),
                              infinity=int((mag==INF).sum()), canonical_nan=int((y==QNAN).sum())),
                 vectors_sha256=hashlib.sha256(payload).hexdigest())
    return payload, stats


def check(seed, random_count):
    payload, stats = vectors(seed,random_count)
    count = stats['vectors']
    ivl = os.environ.get('IVL_DIR')
    compiler = ['iverilog'] + (['-B',ivl] if ivl else [])
    runtime = ['vvp'] + (['-M',ivl] if ivl else [])
    with tempfile.TemporaryDirectory(prefix='ick-fadd-') as tmp:
        work = Path(tmp)
        (work/'vectors.hex').write_bytes(payload)
        def run(cmd):
            p = subprocess.run(cmd,cwd=work,capture_output=True,text=True,timeout=300)
            if p.returncode:
                raise RuntimeError(f'{cmd} failed\n{p.stdout}\n{p.stderr}')
            return p.stdout
        run(compiler+['-g2012','-Wall','-s','fadd_tb',f'-Pfadd_tb.COUNT={count}',
                      '-o','sim',RTL,TB])
        output = run(runtime+['sim'])
        if f'PASS {count}' not in output.splitlines():
            raise RuntimeError(output)
        flow = (f'read_verilog -sv "{RTL}"; synth -noabc -top ick_fadd; '
                'check -assert; ltp -noff; write_json net.json')
        log = run(['yosys','-Q','-p',flow])
        cells = json.loads((work/'net.json').read_text())['modules']['ick_fadd']['cells']
        types = {c['type'] for c in cells.values()}
        if not types or any(not t.startswith('$_') or 'FF' in t or 'LATCH' in t for t in types):
            raise RuntimeError(f'unexpected combinational netlist: {types}')
        depth = re.search(r'Longest topological path in .*?\(length=(\d+)\)',log)
        return dict(seed=seed,rtl_sha256=hashlib.sha256(RTL.read_bytes()).hexdigest(),
                    reference=f'NumPy {np.__version__} float32 add, NaN canonicalized to 0x7fc00000',
                    simulator=run(compiler+['-V']).splitlines()[0], **stats, mismatches=0,
                    synthesis=dict(tool=run(['yosys','-V']).strip(), flow='synth -noabc',
                                   generic_cells=len(cells), generic_levels=int(depth[1]),
                                   check_assert='pass', sequential_cells=0))


if __name__=='__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--seed',type=int,default=20261220)
    ap.add_argument('--random',type=int,default=200000,help='number of uniform raw-bit pairs')
    ap.add_argument('--output',type=Path,default=ROOT/'results/fadd.json')
    args = ap.parse_args()
    # Match the Makefile's tool path when invoked directly from a local checkout.
    eda = Path(os.environ.get('EDA_ROOT',ROOT/'build/eda/usr')).resolve()
    if 'IVL_DIR' not in os.environ and (eda/'bin/iverilog').is_file():
        os.environ['PATH'] = str(eda/'bin') + os.pathsep + os.environ['PATH']
        os.environ['IVL_DIR'] = str(eda/'lib/x86_64-linux-gnu/ivl')
    report = check(args.seed,args.random)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
