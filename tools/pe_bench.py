"""Cycle-checked, bit-exact 4x4096 by 4096x16 RTL comparison."""
import argparse
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
NAMES = ('pe01', 'pe02', 'pe03', 'pe04', 'pe05', 'pe06', 'pe01a', 'pe04a')
INTERVAL = dict(zip(NAMES, (1, 6, 8, 1, 1, 1, 1, 1)))
DRAIN = dict(zip(NAMES, (1, 2, 2, 1, 2, 3, 2, 2)))
RAM_BITS = dict(pe05=401408,pe06=401408,pe01a=4096,pe04a=4096)
ACT_REPLAY = ('pe01a','pe04a')
SHAPES = {'q': (2,16,32,128), 's': (2,16,32), 'a': (4,4,32,128),
          't': (4,4,32), 'ref': (4,4,16)}


def sources_for(name):
    modules = ['w4a8_group',name]
    if name=='pe04a':
        modules += ['pe01a','pe04']
    return [ROOT/f'rtl/{module}.sv' for module in modules]


def synthetic():
    rng = np.random.default_rng(20261220)
    q = rng.integers(-32,32,SHAPES['q'],dtype='i1')
    a = rng.integers(-128,128,SHAPES['a'],dtype='i1')
    s = rng.uniform(0.0001,0.25,SHAPES['s']).astype('<f2')
    t = rng.uniform(0.0001,0.25,SHAPES['t']).astype('<f4')
    # Reach the full positive group bound, negative extremes and zero.
    q[1,:3,0] = np.array([-32,31,0])[:,None]
    a[2,:,0] = np.array([-128,127,0,-1])[:,None]
    return dict(q=q, a=a, s=s, t=t)


def validate(data):
    for key,shape in SHAPES.items():
        if key=='ref' and key not in data:
            continue
        v = data[key]
        if v.shape != shape or not np.isfinite(v).all():
            raise ValueError(f'bad {key} array')
    if data['q'].dtype!='i1' or data['a'].dtype!='i1' or np.max(data['q'])>31 or np.min(data['q'])< -32:
        raise ValueError('expected signed W6, A8')
    for key,dtype in [('s','<f2'),('t','<f4')]:
        if data[key].dtype!=dtype or (data[key]<=0).any():
            raise ValueError(f'invalid {key} scale')


def rescale(partials, s, t):
    prod = partials.astype('<f4')*s.astype('<f4')*t[:,None,:]
    return np.cumsum(prod,axis=-1,dtype='<f4')[:,:,-1]


