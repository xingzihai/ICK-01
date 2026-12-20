"""Generate random ready/valid traces from a non-RTL dot-product oracle."""
from pathlib import Path
from random import Random
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def pack(values, width):
    return sum((v % (1 << width)) << (i*width) for i,v in enumerate(values))


def generate(path, bits):
    lo, hi = -(1<<(bits-1)), (1<<(bits-1))-1
    rand = Random(341)
    items = []
    for g in range(512):
        w = [[lo]*128,[hi]*128,[0]*128,[hi,lo]*64][g] if g < 4 else [rand.randrange(lo,hi+1) for _ in range(128)]
        a = [[-128]*128,[127]*128,[-1,0]*64,[1,-1]*64] if g<4 else [
                [rand.randrange(-128,128) for _ in w] for _ in range(4)]
        res = pack([sum(u*v for u,v in zip(w,row)) for row in a],32)
        for i in range(0,128,16):
            items.append((pack(w[i:i+16],bits),pack([v for row in a for v in row[i:i+16]],8),
                          0x3100+g if i==0 else 0xdead,res))
    with path.open('w') as f:
        print("0 0 0 0 0 0 0 0 0 0",file=f)
        for _ in range(5):  # abort a partially accepted group
            print("1 1 1 ffffffffffffffff ffffffffffffffff 3333 1 0 0 0",file=f)
        print("0 1 1 0 0 0 0 0 0 0",file=f)
        cursor = 0
        pending = valid = False
        ans = meta = 0
        while cursor<len(items) or pending:
            ready_out = cursor<128 or rand.random()<.56
            valid = cursor<len(items) and (valid or cursor<128 or rand.random()<.83)
            ready_in = not pending or ready_out
            w,a,s,r = items[cursor] if cursor<len(items) else (0,0,0,0)
            print(1,int(valid),int(ready_out),f'{w:x}',f'{a:x}',f'{s:x}',
                  int(ready_in),int(pending),f'{ans:x}',f'{meta:x}',file=f)
            if ready_in:
                pending = False
                if valid:
                    cursor += 1
                    valid = False
                    if cursor%8 == 0:
                        pending,ans,meta = True,r,items[cursor-8][2]


def simulate(bits):
    with tempfile.TemporaryDirectory() as folder:
        generate(Path(folder)/'vectors.txt', bits)
        lib = os.environ.get('IVL_DIR')
        cc_opts = ['-B',lib] if lib else []
        sim_opts = ['-M',lib] if lib else []
        subprocess.run(['iverilog',*cc_opts,'-g2012','-Wall',f'-Ptb.W_BITS={bits}','-s','tb','-o','out',
                        ROOT/'rtl/w4a8_group.sv',ROOT/'tests/tb.sv'],cwd=folder,check=True)
        subprocess.run(['vvp',*sim_opts,'out'],cwd=folder,check=True)


if __name__ == '__main__':
    for bits in (4,6):
        simulate(bits)
