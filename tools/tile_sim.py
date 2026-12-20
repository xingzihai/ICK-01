"""Co-simulate two ICK1 payloads. Run with python3 -m tools.tile_sim."""
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import numpy as np

from ick.image import compile_image
from ick.runtime import Slots
from ick.quant import activations, project, reduce_groups, scales
from ick.w6 import pack6, group_acts, w4planes, project6

ROOT = Path(__file__).resolve().parents[1]
NAME = "model.layers.0.self_attn.q_proj.weight"


def sample(directory, suffix, k, rows):
    def bf16(key, shape):
        words = np.fromfile(directory / (key + suffix + ".bin"), dtype="<u2")
        return (words.astype("<u4") << 16).view("<f4").reshape(shape)
    x = bf16("embed", (4, k))
    g = bf16("norm", (k,))
    q = bf16("q", (-1, k))[:rows]
    return q, x / np.sqrt(np.mean(x*x, axis=1, keepdims=True) + np.float32(1e-6)) * g


def cases(folder):
    if folder is not None:
        return sample(folder, "", 1024, 4), sample(folder, "8", 4096, 2)
    rng = np.random.default_rng(103)
    return [(rng.normal(0, .025, size=(n, k)).astype("f4"),
             rng.normal(size=(4, k)).astype("f4")) for n, k in [(4, 1024), (2, 4096)]]


def emit_inputs(data, folder, w6=False):
    slots = Slots(8192)
    records = []
    with (folder / "weights.hex").open("w") as fw, (folder / "activations.hex").open("w") as fa:
        for i, (w, x) in enumerate(data):
            blob = compile_image(i+1, [(NAME, w)], bits=6 if w6 else 4)
            slots.switch(slots.stage(blob))
            with slots.pin() as (image, _):
                rec = image.matrices[NAME]
                if w6:
                    compact = rec
                    _, q, scale = pack6(w)
                    rec = w4planes(q,scale)
                    codes = group_acts(x)[0].repeat(2,axis=1).reshape(4,-1)
                    payload = compact.reshape(-1,98)
                else:
                    codes, _ = activations(x)
                    payload = rec.reshape(-1,66)
                records.append(rec)
                for group in payload:
                    print(group[::-1].tobytes().hex(), file=fw)
                # Row-major issue. The external activation SRAM replays input rows.
                for _ in range(len(w)):
                    for offset in range(0, codes.shape[1], 16):
                        packed = codes[:, offset:offset+16].tobytes()
                        print(packed[::-1].hex(), file=fa)
                fw.write("0\n"*((32 if w6 else 64)-len(payload)))
                for _ in range(64 - np.prod(rec.shape[:2])):
                    fa.write("0\n" * 8)
    slots.switch(1)
    with slots.pin() as (prior, epoch):
        np.testing.assert_array_equal(prior.matrices[NAME], pack6(data[0][0])[0] if w6 else records[0])
        if epoch != 3:
            raise RuntimeError("rollback did not invalidate old KV")
    return records


def simulate(folder, w6=False):
    lib = os.environ.get("IVL_DIR")
    subprocess.run(["iverilog", *(["-B",lib] if lib else []), *(["-DW6"] if w6 else []), "-g2012", "-Wall", "-s",
                    "tile_tb", "-o", "sim", ROOT/"rtl/w4a8_group.sv", ROOT/"rtl/ick_tile.sv",
                    ROOT/"rtl/w6_expand.sv",ROOT/"tests/tile_tb.sv"], cwd=folder, check=True, timeout=60)
    sim = subprocess.run(["vvp", *(["-M",lib] if lib else []), "sim"], cwd=folder,
                         capture_output=True, text=True, timeout=60)
    if sim.returncode:
        raise RuntimeError(sim.stdout+sim.stderr)
    rows = (folder/"observed.txt").read_text().splitlines()
    return [line.split() for line in rows], sim.stdout.splitlines()[0]


def check(data, records, observed, w6=False):
    cursor = 0
    scores = []
    for epoch, idx, count in [(1,0,32),(2,1,64),(3,0,32),(3,0,32),(4,1,1)]:
        rec = records[idx]
        w, x = data[idx]
        if w6:
            a6, a_scale = group_acts(x)
            codes = a6.repeat(2,axis=1).reshape(4,-1)
        else:
            codes, a_scale = activations(x)
        dots = np.empty((4,count), dtype=np.int32)
        # Decode in Python integers, independently of the NumPy unpacker.
        for i, (tag, group_id, last, s, result) in enumerate(observed[cursor:cursor+count]):
            if (int(tag), int(group_id), int(last)) != (epoch, i, int(i==count-1)):
                raise RuntimeError("incorrect output routing")
            row, g = divmod(i, rec.shape[1])
            block = rec[row,g]
            if int(s,16) != int.from_bytes(block[64:].tobytes(),"little"):
                raise RuntimeError("wrong group scale")
            ws = [((byte >> shift & 15) ^ 8)-8 for byte in block[:64].tolist() for shift in (0,4)]
            for b in range(4):
                a = codes[b,g*128:(g+1)*128].tolist()
                ref = sum(left*right for left,right in zip(a,ws))
                raw = (int(result,16) >> (32*b)) & 0xffffffff
                actual = raw-(1<<32) if raw >= (1<<31) else raw
                if ref != actual:
                    raise RuntimeError(f"mismatch epoch={epoch} group={i} b={b} expected={ref} got={actual}")
                dots[b,i] = actual
        cursor += count
        if count > 1:
            if w6:
                _, q, scale = pack6(w)
                combined = (dots[:,::2] + 16*dots[:,1::2]).reshape(4,*scale.shape)
                np.testing.assert_array_equal(combined, np.einsum('bgk,ngk->bng',a6,q,dtype=np.int32))
                hw = np.cumsum(combined.astype('f4')*scale.astype('f4')*a_scale[:,None,:],
                               axis=-1,dtype='f4')[:,:,-1]
                np.testing.assert_array_equal(hw, project6(pack6(w)[0],x))
            else:
                hw = reduce_groups(dots.reshape(4,*rec.shape[:2]), scales(rec), a_scale)
                np.testing.assert_array_equal(hw, project(rec,x))
            if epoch in (1,2):
                ref = x.astype("f8") @ w.astype("f8").T
                scores.append(dict(k=x.shape[1], outputs=w.shape[0], batch=4,
                                   relative_l2=float(np.linalg.norm(hw-ref)/np.linalg.norm(ref)),
                                   max_abs=float(np.max(np.abs(hw-ref)))))
    if cursor != len(observed):
        raise RuntimeError(f"expected {cursor} records, saw {len(observed)}")
    return dict(groups=cursor, integer_dots=cursor*4, mismatches=0, slices=scores)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path)
    parser.add_argument("--w6", action="store_true")
    args = parser.parse_args()
    data = cases(args.samples)
    if args.w6:
        # Same 64 physical bank slots, each logical group occupies two.
        data = [(w[:len(w)//2],x) for w,x in data]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        files = emit_inputs(data,work,args.w6)
        observed, summary = simulate(work,args.w6)
        report = check(data,files,observed,args.w6)
        report['format'] = 'W6 A8 group128, two passes' if args.w6 else 'W4 A8 row'
        report.update(sim=summary, source="Qwen3 first-layer slices" if args.samples else "synthetic")
        print(json.dumps(report, indent=2, allow_nan=False))