def reference(data, p):
    q, a = data['q'][p//2], data['a'][p]
    # A wider independent accumulator checks the complete signed domain.
    return np.einsum('bgk,ngk->bng',a,q,dtype=np.int64)


def vectors(data):
    """One 624-bit hex word per beat. Poison scales outside group starts."""
    validate(data)
    words = []
    for p in range(4):
        a = data['a'][p].reshape(4,256,16)
        activations = [a[:,j].tobytes()[::-1].hex() for j in range(256)]
        scales = data['s'][p//2].view('<u2')
        for r,row in enumerate(data['q'][p//2].reshape(16,256,16)):
            for j,beat in enumerate(row):
                w = sum((int(v)&63)<<(6*k) for k,v in enumerate(beat))
                scale = int(scales[r,j//8]) if j%8==0 else 0xdead
                words.append(f'{scale:04x}{activations[j]}{w:024x}\n')
    return ''.join(words).encode('ascii')


def verify(lines, data, group_major=False):
    if len(lines) != 4*512:
        raise ValueError(f'expected 2048 result packets, got {len(lines)}')
    metrics = []
    for p in range(4):
        expected = reference(data,p)
        observed = np.empty_like(expected)
        s, t = data['s'][p//2], data['t'][p]
        for j,line in enumerate(lines[512*p:512*(p+1)]):
            case, index, scale_hex, partials_hex = line.split()
            r,g = (j%16,j//16) if group_major else divmod(j,32)
            if (int(case),int(index))!=(p,j) or int(scale_hex,16)!=int(s.view('<u2')[r,g]):
                raise ValueError(f'wrong order or scale at pass {p} packet {j}')
            if len(partials_hex)!=32:
                raise ValueError('invalid output width')
            observed[:,r,g] = np.frombuffer(bytes.fromhex(partials_hex)[::-1],'<i4')
        if not np.array_equal(observed,expected):
            b,r,g = np.argwhere(observed!=expected)[0]
            raise ValueError(f'pass {p}, request {b}, row {r}, group {g}: '
                             f'{observed[b,r,g]} != {expected[b,r,g]}')
        y = rescale(observed,s,t)
        item = dict(output_fp32_sha256=hashlib.sha256(y.tobytes()).hexdigest())
        if 'ref' in data:
            ref = data['ref'][p]
            item['quantization_relative_error'] = float(np.linalg.norm(y-ref)/np.linalg.norm(ref))
        metrics.append(item)
    return metrics


def run_sim(name, folder, payload, data):
    ivl = os.environ.get('IVL_DIR')
    compiler = ['iverilog'] + (['-B',ivl] if ivl else [])
    runtime = ['vvp'] + (['-M',ivl] if ivl else [])
    resident = name in ('pe05','pe06')
    sources = sources_for(name)
    folder.mkdir()
    (folder/'vectors.hex').write_bytes(payload)
    def run(args):
        ret = subprocess.run(args,cwd=folder,capture_output=True,text=True,timeout=300)
        if ret.returncode:
            raise RuntimeError(f'{name} failed: {ret.stdout} {ret.stderr}')
        return ret.stdout
    if name=='pe04':
        run(compiler+['-g2012','-s','booth_tb','-o','booth',*sources,ROOT/'tests/booth_tb.sv'])
        print(run(runtime+['booth']).splitlines()[0],flush=True)
    defines = ['-DRESIDENT'] if resident else []
    if name in ACT_REPLAY:
        defines.append('-DACT_REPLAY')
    run(compiler+['-g2012','-s','pe_tb',f'-DDUT={name}',*defines,'-o','sim',*sources,ROOT/'tests/pe_tb.sv'])
    log = run(runtime+['sim'])
    metrics = verify((folder/'observed.txt').read_text().splitlines(),data,name in ACT_REPLAY)
    rows = [line.split()[1:] for line in log.splitlines() if line.startswith('MATRIX ')]
    if len(rows)!=4:
        raise ValueError(log)
    for p,fields in enumerate(rows):
        case, cycles, first, last, stalls, loads = map(int,fields)
        if loads!=(256 if name in ACT_REPLAY else 4096):
            raise ValueError(f'{name}: unexpected activation loads {loads}')
        ii, drain = INTERVAL[name], DRAIN[name]
        if case!=p or last+1!=cycles or (p<2 and
                (cycles,first,stalls)!=(4096*ii+drain,8*ii+drain-1,0)):
            raise ValueError(f'{name}: unexpected schedule {fields}')
        metrics[p].update(cycles=cycles,first_output_edge=first,stalled_output_cycles=stalls,
                          source_activation_payload_B=loads*64,
                          external_weight_payload_B=0 if resident and p%2 else 50176)
    print(f'{name} passed 8192 partials, {metrics[0]["cycles"]} cycles without stalls',flush=True)
    return dict(interval=INTERVAL[name],mac_per_cycle_steady=64/INTERVAL[name],
                ram_bits=RAM_BITS.get(name,0), passes=metrics)


def bench(real, jobs):
    if real:
        with np.load(real,allow_pickle=False) as archive:
            data = {k:archive[k] for k in SHAPES}
    else:
        data = synthetic()
    payload = vectors(data)
    with tempfile.TemporaryDirectory(prefix='ick-pe-') as scratch:
        def test(name):
            return run_sim(name,Path(scratch)/name,payload,data)
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            results = dict(zip(NAMES,pool.map(test,NAMES)))
    return dict(dataset='Qwen3-8B' if real else 'synthetic-20261220',
                rtl_input_sha256=hashlib.sha256(payload).hexdigest(),
                matrix=dict(batch=4,outputs=16,inputs=4096,group=128,mac=262144),
                booth_pairs=16384,integer_comparisons=8192*len(results),scale_comparisons=2048*len(results),
                host_fp32_rescale=True,designs=results)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--real',type=Path,help='npz exported by tools.pe_fixtures')
    parser.add_argument('--jobs',type=int,default=4)
    parser.add_argument('--out',type=Path)
    args = parser.parse_args()
    out = args.out or ROOT/'results'/('pe_real.json' if args.real else 'pe_synthetic.json')
    result = bench(args.real,args.jobs)
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(result,indent=2)+'\n')
    print(out)
