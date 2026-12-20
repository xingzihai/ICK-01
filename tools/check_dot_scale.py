"""Test every positive finite binary16 scale, both signs and directed ties."""
from pathlib import Path
import os
import tempfile
import subprocess
import json
from hashlib import sha256
import numpy as np
from .pe_bench import ROOT


def cases():
    rng=np.random.default_rng(170431)
    codes=np.arange(1,0x7c00,dtype='<u2')
    dots=rng.integers(1,524289,size=len(codes),dtype='i4')
    edges=np.array([0,1,-1,2**19,-2**19,524287,-524287,16385,16387,32767,65535,262143],dtype='i4')
    scales=np.array([1,3,511,1023,1024,1025,0x3c00,0x3c01,0x3fff,0x7bff],dtype='<u2')
    # 1025 * (16385 or 16387) retains an odd product with exactly one excess
    # bit, reaching both parity cases of a binary32 halfway point.
    dot=np.concatenate([dots,-dots,np.repeat(edges,len(scales))])
    scale=np.concatenate([codes,codes,np.tile(scales,len(edges))])
    # 21-bit integer times 11-bit significand is exact in binary64.
    y=(dot.astype('f8')*scale.view('<f2').astype('f8')).astype('<f4')
    return dot,scale,y


def run():
    dots,scales,expect=cases()
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)
        with (path/'cases.hex').open('w') as f:
            for x,s,y in zip(dots,scales,expect.view('<u4')):
                f.write(f'{int(x)&0x1fffff:06x} {s:04x} {y:08x}\n')
        ivl=os.environ.get('IVL_DIR')
        subprocess.run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012','-s','dot_scale_tb',
                        '-o','sim',ROOT/'rtl/ick_dot_scale.sv',ROOT/'tests/dot_scale_tb.sv'],
                       cwd=path,check=True,timeout=45)
        log=subprocess.check_output(['vvp',*(['-M',ivl] if ivl else []),'sim'],cwd=path,text=True,timeout=90)
        if f'PASS {len(dots)}' not in log.splitlines():
            raise RuntimeError(log)
    return dict(verified=len(dots),positive_finite_scales=len(np.unique(scales)),
                rtl_sha256=sha256((ROOT/'rtl/ick_dot_scale.sv').read_bytes()).hexdigest(),
                oracle='exact binary64 product rounded to binary32',seed=170431)


if __name__=='__main__':
    report=run()
    print(report)
    (ROOT/'results/dot_scale.json').write_text(json.dumps(report,indent=2)+'\n')
